// SPDX-License-Identifier: MPL-2.0
//! One request on the request socket.
//!
//! Hyprland (src/ipc/s1/Unix.cpp, v0.57.2) reads a connection until the
//! read would block, treats what it got as one request, writes the answer
//! and closes. So: one write, then read to end of file. Hyprland itself
//! drops a request after 5 s and refuses one over 1 MiB.
use std::io::{ErrorKind, Read, Write};
use std::os::unix::net::UnixStream;
use std::time::{Duration, Instant};

use serde_json::Value;

use crate::{Error, Instance};

/// How long one request may take, end to end.
pub const TIMEOUT: Duration = Duration::from_secs(5);
/// The longest request sent (Hyprland's limit is 1 MiB).
pub const REQUEST_LIMIT: usize = 64 * 1024;
/// The longest answer read; a window list is far smaller.
pub const REPLY_LIMIT: usize = 16 * 1024 * 1024;

/// Send `command` and return Hyprland's whole answer.
pub fn raw(inst: &Instance, command: &str, timeout: Duration) -> Result<String, Error> {
    if command.is_empty() || command.len() > REQUEST_LIMIT || command.contains('\0') {
        return Err(Error::BadArgument(format!(
            "request of {} bytes",
            command.len()
        )));
    }
    let deadline = Instant::now() + timeout;
    let mut stream = UnixStream::connect(inst.requests())?;
    stream.set_write_timeout(Some(timeout))?;
    stream.write_all(command.as_bytes())?;
    let mut reply = Vec::new();
    let mut buf = [0u8; 16 * 1024];
    loop {
        let left = deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err(Error::Io(ErrorKind::TimedOut.into()));
        }
        stream.set_read_timeout(Some(left))?;
        match stream.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => {
                reply.extend(buf.iter().take(n));
                if reply.len() > REPLY_LIMIT {
                    return Err(Error::BadReply("answer too long".into()));
                }
            }
            Err(err) if err.kind() == ErrorKind::Interrupted => {}
            Err(err) => return Err(err.into()),
        }
    }
    Ok(String::from_utf8_lossy(&reply).into_owned())
}

/// Send `j/<command>` and parse the JSON answer.
pub fn json(inst: &Instance, command: &str) -> Result<Value, Error> {
    let text = raw(inst, &format!("j/{command}"), TIMEOUT)?;
    serde_json::from_str(&text)
        .map_err(|err| Error::BadReply(format!("{command}: {err}: {}", preview(&text))))
}

/// The start of a reply, for error messages.
pub fn preview(text: &str) -> String {
    let mut out: String = text.trim().chars().take(120).collect();
    if text.trim().chars().nth(120).is_some() {
        out.push('…');
    }
    out
}
