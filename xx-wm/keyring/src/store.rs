// SPDX-License-Identifier: MPL-2.0
//! Where the wrap lives and how it is read and replaced.
//!
//! `$XDG_DATA_HOME/xx-os/keyring.wrap` (else `~/.local/share/...`), mode
//! 0600. Every change is read-modify-write under an exclusive `flock` on
//! `keyring.wrap.lock`, and lands with a rename after an fsync, so a crash
//! leaves either the old wrap or the new one, never half of either.

use std::fs::{self, DirBuilder, File, OpenOptions};
use std::io::{self, Read, Write};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Path, PathBuf};

use crate::wrap::{self, Wrap};

#[derive(Debug, Clone)]
pub struct Paths {
    pub data_home: PathBuf,
}

impl Paths {
    /// From `XDG_DATA_HOME` (if absolute) or `HOME`.
    pub fn from_env() -> Option<Paths> {
        let absolute = |name: &str| {
            std::env::var_os(name)
                .map(PathBuf::from)
                .filter(|p| p.is_absolute())
        };
        let data_home = absolute("XDG_DATA_HOME")
            .or_else(|| absolute("HOME").map(|h| h.join(".local/share")))?;
        Some(Paths { data_home })
    }

    pub fn dir(&self) -> PathBuf {
        self.data_home.join("xx-os")
    }

    pub fn wrap(&self) -> PathBuf {
        self.dir().join("keyring.wrap")
    }

    fn lock(&self) -> PathBuf {
        self.dir().join("keyring.wrap.lock")
    }

    /// A login keyring that the wrap did not make: oo7's own file or a
    /// gnome-keyring one that oo7 would migrate.
    pub fn foreign_keyring(&self) -> Option<PathBuf> {
        [
            self.data_home.join("keyrings/v1/login.keyring"),
            self.data_home.join("keyrings/login.keyring"),
        ]
        .into_iter()
        .find(|p| p.exists())
    }
}

#[derive(Debug)]
pub enum Error {
    Io(io::Error),
    Wrap(wrap::Error),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Io(e) => write!(f, "{e}"),
            Error::Wrap(e) => write!(f, "{e}"),
        }
    }
}

impl std::error::Error for Error {}

impl From<io::Error> for Error {
    fn from(e: io::Error) -> Error {
        Error::Io(e)
    }
}

impl From<wrap::Error> for Error {
    fn from(e: wrap::Error) -> Error {
        Error::Wrap(e)
    }
}

/// Held while a command reads and rewrites the wrap; released on drop.
pub struct Lock {
    _file: File,
}

fn ensure_dir(dir: &Path) -> io::Result<()> {
    DirBuilder::new().recursive(true).mode(0o700).create(dir)
}

/// Take the exclusive lock (blocks while another `xx-keyring` holds it).
pub fn lock(paths: &Paths) -> Result<Lock, Error> {
    ensure_dir(&paths.dir())?;
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .open(paths.lock())?;
    rustix::fs::flock(&file, rustix::fs::FlockOperation::LockExclusive).map_err(io::Error::from)?;
    Ok(Lock { _file: file })
}

/// The wrap, or `None` if there is none yet.
pub fn read(paths: &Paths) -> Result<Option<Wrap>, Error> {
    let file = match File::open(paths.wrap()) {
        Ok(f) => f,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(e.into()),
    };
    let mut raw = Vec::new();
    file.take(wrap::MAX_FILE as u64 + 1).read_to_end(&mut raw)?;
    if raw.len() > wrap::MAX_FILE {
        return Err(wrap::Error::Format("too large").into());
    }
    let text = std::str::from_utf8(&raw).map_err(|_| wrap::Error::Format("not text"))?;
    Ok(Some(Wrap::parse(text)?))
}

/// Replace the wrap atomically. Call with the lock held. Only version 2 is
/// ever written.
pub fn write(paths: &Paths, wrap: &Wrap, _lock: &Lock) -> Result<(), Error> {
    if wrap.is_v1() {
        return Err(wrap::Error::Format("refusing to write a version 1 wrap").into());
    }
    let dir = paths.dir();
    ensure_dir(&dir)?;
    let tmp = dir.join(format!(".keyring.wrap.{}.tmp", std::process::id()));
    // A leftover from a crashed run; nothing else writes here under the lock.
    let _ = fs::remove_file(&tmp);
    let result = (|| -> io::Result<()> {
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&tmp)?;
        file.write_all(wrap.serialize().as_bytes())?;
        file.sync_all()?;
        #[cfg(test)]
        crash::point(crash::Point::BeforeRename)?;
        fs::rename(&tmp, paths.wrap())?;
        #[cfg(test)]
        crash::point(crash::Point::AfterRename)?;
        File::open(&dir)?.sync_all()
    })();
    if result.is_err() {
        let _ = fs::remove_file(&tmp);
    }
    result.map_err(Error::from)
}

/// Move `path` aside to `<name>.reset-<stamp>` (never over an existing
/// file). `Ok(false)` if there was nothing to move.
pub fn move_aside(path: &Path, stamp: u64) -> io::Result<bool> {
    if fs::symlink_metadata(path).is_err() {
        return Ok(false);
    }
    let mut name = path.file_name().unwrap_or_default().to_os_string();
    name.push(format!(".reset-{stamp}"));
    let target = path.with_file_name(name);
    // A hard link refuses to replace an existing file; rename would not.
    fs::hard_link(path, &target)?;
    fs::remove_file(path)?;
    if let Some(dir) = path.parent() {
        File::open(dir)?.sync_all()?;
    }
    Ok(true)
}

