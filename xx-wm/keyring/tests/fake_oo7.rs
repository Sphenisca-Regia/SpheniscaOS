// SPDX-License-Identifier: MPL-2.0
//! The real `xx-keyring` binary against a fake oo7-daemon PAM socket and a
//! fake root helper on a fake system bus.
//!
//! The fake behaves like oo7 0.7.1 as far as the helper can see: it listens
//! on a Unix socket, reads one length-prefixed `(ysayay)` request, and always
//! replies `(true, "")`, even to a wrong secret. Behind that it keeps a
//! "keyring file": the first secret it gets becomes the keyring's (an empty
//! oo7 keyring accepts any secret), and later secrets only open it if they
//! match. Its request decoder is written separately from the crate's
//! encoder, from the GVariant spec.
//!
//! The fake helper answers `Hello`, `KeyringKey` and `KeyringKeyPair` the
//! way docs/helper.md describes, with the real helper's lockout rule; its
//! key is a stand-in for HMAC (any function of pepper and PIN will do for
//! the binary). It uses the crate's own D-Bus encoder; the wire format
//! against the real dbus-daemon and the real helper is covered by
//! xx-wm/tests/test_keyring_e2e.py.

use std::fs;
use std::io::{Read, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use xx_keyring::dbus;
use xx_keyring::wrap::{self, Kind, Version, Wrap};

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

#[derive(Debug, Default)]
struct HelperState {
    pin: Option<String>,
    pepper: u8,
    fails: u32,
    calls: usize,
    /// Answer like a helper from before `KeyringKey`.
    old: bool,
}

impl HelperState {
    fn derive(&self, pin: &str) -> Vec<u8> {
        let mut h: u64 = 0xcbf2_9ce4_8422_2325 ^ u64::from(self.pepper);
        (0..32u8)
            .map(|i| {
                for &b in pin.as_bytes().iter().chain(&[0xff, i]) {
                    h ^= u64::from(b);
                    h = h.wrapping_mul(0x0100_0000_01b3);
                }
                (h >> 24) as u8
            })
            .collect()
    }

    fn pepper_id(&self) -> String {
        self.derive("\0id")[..16]
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect()
    }

    fn retry_after(&self) -> u32 {
        if self.fails < 5 {
            0
        } else {
            (30 * (self.fails - 4)).min(300)
        }
    }

    /// (key, new key, retry, has_pin) as the real helper's keyring_keys.
    fn keys(&mut self, pin: &str, new_pin: Option<&str>) -> (Vec<u8>, Vec<u8>, u32, bool) {
        self.calls += 1;
        let Some(record) = self.pin.clone() else {
            return (self.derive(""), Vec::new(), 0, false);
        };
        if pin.is_empty() || self.retry_after() > 0 {
            return (Vec::new(), Vec::new(), self.retry_after(), true);
        }
        if pin != record {
            self.fails += 1;
            return (Vec::new(), Vec::new(), self.retry_after(), true);
        }
        self.fails = 0;
        let new_key = new_pin.map(|p| self.derive(p)).unwrap_or_default();
        (self.derive(pin), new_key, 0, true)
    }
}

struct FakeHelper {
    stop: Arc<AtomicBool>,
    state: Arc<Mutex<HelperState>>,
    thread: Option<JoinHandle<()>>,
}

impl FakeHelper {
    fn start(socket: &Path, pin: Option<&str>) -> FakeHelper {
        let _ = fs::remove_file(socket);
        let listener = UnixListener::bind(socket).unwrap();
        listener.set_nonblocking(true).unwrap();
        let stop = Arc::new(AtomicBool::new(false));
        let state = Arc::new(Mutex::new(HelperState {
            pin: pin.map(str::to_owned),
            pepper: 1,
            ..HelperState::default()
        }));
        let (stop2, state2) = (stop.clone(), state.clone());
        let thread = thread::spawn(move || {
            while !stop2.load(Ordering::SeqCst) {
                match listener.accept() {
                    Ok((stream, _)) => bus_serve(stream, &state2),
                    Err(_) => thread::sleep(Duration::from_millis(10)),
                }
            }
        });
        FakeHelper {
            stop,
            state,
            thread: Some(thread),
        }
    }

    fn with<T>(&self, f: impl FnOnce(&mut HelperState) -> T) -> T {
        f(&mut self.state.lock().unwrap())
    }
}

impl Drop for FakeHelper {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(t) = self.thread.take() {
            t.join().unwrap();
        }
    }
}

