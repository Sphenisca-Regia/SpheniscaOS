// SPDX-License-Identifier: MPL-2.0
//! Command line. PINs only ever arrive on stdin, one per line; nothing
//! prints a PIN or the keyring secret.
//!
//! ```text
//! xx-keyring unlock          stdin: PIN ('' = no PIN)
//! xx-keyring unlock --auto   no stdin; opens a no-PIN phone's keyring
//! xx-keyring add             stdin: current PIN, new PIN
//! xx-keyring drop            stdin: current PIN, new PIN
//! xx-keyring reset           stdin: PIN; starts a fresh keyring after a
//!                            lost pepper (moves the old one aside)
//! ```
//!
//! Every command but `--auto` on a no-PIN wrap asks the root helper for the
//! wrap key first (`helper`), so every wrong PIN counts against the same
//! lockout as the lock screen.
//!
//! Exit codes:
//!
//! | code | meaning |
//! |---|---|
//! | 0 | ok |
//! | 2 | stale: the helper accepted the PIN but the wrap does not open with it |
//! | 3 | a keyring exists that the wrap did not make |
//! | 4 | the keyring daemon is unavailable or refused |
//! | 5 | the wrap file could not be read or written |
//! | 6 | the helper did not accept the PIN (counted) |
//! | 7 | locked out; the seconds left are printed on stdout |
//! | 8 | the helper is unavailable (or too old for `KeyringKey`) |
//! | 9 | reset: the wrap was sealed under a pepper the helper no longer has, or is damaged; saved passwords from before cannot be opened |
//! | 10 | `reset` refused: the wrap still opens, or there is none |
//! | 64 | usage |
//!
//! Environment: `XDG_DATA_HOME`/`HOME` (where the wrap lives),
//! `OO7_PAM_SOCKET`, `USER`/`LOGNAME`, `XX_KEYRING_WAIT_MS` (how long
//! `unlock` waits for the daemon's socket, default 10000),
//! `DBUS_SYSTEM_BUS_ADDRESS` (the helper's bus; default the standard
//! socket), `XX_KEYRING_ARGON2=m_kib,t,p` (parameters for new entries; for
//! tests).

use std::ffi::OsString;
use std::io::{self, Read};
use std::time::Duration;

use zeroize::Zeroizing;

use crate::helper::{KeySource, SystemHelper};
use crate::hex;
use crate::ops::{self, Ctx, Fail};
use crate::pam;
use crate::store::Paths;
use crate::wrap::{KdfParams, Master, DEFAULT_PARAMS};

pub const EXIT_OK: i32 = 0;
pub const EXIT_STALE: i32 = 2;
pub const EXIT_FOREIGN: i32 = 3;
pub const EXIT_DAEMON: i32 = 4;
pub const EXIT_IO: i32 = 5;
pub const EXIT_WRONG_PIN: i32 = 6;
pub const EXIT_LOCKED_OUT: i32 = 7;
pub const EXIT_HELPER: i32 = 8;
pub const EXIT_RESET: i32 = 9;
pub const EXIT_NOT_RESET: i32 = 10;
pub const EXIT_USAGE: i32 = 64;

/// The most stdin we read: PINs are short.
const MAX_INPUT: usize = 4096;
const DEFAULT_WAIT_MS: u64 = 10_000;
const MAX_WAIT_MS: u64 = 120_000;

const USAGE: &str =
    "usage: xx-keyring unlock [--auto] | add | drop | reset  (PINs on stdin, one per line)";

#[derive(Debug, PartialEq, Eq)]
enum Command {
    Unlock,
    Auto,
    Add,
    Drop,
    Reset,
}

fn parse_args(args: &[OsString]) -> Option<Command> {
    let args: Vec<&str> = args.iter().map(|a| a.to_str()).collect::<Option<_>>()?;
    match args.as_slice() {
        ["unlock"] => Some(Command::Unlock),
        ["unlock", "--auto"] => Some(Command::Auto),
        ["add"] => Some(Command::Add),
        ["drop"] => Some(Command::Drop),
        ["reset"] => Some(Command::Reset),
        _ => None,
    }
}

type Secret = Zeroizing<Vec<u8>>;

