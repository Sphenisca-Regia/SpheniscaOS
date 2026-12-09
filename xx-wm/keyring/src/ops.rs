// SPDX-License-Identifier: MPL-2.0
//! What each command does to the wrap. Nothing here talks to the daemon,
//! so all of it is testable with temp directories.
//!
//! The rules that keep the user from being locked out of their keyring when
//! the PIN changes:
//!
//! 1. Before the PIN changes, `add` wraps the master under the new PIN as
//!    well. The old entry stays, so whichever PIN the phone ends up with
//!    still opens the wrap.
//! 2. If the change took, the next `unlock` with the new PIN prunes every
//!    other entry. If it failed, `remove` drops the new PIN's entry again.
//! 3. A `nopin` entry protects nothing, so a PIN that opens nothing may take
//!    the master from it and re-wrap it under the PIN ("heal"). That covers a
//!    phone that got its first PIN without the shell's hook.

use std::path::PathBuf;

use crate::store::{self, Paths};
use crate::wrap::{self, Entry, KdfParams, Kind, Master, Wrap};

#[derive(Debug)]
pub enum Fail {
    /// The PIN opens no entry (exit 2).
    WrongPin,
    /// There is no wrap, but a login keyring exists that it did not make
    /// (exit 3).
    Foreign(PathBuf),
    /// Reading or writing the wrap failed (exit 5).
    Store(store::Error),
}

impl From<store::Error> for Fail {
    fn from(e: store::Error) -> Fail {
        Fail::Store(e)
    }
}

impl From<wrap::Error> for Fail {
    fn from(e: wrap::Error) -> Fail {
        Fail::Store(store::Error::Wrap(e))
    }
}

pub struct Ctx {
    pub paths: Paths,
    /// Parameters for new entries; existing entries keep their own.
    pub params: KdfParams,
}

impl Ctx {
    fn fresh(&self, pins: &[&[u8]]) -> Result<(Wrap, Master), Fail> {
        if let Some(path) = self.paths.foreign_keyring() {
            return Err(Fail::Foreign(path));
        }
        let master = wrap::new_master()?;
        let mut wrap = Wrap::default();
        for (i, pin) in pins.iter().enumerate() {
            if !pins[..i].contains(pin) {
                wrap.entries.push(Entry::seal(pin, &master, self.params)?);
            }
        }
        Ok((wrap, master))
    }

    /// The master under `pin`, or from a `nopin` entry when `pin` is a PIN
    /// that opens nothing (rule 3). The flag says whether it healed.
    fn open_or_heal(&self, wrap: &Wrap, pin: &[u8]) -> Result<Option<(Master, bool)>, Fail> {
        if let Some((_, master)) = wrap.open(pin)? {
            return Ok(Some((master, false)));
        }
        if Kind::of(pin) == Kind::Pin && wrap.has_kind(Kind::NoPin) {
            if let Some((_, master)) = wrap.open(b"")? {
                return Ok(Some((master, true)));
            }
        }
        Ok(None)
    }
}

/// The master for `pin`, creating the wrap on first use and pruning every
/// entry but `pin`'s.
pub fn unlock(ctx: &Ctx, pin: &[u8]) -> Result<Master, Fail> {
    let lock = store::lock(&ctx.paths)?;
    let Some(wrap) = store::read(&ctx.paths)? else {
        let (wrap, master) = ctx.fresh(&[pin])?;
        store::write(&ctx.paths, &wrap, &lock)?;
        return Ok(master);
    };
    if let Some((i, master)) = wrap.open(pin)? {
        if wrap.entries.len() > 1 {
            let kept = Wrap {
                entries: vec![wrap.entries[i].clone()],
            };
            store::write(&ctx.paths, &kept, &lock)?;
        }
        return Ok(master);
    }
    match ctx.open_or_heal(&wrap, pin)? {
        Some((master, true)) => {
            let healed = Wrap {
                entries: vec![Entry::seal(pin, &master, ctx.params)?],
            };
            store::write(&ctx.paths, &healed, &lock)?;
            Ok(master)
        }
        _ => Err(Fail::WrongPin),
    }
}

