// SPDX-License-Identifier: MPL-2.0
//! One request on the request socket.
//!
//! Hyprland (src/ipc/s1/Unix.cpp, v0.57.2) reads a connection until the
//! read would block, treats what it got as one request, writes the answer
//! and closes. So: one write, then read to end of file. Hyprland itself
//! drops a request after 5 s and refuses one over 1 MiB.
use std::io::{self, ErrorKind, Read, Write};
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::sync::mpsc::{self, RecvTimeoutError};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::Value;

use crate::{Error, Instance};

/// How long one request may take, end to end.
pub const TIMEOUT: Duration = Duration::from_secs(5);
/// The longest request sent (Hyprland's limit is 1 MiB).
pub const REQUEST_LIMIT: usize = 64 * 1024;
/// The longest answer read; a window list is far smaller.
pub const REPLY_LIMIT: usize = 16 * 1024 * 1024;

/// How long a connect to either socket may take. A Unix stream connect
/// blocks while the listener's backlog is full (a stalled Hyprland).
pub const CONNECT_TIMEOUT: Duration = Duration::from_secs(5);

/// Connect to a Unix stream socket within `timeout`. std has no connect
/// timeout for Unix sockets, so the connect runs on a short-lived thread;
/// if it is still blocked at the deadline that thread is left to finish on
/// its own and its stream, if any, is dropped.
pub fn connect(path: &Path, timeout: Duration) -> io::Result<UnixStream> {
    let (tx, rx) = mpsc::channel();
    let path = path.to_path_buf();
    thread::Builder::new()
        .name("xx-hypr-ipc-connect".into())
        .spawn(move || {
            let _ = tx.send(UnixStream::connect(path));
        })?;
    match rx.recv_timeout(timeout) {
        Ok(result) => result,
        Err(RecvTimeoutError::Timeout) => Err(io::Error::new(
            ErrorKind::TimedOut,
            format!("connect timed out after {timeout:?}"),
        )),
        Err(RecvTimeoutError::Disconnected) => {
            Err(io::Error::other("connect thread ended without an answer"))
        }
    }
}

/// Send `command` and return Hyprland's whole answer.
pub fn raw(inst: &Instance, command: &str, timeout: Duration) -> Result<String, Error> {
    if command.is_empty() || command.len() > REQUEST_LIMIT || command.contains('\0') {
        return Err(Error::BadArgument(format!(
            "request of {} bytes",
            command.len()
        )));
    }
    let deadline = Instant::now() + timeout;
    let mut stream = connect(&inst.requests(), timeout.min(CONNECT_TIMEOUT))?;
    let left = deadline.saturating_duration_since(Instant::now());
    if left.is_zero() {
        return Err(Error::Io(ErrorKind::TimedOut.into()));
    }
    stream.set_write_timeout(Some(left))?;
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

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::net::UnixListener;
    use std::path::PathBuf;

    fn temp_dir(name: &str) -> PathBuf {
        let dir =
            std::env::temp_dir().join(format!("xx-hypr-ipc-req-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn connect_fails_fast_without_a_socket() {
        let dir = temp_dir("missing");
        let started = Instant::now();
        let err = connect(&dir.join("nothing.sock"), Duration::from_secs(5)).unwrap_err();
        assert_eq!(err.kind(), ErrorKind::NotFound);
        assert!(started.elapsed() < Duration::from_secs(1));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn connect_reaches_a_listener() {
        let dir = temp_dir("listener");
        let path = dir.join("s.sock");
        let _listener = UnixListener::bind(&path).unwrap();
        assert!(connect(&path, Duration::from_secs(5)).is_ok());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_hyprland_that_never_answers_times_out() {
        // The listener exists but nothing accepts or answers: the connect
        // lands in the backlog and the read must end at the deadline.
        let dir = temp_dir("stalled");
        let _listener = UnixListener::bind(dir.join(".socket.sock")).unwrap();
        let inst = Instance::at(&dir);
        let started = Instant::now();
        let err = raw(&inst, "j/locked", Duration::from_millis(300)).unwrap_err();
        assert!(matches!(err, Error::Io(ref e) if matches!(
            e.kind(),
            ErrorKind::TimedOut | ErrorKind::WouldBlock
        )));
        assert!(started.elapsed() < Duration::from_secs(2));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