/// Read at most `MAX_INPUT` bytes into a buffer that never reallocates (so
/// no stray copy of a PIN is left in freed memory).
fn read_input(mut input: impl Read) -> io::Result<Option<Secret>> {
    let mut buf = Zeroizing::new(vec![0u8; MAX_INPUT + 1]);
    let mut len = 0;
    while len < buf.len() {
        match input.read(&mut buf[len..]) {
            Ok(0) => break,
            Ok(n) => len += n,
            Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
            Err(e) => return Err(e),
        }
    }
    if len > MAX_INPUT {
        return Ok(None);
    }
    buf.truncate(len);
    Ok(Some(buf))
}

/// Split stdin into exactly `count` values, one per line. A final newline
/// is optional and a trailing `\r` is dropped, so `""` and `"\n"` are both
/// the empty PIN.
fn split_values(input: &[u8], count: usize) -> Option<Vec<Secret>> {
    let body = input.strip_suffix(b"\n").unwrap_or(input);
    let values: Vec<Secret> = body
        .split(|&b| b == b'\n')
        .map(|line| Zeroizing::new(line.strip_suffix(b"\r").unwrap_or(line).to_vec()))
        .collect();
    (values.len() == count).then_some(values)
}

fn params_from_env() -> Option<KdfParams> {
    let Some(raw) = std::env::var_os("XX_KEYRING_ARGON2") else {
        return Some(DEFAULT_PARAMS);
    };
    let raw = raw.to_str()?;
    let nums: Vec<u32> = raw
        .split(',')
        .map(|n| n.parse().ok())
        .collect::<Option<_>>()?;
    let [m_kib, t, p] = nums.as_slice() else {
        return None;
    };
    let params = KdfParams {
        m_kib: *m_kib,
        t: *t,
        p: *p,
    };
    params.is_sane().then_some(params)
}

fn wait_from_env() -> Duration {
    let ms = std::env::var("XX_KEYRING_WAIT_MS")
        .ok()
        .and_then(|v| v.parse::<u64>().ok())
        .unwrap_or(DEFAULT_WAIT_MS)
        .min(MAX_WAIT_MS);
    Duration::from_millis(ms)
}

/// No core dumps and no ptrace by other processes of the same user while
/// the PIN and the secret are in memory. Best effort.
fn harden() {
    use rustix::process::{setrlimit, Resource, Rlimit};
    let _ = setrlimit(
        Resource::Core,
        Rlimit {
            current: Some(0),
            maximum: Some(0),
        },
    );
    #[cfg(any(target_os = "linux", target_os = "android"))]
    {
        use rustix::process::{set_dumpable_behavior, DumpableBehavior};
        let _ = set_dumpable_behavior(DumpableBehavior::NotDumpable);
    }
}

fn report(fail: Fail) -> i32 {
    match fail {
        Fail::WrongPin => {
            eprintln!("xx-keyring: the PIN was not accepted");
            EXIT_WRONG_PIN
        }
        Fail::LockedOut(seconds) => {
            eprintln!("xx-keyring: too many wrong PINs; try again in {seconds} s");
            println!("{seconds}");
            EXIT_LOCKED_OUT
        }
        Fail::Unavailable(why) => {
            eprintln!("xx-keyring: the PIN service cannot be asked: {why}");
            EXIT_HELPER
        }
        Fail::Stale => {
            eprintln!(
                "xx-keyring: the PIN was accepted but does not open the keyring wrap \
                 (the PIN changed without the shell; see the keyring README)"
            );
            EXIT_STALE
        }
        Fail::Reset => {
            eprintln!(
                "xx-keyring: the wrap was sealed before the PIN service was reset; \
                 saved passwords from before the reset can't be opened (`reset` starts a fresh keyring)"
            );
            EXIT_RESET
        }
        Fail::Damaged => {
            eprintln!(
                "xx-keyring: the wrap file is damaged; saved passwords can't be opened \
                 (`reset` starts a fresh keyring)"
            );
            EXIT_RESET
        }
        Fail::NotReset => {
            eprintln!("xx-keyring: nothing to reset: the keyring still opens (or there is none)");
            EXIT_NOT_RESET
        }
        Fail::Foreign(path) => {
            eprintln!(
                "xx-keyring: {} exists but has no wrap; leaving it alone (see the keyring README)",
                path.display()
            );
            EXIT_FOREIGN
        }
        Fail::Store(e) => {
            eprintln!("xx-keyring: {e}");
            EXIT_IO
        }
    }
}

fn send(master: &Master) -> i32 {
    let secret = hex::encode(&master[..]);
    match pam::unlock(
        &pam::socket_path(),
        &pam::user_name(),
        &secret,
        wait_from_env(),
    ) {
        Ok(()) => EXIT_OK,
        Err(e) => {
            eprintln!("xx-keyring: {e}");
            EXIT_DAEMON
        }
    }
}

