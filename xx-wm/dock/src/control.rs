// SPDX-License-Identifier: MPL-2.0
//! The control socket, `$XDG_RUNTIME_DIR/xx-dock/control`: one request line,
//! one reply line, then the connection closes.
//!
//! | request     | reply                                                   |
//! |-------------|---------------------------------------------------------|
//! | `mode`      | the mode word                                           |
//! | `status`    | the status document (the same JSON as `state.json`)     |
//! | `reconcile` | reconcile now, then `ok <mode>` or `error <text>`       |
//! | `nudge`     | `ok`; a reconcile follows after the debounce, as for a hot-plug event |
//!
//! The socket also keeps a second daemon from starting: binding fails while
//! the first one answers.
use std::io::{self, Read, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::sync::mpsc::{self, Sender};
use std::thread;
use std::time::Duration;

use crate::error::{preview, Error};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Request {
    Mode,
    Status,
    Reconcile,
    Nudge,
}

impl Request {
    pub fn parse(line: &str) -> Option<Self> {
        match line.trim() {
            "mode" => Some(Request::Mode),
            "status" => Some(Request::Status),
            "reconcile" => Some(Request::Reconcile),
            "nudge" => Some(Request::Nudge),
            _ => None,
        }
    }
}

const MAX_REQUEST: u64 = 256;
const IO_TIMEOUT: Duration = Duration::from_secs(2);
/// How long a client waits for the daemon to answer (a reconcile can take
/// several helper calls).
pub const REPLY_TIMEOUT: Duration = Duration::from_secs(60);

/// Binds the socket, removing a stale one. Fails if a daemon answers on it.
pub fn bind(path: &Path) -> Result<UnixListener, Error> {
    if path.exists() || std::fs::symlink_metadata(path).is_ok() {
        if UnixStream::connect(path).is_ok() {
            return Err(Error::Command(format!(
                "another xx-dock is running ({} answers)",
                path.display()
            )));
        }
        std::fs::remove_file(path)?;
    }
    let listener = UnixListener::bind(path)?;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600))?;
    Ok(listener)
}

fn read_request(stream: &mut UnixStream) -> io::Result<String> {
    stream.set_read_timeout(Some(IO_TIMEOUT))?;
    stream.set_write_timeout(Some(IO_TIMEOUT))?;
    let mut bytes = Vec::new();
    let mut limited = (&mut *stream).take(MAX_REQUEST);
    let mut byte = [0u8; 1];
    loop {
        match limited.read(&mut byte) {
            Ok(0) => break,
            Ok(_) if byte[0] == b'\n' => break,
            Ok(_) => bytes.push(byte[0]),
            Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
            Err(e) => return Err(e),
        }
    }
    Ok(String::from_utf8_lossy(&bytes).into_owned())
}

/// Serves the socket on a thread. Each request becomes `wrap(request,
/// reply)` on `tx`; the daemon answers on `reply`.
pub fn spawn_server<F>(
    listener: UnixListener,
    tx: Sender<F>,
    wrap: fn(Request, Sender<String>) -> F,
) -> io::Result<thread::JoinHandle<()>>
where
    F: Send + 'static,
{
    thread::Builder::new()
        .name("control".into())
        .spawn(move || {
            for conn in listener.incoming() {
                let mut stream = match conn {
                    Ok(s) => s,
                    Err(e) => {
                        crate::warn!("control socket: {e}");
                        thread::sleep(Duration::from_millis(100));
                        continue;
                    }
                };
                let line = match read_request(&mut stream) {
                    Ok(l) => l,
                    Err(e) => {
                        crate::debug!("control request: {e}");
                        continue;
                    }
                };
                let reply = match Request::parse(&line) {
                    None => format!("error unknown request {:?}", preview(&line)),
                    Some(req) => {
                        let (rtx, rrx) = mpsc::channel();
                        if tx.send(wrap(req, rtx)).is_err() {
                            return;
                        }
                        rrx.recv_timeout(REPLY_TIMEOUT)
                            .unwrap_or_else(|_| "error no answer".into())
                    }
                };
                // The client may have gone; nothing to do about it.
                let _ = stream.write_all(format!("{}\n", reply.trim_end()).as_bytes());
            }
        })
}

/// Sends one request to a running daemon and returns its reply line.
pub fn request(path: &Path, req: &str, timeout: Duration) -> io::Result<String> {
    let mut stream = UnixStream::connect(path)?;
    stream.set_read_timeout(Some(timeout))?;
    stream.set_write_timeout(Some(IO_TIMEOUT))?;
    stream.write_all(format!("{req}\n").as_bytes())?;
    let mut reply = String::new();
    stream.take(16 << 20).read_to_string(&mut reply)?;
    Ok(reply.trim_end().to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn requests() {
        assert_eq!(Request::parse("mode\n"), Some(Request::Mode));
        assert_eq!(Request::parse(" status "), Some(Request::Status));
        assert_eq!(Request::parse("reconcile"), Some(Request::Reconcile));
        assert_eq!(Request::parse("nudge"), Some(Request::Nudge));
        assert_eq!(Request::parse("rm -rf"), None);
    }

    #[test]
    fn round_trip_and_single_instance() {
        let dir = std::env::temp_dir().join(format!("xx-dock-control-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("control");
        // A stale socket file is replaced.
        drop(UnixListener::bind(&path).unwrap());
        let listener = bind(&path).unwrap();
        let (tx, rx) = mpsc::channel::<(Request, Sender<String>)>();
        spawn_server(listener, tx, |r, s| (r, s)).unwrap();
        thread::spawn(move || {
            for (req, reply) in rx {
                let _ = reply.send(format!("got {req:?}"));
            }
        });
        assert_eq!(
            request(&path, "mode", Duration::from_secs(5)).unwrap(),
            "got Mode"
        );
        assert!(request(&path, "bogus", Duration::from_secs(5))
            .unwrap()
            .starts_with("error"));
        assert!(bind(&path).is_err(), "a second daemon must not start");
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