/// The master when the phone has no PIN: the wrap holds exactly one entry
/// and it is `nopin`. Anything else is `None`. Never creates, never
/// rewrites, takes no lock (the daemon's sandbox may not let it write), so
/// it is safe to run every time the daemon starts.
pub fn auto(ctx: &Ctx) -> Result<Option<Master>, Fail> {
    let Some(wrap) = store::read(&ctx.paths)? else {
        return Ok(None);
    };
    if wrap.entries.len() != 1 || wrap.entries[0].kind != Kind::NoPin {
        return Ok(None);
    }
    Ok(wrap.open(b"")?.map(|(_, master)| master))
}

/// Before a PIN change: make `new` open the wrap too, proving `current`
/// first.
pub fn add(ctx: &Ctx, current: &[u8], new: &[u8]) -> Result<(), Fail> {
    let lock = store::lock(&ctx.paths)?;
    let Some(mut wrap) = store::read(&ctx.paths)? else {
        let (wrap, _) = ctx.fresh(&[current, new])?;
        return store::write(&ctx.paths, &wrap, &lock).map_err(Fail::from);
    };
    let Some((master, _)) = ctx.open_or_heal(&wrap, current)? else {
        return Err(Fail::WrongPin);
    };
    if wrap.open(new)?.is_none() {
        wrap.entries.push(Entry::seal(new, &master, ctx.params)?);
        store::write(&ctx.paths, &wrap, &lock)?;
    }
    Ok(())
}

