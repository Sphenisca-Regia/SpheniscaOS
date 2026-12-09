// SPDX-License-Identifier: MPL-2.0
//! The real `xx-keyring` binary against a fake oo7-daemon PAM socket.
//!
//! The fake behaves like oo7 0.7.1 as far as the helper can see: it listens
//! on a Unix socket, reads one length-prefixed `(ysayay)` request, and always
//! replies `(true, "")`, even to a wrong secret. Behind that it keeps a
//! "keyring file": the first secret it gets becomes the keyring's (an empty
//! oo7 keyring accepts any secret), and later secrets only open it if they
//! match. Its request decoder is written separately from the crate's
//! encoder, from the GVariant spec.

use std::fs;
use std::io::{Read, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;

const BIN: &str = env!("CARGO_BIN_EXE_xx-keyring");

#[derive(Default, Debug)]
struct Seen {
    requests: usize,
    unlocked: bool,
    users: Vec<String>,
    secrets: Vec<Vec<u8>>,
}

struct FakeOo7 {
    stop: Arc<AtomicBool>,
    seen: Arc<Mutex<Seen>>,
    thread: Option<JoinHandle<()>>,
}

/// Decode `(ysayay)` independently of the crate: the framing offsets sit
/// at the end, last one first.
fn decode_request(data: &[u8]) -> (u8, String, Vec<u8>, Vec<u8>) {
    let n = data.len();
    let w = if n <= 0xff {
        1
    } else if n <= 0xffff {
        2
    } else {
        4
    };
    let read = |at: usize| {
        let mut v = 0usize;
        for (i, b) in data[at..at + w].iter().enumerate() {
            v |= usize::from(*b) << (8 * i);
        }
        v
    };
    let end_user = read(n - w);
    let end_old = read(n - 2 * w);
    assert_eq!(data[end_user - 1], 0, "user name is NUL-terminated");
    let user = String::from_utf8(data[1..end_user - 1].to_vec()).unwrap();
    (
        data[0],
        user,
        data[end_user..end_old].to_vec(),
        data[end_old..n - 2 * w].to_vec(),
    )
}

impl FakeOo7 {
    /// Listen on `socket`; `store` is the fake's keyring file. A stale
    /// socket file is replaced, as a restarted daemon would.
    fn start(socket: &Path, store: &Path) -> FakeOo7 {
        let _ = fs::remove_file(socket);
        let listener = UnixListener::bind(socket).unwrap();
        listener.set_nonblocking(true).unwrap();
        let stop = Arc::new(AtomicBool::new(false));
        let seen = Arc::new(Mutex::new(Seen::default()));
        let (stop2, seen2, store) = (stop.clone(), seen.clone(), store.to_path_buf());
        let thread = thread::spawn(move || {
            while !stop2.load(Ordering::SeqCst) {
                match listener.accept() {
                    Ok((stream, _)) => serve(stream, &store, &seen2),
                    Err(_) => thread::sleep(Duration::from_millis(10)),
                }
            }
            // Dropping the listener leaves the socket file behind, like a
            // daemon that crashed.
        });
        FakeOo7 {
            stop,
            seen,
            thread: Some(thread),
        }
    }

    fn stop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(t) = self.thread.take() {
            t.join().unwrap();
        }
    }

    fn seen<T>(&self, f: impl FnOnce(&Seen) -> T) -> T {
        f(&self.seen.lock().unwrap())
    }
}

impl Drop for FakeOo7 {
    fn drop(&mut self) {
        self.stop();
    }
}

fn serve(mut stream: UnixStream, store: &Path, seen: &Mutex<Seen>) {
    stream.set_nonblocking(false).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(5)))
        .unwrap();
    let mut len = [0u8; 4];
    stream.read_exact(&mut len).unwrap();
    let mut body = vec![0u8; u32::from_le_bytes(len) as usize];
    stream.read_exact(&mut body).unwrap();
    let (op, user, old, new) = decode_request(&body);
    assert_eq!(op, 0, "only Unlock is ever sent");
    assert!(old.is_empty());
    {
        let mut seen = seen.lock().unwrap();
        seen.requests += 1;
        seen.users.push(user);
        match fs::read(store) {
            Err(_) => {
                fs::write(store, &new).unwrap();
                seen.unlocked = true;
            }
            Ok(secret) => seen.unlocked = secret == new,
        }
        seen.secrets.push(new);
    }
    // (true, ""): one byte for the boolean, then the empty string's NUL.
    stream.write_all(&[2, 0, 0, 0, 1, 0]).unwrap();
}

