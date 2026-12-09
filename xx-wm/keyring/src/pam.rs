// SPDX-License-Identifier: MPL-2.0
//! Client for oo7-daemon's PAM socket (oo7 0.7.1).
//!
//! The socket is `/run/user/<uid>/oo7-pam.sock` unless `OO7_PAM_SOCKET`
//! names another; the daemon accepts peers with its own uid (or root). A
//! request is a 4-byte little-endian length, then a `(ysayay)` GVariant;
//! the reply is framed the same way and holds `(bs)`.
//!
//! oo7 0.7.1 replies success to an Unlock even when the secret is wrong (it
//! only logs the failure), so a success here means "the daemon got the
//! secret", not "the keyring is open". The wrap is what makes the secret
//! the right one.

use std::io::{self, Read, Write};
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use crate::gvariant;

const MAX_REPLY: usize = 64 * 1024;
const IO_TIMEOUT: Duration = Duration::from_secs(10);
const RETRY: Duration = Duration::from_millis(100);

#[derive(Debug)]
pub enum Error {
    /// Nothing listened on the socket before the wait ran out.
    Unavailable(io::Error),
    /// The conversation failed part-way.
    Io(io::Error),
    /// The reply was not a `(bs)` value.
    Protocol(gvariant::Error),
    /// The daemon said no (its message never holds our secret).
    Refused(String),
    /// The user name cannot be sent.
    BadUser(gvariant::Error),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Unavailable(e) => write!(f, "the keyring daemon is not running: {e}"),
            Error::Io(e) => write!(f, "talking to the keyring daemon failed: {e}"),
            Error::Protocol(e) => write!(f, "{e}"),
            Error::Refused(msg) => write!(f, "the keyring daemon refused: {msg}"),
            Error::BadUser(e) => write!(f, "{e}"),
        }
    }
}

impl std::error::Error for Error {}

/// `OO7_PAM_SOCKET`, else `/run/user/<uid>/oo7-pam.sock`.
pub fn socket_path() -> PathBuf {
    match std::env::var_os("OO7_PAM_SOCKET") {
        Some(p) if !p.is_empty() => PathBuf::from(p),
        _ => PathBuf::from(format!(
            "/run/user/{}/oo7-pam.sock",
            rustix::process::getuid().as_raw()
        )),
    }
}

/// `USER`, else `LOGNAME`, else the numeric uid.
pub fn user_name() -> String {
    ["USER", "LOGNAME"]
        .into_iter()
        .filter_map(|v| std::env::var(v).ok())
        .find(|v| !v.is_empty())
        .unwrap_or_else(|| rustix::process::getuid().as_raw().to_string())
}

fn connect(socket: &Path, wait: Duration) -> Result<UnixStream, Error> {
    let deadline = Instant::now() + wait;
    loop {
        match UnixStream::connect(socket) {
            Ok(stream) => return Ok(stream),
            Err(e) if Instant::now() >= deadline => return Err(Error::Unavailable(e)),
            Err(_) => std::thread::sleep(RETRY),
        }
    }
}

/// Hand `secret` to the daemon as the login keyring's secret, waiting up to
/// `wait` for the socket to appear (the daemon may still be starting).
pub fn unlock(socket: &Path, user: &str, secret: &[u8], wait: Duration) -> Result<(), Error> {
    let request =
        gvariant::encode_request(gvariant::OP_UNLOCK, user, b"", secret).map_err(Error::BadUser)?;
    let framed = gvariant::frame(&request);
    let mut stream = connect(socket, wait)?;
    stream
        .set_read_timeout(Some(IO_TIMEOUT))
        .map_err(Error::Io)?;
    stream
        .set_write_timeout(Some(IO_TIMEOUT))
        .map_err(Error::Io)?;
    stream.write_all(&framed).map_err(Error::Io)?;
    stream.flush().map_err(Error::Io)?;

    let mut len = [0u8; 4];
    stream.read_exact(&mut len).map_err(Error::Io)?;
    let len = u32::from_le_bytes(len) as usize;
    if len > MAX_REPLY {
        return Err(Error::Protocol(gvariant::Error::BadReply("reply too long")));
    }
    let mut body = vec![0u8; len];
    stream.read_exact(&mut body).map_err(Error::Io)?;
    match gvariant::decode_reply(&body).map_err(Error::Protocol)? {
        (true, _) => Ok(()),
        (false, msg) => Err(Error::Refused(msg)),
    }
}