fn bus_line(stream: &mut UnixStream) -> Vec<u8> {
    let mut line = Vec::new();
    let mut byte = [0u8; 1];
    while !line.ends_with(b"\r\n") {
        if stream.read(&mut byte).unwrap() == 0 {
            break;
        }
        line.push(byte[0]);
    }
    line
}

/// One client: SASL EXTERNAL, then method calls until it hangs up.
fn bus_serve(mut stream: UnixStream, state: &Mutex<HelperState>) {
    stream.set_nonblocking(false).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(5)))
        .unwrap();
    let auth = bus_line(&mut stream);
    assert!(auth.starts_with(b"\0AUTH EXTERNAL "), "{auth:?}");
    stream
        .write_all(b"OK 0123456789abcdef0123456789abcdef\r\n")
        .unwrap();
    assert_eq!(bus_line(&mut stream), b"BEGIN\r\n");
    let mut serial = 100;
    loop {
        let deadline = Instant::now() + Duration::from_secs(5);
        let Ok(call) = dbus::read_message(&mut stream, deadline) else {
            return;
        };
        assert_eq!(call.kind, dbus::METHOD_CALL);
        serial += 1;
        let member = call.member.clone().unwrap_or_default();
        let mut body = dbus::Writer::with_capacity(256);
        let (sig, error) = match member.as_str() {
            "Hello" => {
                body.string(b":1.7");
                ("s", None)
            }
            "KeyringKey" | "KeyringKeyPair" if !state.lock().unwrap().old => {
                assert_eq!(
                    call.destination.as_deref(),
                    Some("io.piercingxx.XXWM.Helper1")
                );
                assert_eq!(call.path.as_deref(), Some("/io/piercingxx/XXWM/Helper1"));
                let pair = member == "KeyringKeyPair";
                assert_eq!(call.signature, if pair { "ss" } else { "s" });
                let mut r = call.body();
                let pin = r.string().unwrap().to_owned();
                let new_pin = pair.then(|| r.string().unwrap().to_owned());
                let mut st = state.lock().unwrap();
                let (key, new_key, retry, has_pin) = st.keys(&pin, new_pin.as_deref());
                body.bytes(&key);
                if pair {
                    body.bytes(&new_key);
                }
                body.u32(retry);
                body.boolean(has_pin);
                body.string(st.pepper_id().as_bytes());
                (if pair { "ayayubs" } else { "ayubs" }, None)
            }
            _ => {
                body.string(b"no such method");
                ("s", Some("org.freedesktop.DBus.Error.UnknownMethod"))
            }
        };
        let body = body.into_inner();
        let reply = dbus::encode(
            if error.is_some() {
                dbus::ERROR
            } else {
                dbus::METHOD_RETURN
            },
            serial,
            Some(call.serial),
            Some(":1.7"),
            None,
            None,
            None,
            error,
            sig,
            &body,
        );
        if stream.write_all(&reply).is_err() {
            return;
        }
    }
}

struct Phone {
    root: PathBuf,
    socket: PathBuf,
    bus: PathBuf,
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
            bus: root.join("run/system_bus_socket"),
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

    /// The root helper, holding `pin` (None: no PIN set).
    fn helper(&self, pin: Option<&str>) -> FakeHelper {
        FakeHelper::start(&self.bus, pin)
    }