struct Phone {
    root: PathBuf,
    socket: PathBuf,
    store: PathBuf,
    wait_ms: u32,
}

impl Phone {
    fn new(tag: &str) -> Phone {
        let root = std::env::temp_dir().join(format!("xxk-{tag}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(root.join("run")).unwrap();
        fs::create_dir_all(root.join("home")).unwrap();
        Phone {
            socket: root.join("run/oo7-pam.sock"),
            store: root.join("fake-oo7-login.keyring"),
            root,
            wait_ms: 500,
        }
    }

    fn wrap(&self) -> PathBuf {
        self.root.join("share/xx-os/keyring.wrap")
    }

    fn daemon(&self) -> FakeOo7 {
        FakeOo7::start(&self.socket, &self.store)
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut cmd = Command::new(BIN);
        cmd.args(args)
            .env_clear()
            .env("HOME", self.root.join("home"))
            .env("XDG_DATA_HOME", self.root.join("share"))
            .env("OO7_PAM_SOCKET", &self.socket)
            .env("USER", "phone")
            .env("XX_KEYRING_WAIT_MS", self.wait_ms.to_string())
            .env("XX_KEYRING_ARGON2", "64,1,1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        cmd
    }

    /// Run with `stdin` piped in (PINs never go on the command line).
    fn run(&self, args: &[&str], stdin: &str) -> Output {
        let mut child = self.command(args).spawn().unwrap();
        child
            .stdin
            .take()
            .unwrap()
            .write_all(stdin.as_bytes())
            .unwrap();
        let out = child.wait_with_output().unwrap();
        for secret in ["1234", "5678", "2468"] {
            for stream in [&out.stdout, &out.stderr] {
                assert!(
                    !String::from_utf8_lossy(stream).contains(secret),
                    "a PIN reached the output"
                );
            }
        }
        out
    }

    fn code(&self, args: &[&str], stdin: &str) -> i32 {
        self.run(args, stdin).status.code().unwrap()
    }
}

impl Drop for Phone {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.root);
    }
}

fn assert_secret_stays_hidden(phone: &Phone, out: &Output, secret: &[u8]) {
    let secret = String::from_utf8_lossy(secret).into_owned();
    assert_eq!(secret.len(), 64, "the secret is the master in hex");
    assert!(!String::from_utf8_lossy(&out.stdout).contains(&secret));
    assert!(!String::from_utf8_lossy(&out.stderr).contains(&secret));
    let wrap = fs::read_to_string(phone.wrap()).unwrap();
    assert!(!wrap.contains(&secret));
    assert!(!wrap.contains("1234"));
}

#[test]
fn first_unlock_opens_the_keyring() {
    let phone = Phone::new("first");
    let daemon = phone.daemon();
    let out = phone.run(&["unlock"], "1234\n");
    assert_eq!(out.status.code(), Some(0));
    assert!(out.stdout.is_empty());
    daemon.seen(|s| {
        assert_eq!(s.requests, 1);
        assert!(s.unlocked);
        assert_eq!(s.users, ["phone"]);
        assert_secret_stays_hidden(&phone, &out, &s.secrets[0]);
    });
    // The next boot's first unlock hands over the same secret.
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    daemon.seen(|s| {
        assert_eq!(s.secrets[0], s.secrets[1]);
        assert!(s.unlocked);
    });
}

#[test]
fn wrong_pin_sends_nothing_and_changes_nothing() {
    let phone = Phone::new("wrong");
    let daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    let before = fs::read(phone.wrap()).unwrap();
    let out = phone.run(&["unlock"], "9999\n");
    assert_eq!(out.status.code(), Some(2));
    assert!(!String::from_utf8_lossy(&out.stderr).contains("9999"));
    assert_eq!(daemon.seen(|s| s.requests), 1);
    assert_eq!(fs::read(phone.wrap()).unwrap(), before);
}

#[test]
fn pin_change_rewraps_without_rekeying() {
    let phone = Phone::new("change");
    let daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    // The shell: add before the PIN changes, unlock with the new PIN after.
    assert_eq!(phone.code(&["add"], "1234\n5678\n"), 0);
    assert_eq!(
        daemon.seen(|s| s.requests),
        1,
        "add never talks to the daemon"
    );
    assert_eq!(phone.code(&["unlock"], "5678\n"), 0);
    assert_eq!(phone.code(&["unlock"], "1234\n"), 2, "the old PIN is gone");
    daemon.seen(|s| {
        assert_eq!(s.requests, 2);
        assert_eq!(s.secrets[0], s.secrets[1], "same keyring secret");
        assert!(s.unlocked);
    });
}

#[test]
fn failed_pin_change_is_dropped_again() {
    let phone = Phone::new("rollback");
    let _daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    assert_eq!(phone.code(&["add"], "1234\n5678\n"), 0);
    assert_eq!(phone.code(&["drop"], "1234\n5678\n"), 0);
    assert_eq!(phone.code(&["unlock"], "5678\n"), 2);
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
}

#[test]
fn no_pin_phone_opens_without_asking() {
    let phone = Phone::new("nopin");
    let daemon = phone.daemon();
    // Before the shell has ever run, the daemon's start hook does nothing.
    assert_eq!(phone.code(&["unlock", "--auto"], ""), 0);
    assert_eq!(daemon.seen(|s| s.requests), 0);
    // The shell's start-up with no PIN creates the wrap and opens it.
    assert_eq!(phone.code(&["unlock"], "\n"), 0);
    // A later daemon start opens it again with no stdin at all.
    assert_eq!(phone.code(&["unlock", "--auto"], ""), 0);
    daemon.seen(|s| {
        assert_eq!(s.requests, 2);
        assert_eq!(s.secrets[0], s.secrets[1]);
        assert!(s.unlocked);
    });
}

#[test]
fn auto_never_opens_a_pin_phone() {
    let phone = Phone::new("autopin");
    let daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    assert_eq!(phone.code(&["unlock", "--auto"], ""), 0);
    assert_eq!(daemon.seen(|s| s.requests), 1);
}

#[test]
fn crashed_daemon_restarts_with_its_store() {
    let mut phone = Phone::new("crash");
    let mut daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    let first = daemon.seen(|s| s.secrets[0].clone());
    daemon.stop();
    assert!(phone.socket.exists(), "the crash leaves a stale socket");

    // The unlock waits for the daemon to come back.
    phone.wait_ms = 10_000;
    let mut child = phone.command(&["unlock"]).spawn().unwrap();
    child.stdin.take().unwrap().write_all(b"1234\n").unwrap();
    thread::sleep(Duration::from_millis(400));
    let daemon = phone.daemon();
    let out = child.wait_with_output().unwrap();
    assert_eq!(out.status.code(), Some(0));
    daemon.seen(|s| {
        assert_eq!(s.requests, 1);
        assert_eq!(s.secrets[0], first);
        assert!(s.unlocked, "the restarted daemon's store still opens");
    });
}

#[test]
fn daemon_down_is_exit_4() {
    let phone = Phone::new("down");
    let out = phone.run(&["unlock"], "1234\n");
    assert_eq!(out.status.code(), Some(4));
    // The wrap was made, so the next unlock hands over the same secret.
    let daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    assert!(daemon.seen(|s| s.unlocked));
}

#[test]
fn a_keyring_the_wrap_did_not_make_is_left_alone() {
    let phone = Phone::new("foreign");
    let daemon = phone.daemon();
    let v1 = phone.root.join("share/keyrings/v1");
    fs::create_dir_all(&v1).unwrap();
    fs::write(v1.join("login.keyring"), b"someone else's").unwrap();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 3);
    assert_eq!(daemon.seen(|s| s.requests), 0);
    assert!(!phone.wrap().exists());
}

#[test]
fn usage_errors() {
    let phone = Phone::new("usage");
    assert_eq!(phone.code(&[], ""), 64);
    assert_eq!(phone.code(&["unlock", "1234"], ""), 64);
    assert_eq!(phone.code(&["add"], "1234\n"), 64);
    assert_eq!(phone.code(&["unlock"], &"1".repeat(5000)), 64);
    assert!(!phone.wrap().exists());
}