/// Run with the process's arguments (without argv[0]) and stdin, asking
/// the helper on the system bus.
pub fn run(args: &[OsString], stdin: impl Read) -> i32 {
    run_with(args, stdin, &mut SystemHelper::from_env())
}

/// Run with keys from `src`.
pub fn run_with(args: &[OsString], stdin: impl Read, src: &mut dyn KeySource) -> i32 {
    harden();
    let Some(command) = parse_args(args) else {
        eprintln!("{USAGE}");
        return EXIT_USAGE;
    };
    let Some(params) = params_from_env() else {
        eprintln!("xx-keyring: XX_KEYRING_ARGON2 must be m_kib,t,p within bounds");
        return EXIT_USAGE;
    };
    let Some(paths) = Paths::from_env() else {
        eprintln!("xx-keyring: neither XDG_DATA_HOME nor HOME is an absolute path");
        return EXIT_IO;
    };
    let ctx = Ctx { paths, params };

    if command == Command::Auto {
        return match ops::auto(&ctx, src) {
            Ok(Some(master)) => send(&master),
            Ok(None) => EXIT_OK,
            Err(fail) => report(fail),
        };
    }

    let count = match command {
        Command::Unlock | Command::Reset => 1,
        _ => 2,
    };
    let input = match read_input(stdin) {
        Ok(Some(input)) => input,
        Ok(None) => {
            eprintln!("xx-keyring: stdin is longer than {MAX_INPUT} bytes");
            return EXIT_USAGE;
        }
        Err(e) => {
            eprintln!("xx-keyring: reading stdin: {e}");
            return EXIT_IO;
        }
    };
    let Some(values) = split_values(&input, count) else {
        eprintln!("xx-keyring: expected {count} line(s) on stdin");
        return EXIT_USAGE;
    };

    let result = match command {
        Command::Unlock => match ops::unlock(&ctx, src, &values[0]) {
            Ok(master) => return send(&master),
            Err(fail) => Err(fail),
        },
        Command::Add => ops::add(&ctx, src, &values[0], &values[1]),
        Command::Drop => ops::remove(&ctx, src, &values[0], &values[1]),
        Command::Reset => {
            let stamp = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map_or(0, |d| d.as_secs());
            ops::reset(&ctx, src, &values[0], stamp)
        }
        Command::Auto => unreachable!("handled above"),
    };
    match result {
        Ok(()) => EXIT_OK,
        Err(fail) => report(fail),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn os(args: &[&str]) -> Vec<OsString> {
        args.iter().map(OsString::from).collect()
    }

    #[test]
    fn arguments() {
        assert_eq!(parse_args(&os(&["unlock"])), Some(Command::Unlock));
        assert_eq!(parse_args(&os(&["unlock", "--auto"])), Some(Command::Auto));
        assert_eq!(parse_args(&os(&["add"])), Some(Command::Add));
        assert_eq!(parse_args(&os(&["drop"])), Some(Command::Drop));
        assert_eq!(parse_args(&os(&["reset"])), Some(Command::Reset));
        assert_eq!(parse_args(&os(&["reset", "1234"])), None);
        assert_eq!(parse_args(&os(&[])), None);
        assert_eq!(parse_args(&os(&["unlock", "1234"])), None);
        assert_eq!(parse_args(&os(&["add", "--auto"])), None);
    }

    #[test]
    fn stdin_lines() {
        let one = |s: &[u8]| split_values(s, 1).map(|v| v[0].to_vec());
        assert_eq!(one(b""), Some(vec![]));
        assert_eq!(one(b"\n"), Some(vec![]));
        assert_eq!(one(b"1234"), Some(b"1234".to_vec()));
        assert_eq!(one(b"1234\r\n"), Some(b"1234".to_vec()));
        assert_eq!(one(b"12\n34\n"), None);
        let two = split_values(b"1234\n\n", 2).unwrap();
        assert_eq!(
            (two[0].as_slice(), two[1].as_slice()),
            (&b"1234"[..], &b""[..])
        );
        assert!(split_values(b"1234\n", 2).is_none());
    }

    #[test]
    fn stdin_is_capped() {
        assert!(read_input(&[b'1'; MAX_INPUT][..]).unwrap().is_some());
        assert!(read_input(&[b'1'; MAX_INPUT + 1][..]).unwrap().is_none());
    }
}
