// SPDX-License-Identifier: MPL-2.0
//! xx-dock's files, all replaced atomically (write or link a temporary name,
//! then rename over the real one), so a reader or a crash never sees half a
//! file or a missing link.
//!
//! * `$XDG_CONFIG_HOME/hypr/xx/active`: symlink to the profile directory
//!   (`<profiles_root>/handset` or `.../desk`), read by the entry file
//!   `hyprland.lua` on every load.
//! * `$XDG_RUNTIME_DIR/xx-dock/mode`: the mode, one word and a newline.
//! * `$XDG_RUNTIME_DIR/xx-dock/state.json`: the status document.
//! * `$XDG_RUNTIME_DIR/xx-dock/applied`: the apply journal.
use std::fs;
use std::io::{self, Read, Write};
use std::os::unix::fs::DirBuilderExt;
use std::path::{Path, PathBuf};

use serde_json::{json, Value};

use crate::error::Error;
use crate::mode::Mode;
use crate::system::{Files, Journal, Link};

const MAX_READ: u64 = 64 << 10;

/// Creates `dir` (mode 0700 for new directories) and its parents.
pub fn ensure_dir(dir: &Path, private: bool) -> io::Result<()> {
    let mut b = fs::DirBuilder::new();
    b.recursive(true);
    if private {
        b.mode(0o700);
    }
    b.create(dir)
}

fn temp_name(path: &Path) -> Result<PathBuf, Error> {
    let name = path
        .file_name()
        .ok_or_else(|| Error::BadArgument(format!("{} has no file name", path.display())))?;
    let mut tmp = std::ffi::OsString::from(".");
    tmp.push(name);
    tmp.push(format!(".xx-dock-{}", std::process::id()));
    Ok(path.with_file_name(tmp))
}

fn sync_dir(dir: &Path) {
    // Best effort: on tmpfs and most filesystems the rename is already safe.
    if let Ok(d) = fs::File::open(dir) {
        let _ = d.sync_all();
    }
}

/// Writes `contents` to `path` atomically.
pub fn write_atomic(path: &Path, contents: &[u8]) -> Result<(), Error> {
    let tmp = temp_name(path)?;
    let result = (|| {
        let mut f = fs::File::create(&tmp)?;
        f.write_all(contents)?;
        f.sync_all()?;
        fs::rename(&tmp, path)
    })();
    if result.is_err() {
        let _ = fs::remove_file(&tmp);
    }
    result?;
    if let Some(dir) = path.parent() {
        sync_dir(dir);
    }
    Ok(())
}

/// Points the symlink `link` at `target` atomically: a new link under a
/// temporary name, renamed over the old one. Refuses to replace anything
/// that is not a symlink.
pub fn point_link(link: &Path, target: &Path) -> Result<(), Error> {
    match fs::symlink_metadata(link) {
        Ok(m) if !m.file_type().is_symlink() => {
            return Err(Error::BadArgument(format!(
                "{} is not a symlink; not replacing it",
                link.display()
            )))
        }
        Ok(_) => {}
        Err(e) if e.kind() == io::ErrorKind::NotFound => {}
        Err(e) => return Err(e.into()),
    }
    let tmp = temp_name(link)?;
    match fs::remove_file(&tmp) {
        Ok(()) => {}
        Err(e) if e.kind() == io::ErrorKind::NotFound => {}
        Err(e) => return Err(e.into()),
    }
    std::os::unix::fs::symlink(target, &tmp)?;
    if let Err(e) = fs::rename(&tmp, link) {
        let _ = fs::remove_file(&tmp);
        return Err(e.into());
    }
    if let Some(dir) = link.parent() {
        sync_dir(dir);
    }
    Ok(())
}

pub fn read_link(link: &Path) -> Result<Link, Error> {
    match fs::symlink_metadata(link) {
        Ok(m) if m.file_type().is_symlink() => Ok(Link::Points(fs::read_link(link)?)),
        Ok(_) => Ok(Link::NotALink),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(Link::Missing),
        Err(e) => Err(e.into()),
    }
}