/// After a PIN change failed: forget `new` again. Refuses unless `current`
/// still opens the wrap, so it can never leave the wrap unopenable.
pub fn remove(ctx: &Ctx, current: &[u8], new: &[u8]) -> Result<(), Fail> {
    if current == new {
        return Ok(());
    }
    let lock = store::lock(&ctx.paths)?;
    let Some(wrap) = store::read(&ctx.paths)? else {
        return Ok(());
    };
    let Some((keep, _)) = wrap.open(current)? else {
        return Err(Fail::WrongPin);
    };
    let mut kept = Wrap::default();
    for (i, entry) in wrap.entries.iter().enumerate() {
        if i == keep || entry.open(new)?.is_none() {
            kept.entries.push(entry.clone());
        }
    }
    if kept.entries.len() != wrap.entries.len() {
        store::write(&ctx.paths, &kept, &lock)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::store::temp_paths;
    use crate::wrap::CHEAP;
    use std::fs;

    fn ctx(tag: &str) -> (PathBuf, Ctx) {
        let (root, paths) = temp_paths(tag);
        (
            root,
            Ctx {
                paths,
                params: CHEAP,
            },
        )
    }

    fn kinds(ctx: &Ctx) -> Vec<Kind> {
        store::read(&ctx.paths)
            .unwrap()
            .unwrap()
            .entries
            .iter()
            .map(|e| e.kind)
            .collect()
    }

    fn bytes(ctx: &Ctx) -> Vec<u8> {
        fs::read(ctx.paths.wrap()).unwrap()
    }

    #[test]
    fn first_unlock_creates_and_later_unlocks_agree() {
        let (root, ctx) = ctx("first");
        let m1 = unlock(&ctx, b"1234").unwrap();
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        let before = bytes(&ctx);
        let m2 = unlock(&ctx, b"1234").unwrap();
        assert_eq!(*m1, *m2);
        assert_eq!(bytes(&ctx), before, "a plain unlock must not rewrite");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn wrong_pin_changes_nothing() {
        let (root, ctx) = ctx("wrong");
        unlock(&ctx, b"1234").unwrap();
        let before = bytes(&ctx);
        assert!(matches!(unlock(&ctx, b"9999"), Err(Fail::WrongPin)));
        assert!(matches!(unlock(&ctx, b""), Err(Fail::WrongPin)));
        assert_eq!(bytes(&ctx), before);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn pin_change_keeps_the_master_and_prunes_the_old_pin() {
        let (root, ctx) = ctx("change");
        let master = unlock(&ctx, b"1234").unwrap();
        add(&ctx, b"1234", b"5678").unwrap();
        assert_eq!(kinds(&ctx), [Kind::Pin, Kind::Pin]);
        // Until the next unlock either PIN opens it: a crash between the
        // PIN change and the unlock cannot lock the user out.
        assert_eq!(*unlock(&ctx, b"5678").unwrap(), *master);
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        assert!(matches!(unlock(&ctx, b"1234"), Err(Fail::WrongPin)));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn failed_pin_change_is_rolled_back() {
        let (root, ctx) = ctx("rollback");
        let master = unlock(&ctx, b"1234").unwrap();
        add(&ctx, b"1234", b"5678").unwrap();
        remove(&ctx, b"1234", b"5678").unwrap();
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        assert!(matches!(unlock(&ctx, b"5678"), Err(Fail::WrongPin)));
        assert_eq!(*unlock(&ctx, b"1234").unwrap(), *master);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn add_needs_the_current_pin() {
        let (root, ctx) = ctx("addwrong");
        unlock(&ctx, b"1234").unwrap();
        let before = bytes(&ctx);
        assert!(matches!(add(&ctx, b"0000", b"5678"), Err(Fail::WrongPin)));
        assert_eq!(bytes(&ctx), before);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn remove_never_drops_the_last_way_in() {
        let (root, ctx) = ctx("remove");
        unlock(&ctx, b"1234").unwrap();
        let before = bytes(&ctx);
        assert!(matches!(
            remove(&ctx, b"0000", b"1234"),
            Err(Fail::WrongPin)
        ));
        remove(&ctx, b"1234", b"1234").unwrap();
        assert_eq!(bytes(&ctx), before);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn no_pin_phone_and_auto() {
        let (root, ctx) = ctx("nopin");
        assert!(auto(&ctx).unwrap().is_none(), "auto never creates");
        assert!(!ctx.paths.wrap().exists());
        let master = unlock(&ctx, b"").unwrap();
        assert_eq!(kinds(&ctx), [Kind::NoPin]);
        assert_eq!(*auto(&ctx).unwrap().unwrap(), *master);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn auto_does_nothing_once_there_is_a_pin() {
        let (root, ctx) = ctx("autopin");
        unlock(&ctx, b"").unwrap();
        add(&ctx, b"", b"1234").unwrap();
        assert!(auto(&ctx).unwrap().is_none(), "two entries: not auto");
        unlock(&ctx, b"1234").unwrap();
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        assert!(auto(&ctx).unwrap().is_none());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn removing_the_pin_goes_back_to_nopin() {
        let (root, ctx) = ctx("unpin");
        let master = unlock(&ctx, b"1234").unwrap();
        add(&ctx, b"1234", b"").unwrap();
        assert_eq!(*unlock(&ctx, b"").unwrap(), *master);
        assert_eq!(kinds(&ctx), [Kind::NoPin]);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_pin_heals_a_nopin_wrap() {
        let (root, ctx) = ctx("heal");
        let master = unlock(&ctx, b"").unwrap();
        assert_eq!(*unlock(&ctx, b"2468").unwrap(), *master);
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        assert!(matches!(unlock(&ctx, b""), Err(Fail::WrongPin)));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_foreign_keyring_is_never_overwritten() {
        let (root, ctx) = ctx("foreign");
        let v1 = ctx.paths.data_home.join("keyrings/v1");
        fs::create_dir_all(&v1).unwrap();
        fs::write(v1.join("login.keyring"), b"not ours").unwrap();
        assert!(matches!(unlock(&ctx, b"1234"), Err(Fail::Foreign(_))));
        assert!(matches!(add(&ctx, b"1234", b"5678"), Err(Fail::Foreign(_))));
        assert!(!ctx.paths.wrap().exists());
        assert_eq!(fs::read(v1.join("login.keyring")).unwrap(), b"not ours");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn add_before_any_unlock_creates_both_entries() {
        let (root, ctx) = ctx("addfresh");
        add(&ctx, b"", b"1234").unwrap();
        assert_eq!(kinds(&ctx), [Kind::NoPin, Kind::Pin]);
        let a = unlock(&ctx, b"1234").unwrap();
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        assert_eq!(*unlock(&ctx, b"1234").unwrap(), *a);
        fs::remove_dir_all(root).unwrap();
    }
}