/// Crash injection for the tests: make the n-th wrap write of this thread
/// stop at a point, as if the process died there.
#[cfg(test)]
pub mod crash {
    use std::cell::Cell;
    use std::io;

    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    pub enum Point {
        /// The new file is written and synced but not yet in place.
        BeforeRename,
        /// The new file is in place.
        AfterRename,
    }

    thread_local! {
        static PLAN: Cell<Option<(usize, Point)>> = const { Cell::new(None) };
        static SEEN: Cell<usize> = const { Cell::new(0) };
    }

    /// Stop the `nth` (0-based) write from now at `at`.
    pub fn arm(nth: usize, at: Point) {
        PLAN.with(|p| p.set(Some((nth, at))));
        SEEN.with(|s| s.set(0));
    }

    pub fn disarm() {
        PLAN.with(|p| p.set(None));
    }

    pub(super) fn point(at: Point) -> io::Result<()> {
        let Some((nth, planned)) = PLAN.with(Cell::get) else {
            return Ok(());
        };
        let seen = SEEN.with(Cell::get);
        if at == Point::AfterRename {
            SEEN.with(|s| s.set(seen + 1));
        }
        if seen == nth && at == planned {
            PLAN.with(|p| p.set(None));
            return Err(io::Error::other("injected crash"));
        }
        Ok(())
    }
}

/// A fresh temp directory for one test, and paths inside it.
#[cfg(test)]
pub fn temp_paths(tag: &str) -> (PathBuf, Paths) {
    let root = std::env::temp_dir().join(format!(
        "xx-keyring-store-{tag}-{}-{:?}",
        std::process::id(),
        std::thread::current().id()
    ));
    let _ = fs::remove_dir_all(&root);
    fs::create_dir_all(&root).unwrap();
    let paths = Paths {
        data_home: root.join("share"),
    };
    (root, paths)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::wrap::{new_master, Kind, CHEAP};
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn missing_wrap_reads_as_none() {
        let (root, paths) = temp_paths("missing");
        assert!(read(&paths).unwrap().is_none());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn write_then_read_with_private_modes() {
        let (root, paths) = temp_paths("modes");
        let master = new_master().unwrap();
        let mut wrap = Wrap::new("0123456789abcdef");
        wrap.add(Kind::Pin, &[1; 32], &master, CHEAP).unwrap();
        let guard = lock(&paths).unwrap();
        write(&paths, &wrap, &guard).unwrap();
        drop(guard);
        assert_eq!(read(&paths).unwrap().unwrap(), wrap);
        let mode = |p: PathBuf| fs::metadata(p).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode(paths.wrap()), 0o600);
        assert_eq!(mode(paths.dir()), 0o700);
        let leftovers: Vec<_> = fs::read_dir(paths.dir())
            .unwrap()
            .map(|e| e.unwrap().file_name())
            .filter(|n| n.to_string_lossy().ends_with(".tmp"))
            .collect();
        assert!(leftovers.is_empty());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn version_1_is_never_written() {
        let (root, paths) = temp_paths("v1");
        let wrap = crate::wrap::v1(&[b"1234"], &new_master().unwrap());
        let guard = lock(&paths).unwrap();
        assert!(write(&paths, &wrap, &guard).is_err());
        assert!(!paths.wrap().exists());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn injected_crashes_leave_old_or_new() {
        let (root, paths) = temp_paths("crash");
        let master = new_master().unwrap();
        let mut a = Wrap::new("0123456789abcdef");
        a.add(Kind::Pin, &[1; 32], &master, CHEAP).unwrap();
        let mut b = a.clone();
        b.add(Kind::Pin, &[2; 32], &master, CHEAP).unwrap();
        let guard = lock(&paths).unwrap();
        write(&paths, &a, &guard).unwrap();
        crash::arm(0, crash::Point::BeforeRename);
        assert!(write(&paths, &b, &guard).is_err());
        assert_eq!(read(&paths).unwrap().unwrap(), a);
        crash::arm(0, crash::Point::AfterRename);
        assert!(write(&paths, &b, &guard).is_err());
        assert_eq!(read(&paths).unwrap().unwrap(), b);
        crash::disarm();
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn move_aside_never_replaces() {
        let (root, paths) = temp_paths("aside");
        fs::create_dir_all(paths.dir()).unwrap();
        let f = paths.wrap();
        assert!(!move_aside(&f, 5).unwrap());
        fs::write(&f, b"one").unwrap();
        assert!(move_aside(&f, 5).unwrap());
        assert!(!f.exists());
        let moved = paths.dir().join("keyring.wrap.reset-5");
        assert_eq!(fs::read(&moved).unwrap(), b"one");
        fs::write(&f, b"two").unwrap();
        assert!(move_aside(&f, 5).is_err());
        assert_eq!(fs::read(&moved).unwrap(), b"one");
        assert_eq!(fs::read(&f).unwrap(), b"two");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn damaged_wrap_is_an_error_not_none() {
        let (root, paths) = temp_paths("damaged");
        fs::create_dir_all(paths.dir()).unwrap();
        fs::write(paths.wrap(), "garbage\n").unwrap();
        assert!(matches!(read(&paths), Err(Error::Wrap(_))));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn foreign_keyrings_are_found() {
        let (root, paths) = temp_paths("foreign");
        assert!(paths.foreign_keyring().is_none());
        fs::create_dir_all(paths.data_home.join("keyrings")).unwrap();
        fs::write(paths.data_home.join("keyrings/login.keyring"), b"x").unwrap();
        assert!(paths.foreign_keyring().is_some());
        fs::remove_dir_all(root).unwrap();
    }
}