fn read_small(path: &Path) -> Result<Option<String>, Error> {
    match fs::File::open(path) {
        Ok(f) => {
            let mut bytes = Vec::new();
            f.take(MAX_READ).read_to_end(&mut bytes)?;
            Ok(Some(String::from_utf8_lossy(&bytes).into_owned()))
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e.into()),
    }
}

/// The text xx-dock writes to the mode file.
pub fn mode_text(mode: Mode) -> String {
    format!("{mode}\n")
}

/// Reads a mode file with `xx-hypr-ipc`'s own reader (`hypr_ipc::mode`),
/// which follows the profile's `mode.lua`: one word, or a JSON object with a
/// `mode` field; anything else is handset. The match is exhaustive, so a
/// mode added on one side and not the other does not build.
pub fn parse_mode_file(text: &str) -> Mode {
    match hypr_ipc::mode::parse(text.as_bytes()) {
        hypr_ipc::mode::Mode::Handset => Mode::Handset,
        hypr_ipc::mode::Mode::Keyboard => Mode::Keyboard,
        hypr_ipc::mode::Mode::Desk => Mode::Desk,
    }
}

pub fn journal_json(j: &Journal) -> String {
    json!({
        "instance": j.instance,
        "mode": j.mode.as_str(),
        "from": j.from.map(|m| m.as_str()),
        "done": j.done,
    })
    .to_string()
}

/// Reads a journal. Anything unreadable is `None`, which means "apply in
/// full".
pub fn parse_journal(text: &str) -> Option<Journal> {
    let v: Value = serde_json::from_str(text).ok()?;
    Some(Journal {
        instance: v.get("instance")?.as_str()?.to_owned(),
        mode: Mode::parse(v.get("mode")?.as_str()?)?,
        from: v.get("from").and_then(Value::as_str).and_then(Mode::parse),
        done: v.get("done")?.as_bool()?,
    })
}

/// [`Files`] on the real file system.
pub struct RealFiles {
    /// `$XDG_CONFIG_HOME/hypr/xx/active`.
    pub link: PathBuf,
    /// `$XDG_RUNTIME_DIR/xx-dock`.
    pub state_dir: PathBuf,
}

impl RealFiles {
    pub fn new(config_home: &Path, runtime: &Path) -> Self {
        Self {
            link: config_home.join("hypr/xx/active"),
            state_dir: runtime.join("xx-dock"),
        }
    }

    pub fn mode_path(&self) -> PathBuf {
        self.state_dir.join("mode")
    }

    pub fn status_path(&self) -> PathBuf {
        self.state_dir.join("state.json")
    }

    pub fn journal_path(&self) -> PathBuf {
        self.state_dir.join("applied")
    }

    pub fn control_path(&self) -> PathBuf {
        self.state_dir.join("control")
    }

    fn write_state(&self, name: &str, text: &str) -> Result<(), Error> {
        ensure_dir(&self.state_dir, true)?;
        write_atomic(&self.state_dir.join(name), text.as_bytes())
    }
}

impl Files for RealFiles {
    fn link(&mut self) -> Result<Link, Error> {
        read_link(&self.link)
    }

    fn set_link(&mut self, target: &Path) -> Result<(), Error> {
        if let Some(dir) = self.link.parent() {
            ensure_dir(dir, false)?;
        }
        point_link(&self.link, target)
    }

    fn profile_exists(&mut self, target: &Path) -> bool {
        target.join("init.lua").is_file()
    }

    fn mode_file(&mut self) -> Result<Option<String>, Error> {
        read_small(&self.mode_path())
    }

    fn set_mode_file(&mut self, mode: Mode) -> Result<(), Error> {
        self.write_state("mode", &mode_text(mode))
    }

    fn journal(&mut self) -> Result<Option<Journal>, Error> {
        Ok(read_small(&self.journal_path())?.and_then(|t| parse_journal(&t)))
    }

    fn set_journal(&mut self, journal: &Journal) -> Result<(), Error> {
        self.write_state("applied", &journal_json(journal))
    }