    fn wrap_lines(&self) -> usize {
        fs::read_to_string(self.wrap()).unwrap().lines().count()
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut cmd = Command::new(BIN);
        cmd.args(args)
            .env_clear()
            .env("HOME", self.root.join("home"))
            .env("XDG_DATA_HOME", self.root.join("share"))
            .env("OO7_PAM_SOCKET", &self.socket)
            .env(
                "DBUS_SYSTEM_BUS_ADDRESS",
                format!("unix:path={}", self.bus.display()),
            )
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
        for stream in [&out.stdout, &out.stderr] {
            assert_no_pin(&String::from_utf8_lossy(stream), &self.root, "the output");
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
    assert_no_pin(&wrap, &phone.root, "the wrap");
}

/// The PINs the tests use. Each is shorter than every value in
/// [`RANDOM_HEX_LENS`].
const PINS: [&str; 3] = ["1234", "5678", "2468"];

/// Lengths of the lowercase-hex values the binary writes, all random or
/// derived from random bytes: the pepper id and a salt (16 bytes), a
/// nonce (24), the secret handed to oo7 (32) and a sealed master (32 plus
/// the 16-byte tag).
const RANDOM_HEX_LENS: [usize; 4] = [32, 48, 64, 96];

/// `text` with what is random by design blanked out, so that a PIN search
/// cannot hit it by chance:
///
/// - the phone's temp root, which holds this process's id (an error
///   naming a file there prints it);
/// - every token (a maximal run of ASCII letters and digits) that is all
///   lowercase hex and exactly one of [`RANDOM_HEX_LENS`] long.
///
/// Nothing else is touched. A PIN printed on its own, inside a word, or
/// glued to a hex value without a separator (which changes that token's
/// length) is still there to be found. The only text that can hide a PIN
/// is a hex value of exactly a random value's length with the PIN's
/// digits inside it, and that cannot be told apart from chance.
fn without_random(text: &str, root: &Path) -> String {
    let text = text.replace(&*root.to_string_lossy(), "<root>");
    let mut out = String::with_capacity(text.len());
    let mut token = String::new();
    let flush = |token: &mut String, out: &mut String| {
        let random = RANDOM_HEX_LENS.contains(&token.len())
            && token
                .bytes()
                .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'));
        out.push_str(if random { "<hex>" } else { token });
        token.clear();
    };
    for c in text.chars() {
        if c.is_ascii_alphanumeric() {
            token.push(c);
        } else {
            flush(&mut token, &mut out);
            out.push(c);
        }
    }
    flush(&mut token, &mut out);
    out
}

/// The first of [`PINS`] found in `text` once the random values are out.
fn pin_in(text: &str, root: &Path) -> Option<&'static str> {
    let text = without_random(text, root);
    PINS.into_iter().find(|pin| text.contains(pin))
}

fn assert_no_pin(text: &str, root: &Path, what: &str) {
    if let Some(pin) = pin_in(text, root) {
        panic!("the PIN {pin} reached {what}: {text:?}");
    }
}

/// The check above, on text where the answer is known: random hex that
/// contains a PIN's digits passes every time, and a PIN that leaks, alone
/// or beside random values, fails.
#[test]
fn the_pin_check_ignores_random_hex_but_not_a_pin() {
    let root = std::env::temp_dir().join("xxk-check-1234");
    let hex_with = |pin: &str, len: usize| {
        let mut s = "0abcdef9".repeat(len / 8);
        s.replace_range(8..8 + pin.len(), pin);
        s
    };
    let leaks = |text: &str| pin_in(text, &root).is_some();
    // Random values of every length the binary writes, each holding a
    // PIN, in a wrap and in an error naming a file under the root.
    for pin in PINS {
        let header = format!("xx-keyring-wrap 2 {}\n", hex_with(pin, 32));
        let entry = format!(
            "entry pin argon2id 64 1 1 {} {} {}\n",
            hex_with(pin, 32),
            hex_with(pin, 48),
            hex_with(pin, 96)
        );
        let secret = hex_with(pin, 64);
        assert!(!leaks(&format!("{header}{entry}")), "{header}{entry}");
        assert!(!leaks(&secret));
        let foreign = format!("xx-keyring: {}/share/x exists", root.display());
        assert!(!leaks(&foreign), "{foreign}");
    }
    // Real leaks, each of them found.
    let random = hex_with("0000", 32);
    for pin in PINS {
        for text in [
            pin.to_owned(),
            format!("{pin}\n"),
            format!("xx-keyring: wrong PIN {pin}"),
            format!("pin={pin};"),
            format!("PIN{pin}"),
            format!("{random}{pin}"),
            format!("{pin}{random}"),
            format!("entry pin argon2id 64 1 1 {random} {pin} {random}"),
            format!("{} {pin}", root.display()),
        ] {
            assert!(leaks(&text), "{text:?} was not caught");
        }
    }
}

fn hex(b: &[u8]) -> String {
    b.iter().map(|b| format!("{b:02x}")).collect()
}

#[test]
fn first_unlock_opens_the_keyring() {
    let phone = Phone::new("first");
    let helper = phone.helper(Some("1234"));
    let daemon = phone.daemon();
    let out = phone.run(&["unlock"], "1234\n");
    assert_eq!(out.status.code(), Some(0), "{out:?}");
    assert!(out.stdout.is_empty());
    let wrap = fs::read_to_string(phone.wrap()).unwrap();
    let key = helper.with(|h| h.derive("1234"));
    assert!(wrap.starts_with(&format!(
        "xx-keyring-wrap 2 {}\n",
        helper.with(|h| h.pepper_id())
    )));
    // The helper's key never shows up anywhere either.
    for text in [&wrap, &String::from_utf8_lossy(&out.stderr).into_owned()] {
        assert!(!text.contains(&hex(&key)));
    }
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
fn wrong_pin_counts_sends_nothing_and_changes_nothing() {
    let phone = Phone::new("wrong");
    let helper = phone.helper(Some("1234"));
    let daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    let before = fs::read(phone.wrap()).unwrap();
    let out = phone.run(&["unlock"], "9999\n");
    assert_eq!(out.status.code(), Some(6));
    assert!(!String::from_utf8_lossy(&out.stderr).contains("9999"));
    assert_eq!(helper.with(|h| h.fails), 1);
    assert_eq!(daemon.seen(|s| s.requests), 1);
    assert_eq!(fs::read(phone.wrap()).unwrap(), before);
}

#[test]
fn lockout_applies_and_reports_the_wait() {
    let phone = Phone::new("lockout");
    let helper = phone.helper(Some("1234"));
    let daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    for _ in 0..4 {
        assert_eq!(phone.code(&["unlock"], "0000\n"), 6);
    }
    let out = phone.run(&["unlock"], "0000\n");
    assert_eq!(out.status.code(), Some(7));
    assert_eq!(String::from_utf8_lossy(&out.stdout).trim(), "30");
    // The right PIN is refused too, and so is a PIN change.
    assert_eq!(phone.code(&["unlock"], "1234\n"), 7);
    assert_eq!(phone.code(&["add"], "1234\n5678\n"), 7);
    assert_eq!(helper.with(|h| h.fails), 5);
    assert_eq!(daemon.seen(|s| s.requests), 1);
}

#[test]
fn pin_change_rewraps_without_rekeying() {
    let phone = Phone::new("change");
    let helper = phone.helper(Some("1234"));
    let daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    // The shell: add before the PIN changes, unlock with the new PIN after.
    assert_eq!(phone.code(&["add"], "1234\n5678\n"), 0);
    assert_eq!(phone.wrap_lines(), 3);
    assert_eq!(
        daemon.seen(|s| s.requests),
        1,
        "add never talks to the daemon"
    );
    helper.with(|h| h.pin = Some("5678".into()));
    assert_eq!(phone.code(&["unlock"], "5678\n"), 0);
    assert_eq!(phone.wrap_lines(), 2, "the old PIN's entry is gone");
    daemon.seen(|s| {
        assert_eq!(s.requests, 2);
        assert_eq!(s.secrets[0], s.secrets[1], "same keyring secret");
        assert!(s.unlocked);
    });
}

#[test]
fn failed_pin_change_is_dropped_again() {
    let phone = Phone::new("rollback");
    let _helper = phone.helper(Some("1234"));
    let _daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    assert_eq!(phone.code(&["add"], "1234\n5678\n"), 0);
    assert_eq!(phone.code(&["drop"], "1234\n5678\n"), 0);
    assert_eq!(phone.wrap_lines(), 2);
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
}

#[test]
fn a_pin_changed_behind_the_shells_back_is_stale_until_added() {
    let phone = Phone::new("stale");
    let helper = phone.helper(Some("1234"));
    let daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    helper.with(|h| h.pin = Some("5678".into()));
    assert_eq!(phone.code(&["unlock"], "5678\n"), 2);
    assert_eq!(phone.code(&["add"], "5678\n1234\n"), 0);
    assert_eq!(phone.code(&["unlock"], "5678\n"), 0);
    daemon.seen(|s| assert_eq!(s.secrets[0], s.secrets[1]));
}

#[test]
fn no_pin_phone_opens_without_asking() {
    let phone = Phone::new("nopin");
    let _helper = phone.helper(None);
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
    let helper = phone.helper(Some("1234"));
    let daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    let calls = helper.with(|h| h.calls);
    assert_eq!(phone.code(&["unlock", "--auto"], ""), 0);
    assert_eq!(daemon.seen(|s| s.requests), 1);
    assert_eq!(helper.with(|h| h.calls), calls, "not even asked");
}

#[test]
fn a_version_1_wrap_is_migrated_by_the_first_unlock() {
    let phone = Phone::new("v1");
    let _helper = phone.helper(Some("1234"));
    let daemon = phone.daemon();
    let master = wrap::new_master().unwrap();
    let mut old = Wrap {
        version: Version::V1,
        entries: Vec::new(),
    };
    let cheap = wrap::KdfParams {
        m_kib: 64,
        t: 1,
        p: 1,
    };
    old.add(Kind::Pin, b"1234", &master, cheap).unwrap();
    fs::create_dir_all(phone.wrap().parent().unwrap()).unwrap();
    fs::write(phone.wrap(), old.serialize()).unwrap();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    let now = Wrap::parse(&fs::read_to_string(phone.wrap()).unwrap()).unwrap();
    assert!(!now.is_v1());
    assert_eq!(now.entries.len(), 1);
    assert!(now.open(Kind::Pin, b"1234").unwrap().is_none());
    daemon.seen(|s| assert_eq!(s.secrets[0], hex(&master[..]).into_bytes()));
}

#[test]
fn a_lost_pepper_is_reset_only_when_asked() {
    let phone = Phone::new("reset");
    let helper = phone.helper(Some("1234"));
    let daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    let oo7 = phone.root.join("share/keyrings/v1");
    fs::create_dir_all(&oo7).unwrap();
    fs::write(oo7.join("login.keyring"), b"old passwords").unwrap();
    let before = fs::read(phone.wrap()).unwrap();
    // A reinstall wiped the helper's pepper.
    helper.with(|h| h.pepper = 2);
    assert_eq!(phone.code(&["unlock"], "1234\n"), 9);
    assert_eq!(phone.code(&["add"], "1234\n5678\n"), 9);
    assert_eq!(fs::read(phone.wrap()).unwrap(), before, "never replaced");
    assert_eq!(phone.code(&["reset"], "0000\n"), 6);
    assert_eq!(phone.code(&["reset"], "1234\n"), 0);
    assert!(!phone.wrap().exists());
    assert!(!oo7.join("login.keyring").exists());
    let moved: Vec<_> = fs::read_dir(&oo7)
        .unwrap()
        .map(|e| e.unwrap().file_name().into_string().unwrap())
        .collect();
    assert_eq!(moved.len(), 1);
    assert!(moved[0].starts_with("login.keyring.reset-"));
    assert_eq!(
        phone.code(&["reset"], "1234\n"),
        10,
        "nothing left to reset"
    );
    // After a restart (a fresh oo7 store) the next unlock starts over.
    drop(daemon);
    fs::remove_file(&phone.store).unwrap();
    let daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    assert!(daemon.seen(|s| s.unlocked));
}

#[test]
fn reset_is_refused_while_the_keyring_opens() {
    let phone = Phone::new("noreset");
    let _helper = phone.helper(Some("1234"));
    let _daemon = phone.daemon();
    assert_eq!(phone.code(&["unlock"], "1234\n"), 0);
    let before = fs::read(phone.wrap()).unwrap();
    assert_eq!(phone.code(&["reset"], "1234\n"), 10);
    assert_eq!(fs::read(phone.wrap()).unwrap(), before);
}

#[test]
fn helper_down_or_too_old_is_exit_8() {
    let phone = Phone::new("nohelper");
    let daemon = phone.daemon();
    let out = phone.run(&["unlock"], "1234\n");
    assert_eq!(out.status.code(), Some(8));
    assert!(!phone.wrap().exists());
    let helper = phone.helper(Some("1234"));
    helper.with(|h| h.old = true);
    let out = phone.run(&["unlock"], "1234\n");
    assert_eq!(out.status.code(), Some(8));
    assert!(String::from_utf8_lossy(&out.stderr).contains("older"));
    assert!(!phone.wrap().exists());
    assert_eq!(daemon.seen(|s| s.requests), 0);
}

#[test]
fn crashed_daemon_restarts_with_its_store() {
    let mut phone = Phone::new("crash");
    let _helper = phone.helper(Some("1234"));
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
    let _helper = phone.helper(Some("1234"));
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
    let _helper = phone.helper(Some("1234"));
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
    assert_eq!(phone.code(&["reset"], "1234\n5678\n"), 64);
    assert_eq!(phone.code(&["unlock"], &"1".repeat(5000)), 64);
    assert!(!phone.wrap().exists());
}
