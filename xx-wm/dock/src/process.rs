// SPDX-License-Identifier: MPL-2.0
//! Running a helper program with a time limit.
use std::io::Read;
use std::process::{Child, Command, ExitStatus, Stdio};
use std::thread;
use std::time::{Duration, Instant};

use crate::error::{preview, Error};

/// The most output read from a helper. `hyprctl -j` replies are a few KiB.
const MAX_OUTPUT: u64 = 4 << 20;

#[derive(Debug)]
pub struct Output {
    pub status: ExitStatus,
    pub stdout: String,
    pub stderr: String,
}

fn drain<R: Read + Send + 'static>(pipe: Option<R>) -> Option<thread::JoinHandle<String>> {
    let pipe = pipe?;
    Some(thread::spawn(move || {
        let mut bytes = Vec::new();
        // An unreadable pipe gives what was read so far.
        let _ = pipe.take(MAX_OUTPUT).read_to_end(&mut bytes);
        String::from_utf8_lossy(&bytes).into_owned()
    }))
}

fn join(handle: Option<thread::JoinHandle<String>>) -> String {
    handle.and_then(|h| h.join().ok()).unwrap_or_default()
}

fn wait(child: &mut Child, limit: Duration) -> Result<Option<ExitStatus>, Error> {
    let start = Instant::now();
    loop {
        if let Some(status) = child.try_wait()? {
            return Ok(Some(status));
        }
        if start.elapsed() >= limit {
            return Ok(None);
        }
        thread::sleep(Duration::from_millis(5));
    }
}

/// Runs `cmd` with no stdin, collects stdout and stderr, and kills it if it
/// runs longer than `limit`.
pub fn run(mut cmd: Command, limit: Duration) -> Result<Output, Error> {
    let name = format!("{:?}", cmd.get_program());
    cmd.stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = cmd
        .spawn()
        .map_err(|e| Error::Command(format!("cannot run {name}: {e}")))?;
    let out = drain(child.stdout.take());
    let err = drain(child.stderr.take());
    match wait(&mut child, limit) {
        Ok(Some(status)) => Ok(Output {
            status,
            stdout: join(out),
            stderr: join(err),
        }),
        Ok(None) => {
            let _ = child.kill();
            let _ = child.wait();
            let _ = (join(out), join(err));
            Err(Error::Command(format!(
                "{name} did not finish in {} ms",
                limit.as_millis()
            )))
        }
        Err(e) => {
            let _ = child.kill();
            let _ = child.wait();
            Err(e)
        }
    }
}

impl Output {
    /// A one-line description for error messages.
    pub fn describe(&self) -> String {
        let text = if self.stderr.trim().is_empty() {
            &self.stdout
        } else {
            &self.stderr
        };
        format!("{} ({})", preview(text), self.status)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn collects_output() {
        let mut cmd = Command::new("sh");
        cmd.args(["-c", "echo out; echo err >&2; exit 3"]);
        let out = run(cmd, Duration::from_secs(5)).unwrap();
        assert_eq!(out.stdout, "out\n");
        assert_eq!(out.stderr, "err\n");
        assert_eq!(out.status.code(), Some(3));
    }

    #[test]
    fn kills_on_timeout() {
        let mut cmd = Command::new("sh");
        cmd.args(["-c", "exec sleep 10"]);
        let start = Instant::now();
        let err = run(cmd, Duration::from_millis(100)).unwrap_err();
        assert!(start.elapsed() < Duration::from_secs(5));
        assert!(err.to_string().contains("did not finish"), "{err}");
    }

    #[test]
    fn missing_program() {
        let cmd = Command::new("/nonexistent/xx-dock-test");
        assert!(run(cmd, Duration::from_secs(1)).is_err());
    }
}