    fn set_status(&mut self, json: &str) -> Result<(), Error> {
        self.write_state("state.json", json)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tempdir(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("xx-dock-files-{tag}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn links() {
        let d = tempdir("links");
        let link = d.join("xx/active");
        fs::create_dir_all(d.join("xx")).unwrap();
        assert_eq!(read_link(&link).unwrap(), Link::Missing);
        point_link(&link, Path::new("/p/handset")).unwrap();
        assert_eq!(read_link(&link).unwrap(), Link::Points("/p/handset".into()));
        point_link(&link, Path::new("/p/desk")).unwrap();
        assert_eq!(read_link(&link).unwrap(), Link::Points("/p/desk".into()));
        // A leftover temporary link from a crash is replaced.
        std::os::unix::fs::symlink("/junk", temp_name(&link).unwrap()).unwrap();
        point_link(&link, Path::new("/p/handset")).unwrap();
        assert_eq!(read_link(&link).unwrap(), Link::Points("/p/handset".into()));
        let names: Vec<_> = fs::read_dir(d.join("xx"))
            .unwrap()
            .flatten()
            .map(|e| e.file_name())
            .collect();
        assert_eq!(names, ["active"]);
        // A real directory is never replaced.
        let own = d.join("own");
        fs::create_dir_all(&own).unwrap();
        assert_eq!(read_link(&own).unwrap(), Link::NotALink);
        assert!(point_link(&own, Path::new("/p/desk")).is_err());
        assert!(own.is_dir());
        fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn atomic_writes() {
        let d = tempdir("write");
        let p = d.join("mode");
        write_atomic(&p, b"desk\n").unwrap();
        write_atomic(&p, b"handset\n").unwrap();
        assert_eq!(fs::read_to_string(&p).unwrap(), "handset\n");
        assert_eq!(fs::read_dir(&d).unwrap().count(), 1);
        fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn real_files() {
        let d = tempdir("real");
        let mut f = RealFiles::new(&d.join("config"), &d.join("run"));
        assert_eq!(f.mode_file().unwrap(), None);
        assert_eq!(f.journal().unwrap(), None);
        f.set_mode_file(Mode::Keyboard).unwrap();
        assert_eq!(f.mode_file().unwrap().as_deref(), Some("keyboard\n"));
        let j = Journal {
            instance: "a_1_2".into(),
            mode: Mode::Desk,
            from: Some(Mode::Handset),
            done: false,
        };
        f.set_journal(&j).unwrap();
        assert_eq!(f.journal().unwrap(), Some(j));
        f.set_link(Path::new("/x/desk")).unwrap();
        assert_eq!(f.link().unwrap(), Link::Points("/x/desk".into()));
        use std::os::unix::fs::PermissionsExt;
        let mode = fs::metadata(d.join("run/xx-dock"))
            .unwrap()
            .permissions()
            .mode();
        assert_eq!(mode & 0o777, 0o700);
        fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn mode_file_reading_matches_the_profile() {
        assert_eq!(parse_mode_file("desk\n"), Mode::Desk);
        assert_eq!(parse_mode_file("  keyboard  "), Mode::Keyboard);
        assert_eq!(parse_mode_file("{\"mode\": \"desk\"}"), Mode::Desk);
        assert_eq!(parse_mode_file("desk keyboard"), Mode::Handset);
        assert_eq!(parse_mode_file(""), Mode::Handset);
        assert_eq!(parse_mode_file("{\"mode\": 3}"), Mode::Handset);
        for m in Mode::ALL {
            assert_eq!(parse_mode_file(&mode_text(m)), m);
        }
    }

    #[test]
    fn journals() {
        assert_eq!(parse_journal("garbage"), None);
        assert_eq!(
            parse_journal("{\"instance\":\"x\",\"mode\":\"desk\"}"),
            None
        );
        let j = Journal {
            instance: "x".into(),
            mode: Mode::Handset,
            from: None,
            done: true,
        };
        assert_eq!(parse_journal(&journal_json(&j)), Some(j));
    }
}
