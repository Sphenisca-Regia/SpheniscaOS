// SPDX-License-Identifier: MPL-2.0
//! What each command does to the wrap. Nothing here talks to the daemon;
//! the root helper is reached through a [`KeySource`], so all of it is
//! testable with temp directories and a fake helper.
//!
//! The helper only releases a key for a PIN it accepts (and counts every
//! PIN it does not), so the wrap is sealed under keys, never under the PIN.
//! The rules that keep the user from being locked out of their keyring when
//! the PIN changes:
//!
//! 1. Before the PIN changes, `add` asks the helper for the current PIN's
//!    key and the new PIN's key in one call (`KeyringKeyPair`), and wraps
//!    the master under the new key as well. The old entry stays, so
//!    whichever PIN the helper ends up with still opens the wrap.
//! 2. If the change took, the next `unlock` with the new PIN prunes every
//!    other entry. If it failed, `remove` drops the new PIN's entry again.
//! 3. A `nopin` entry protects nothing, so a PIN the helper accepts may take
//!    the master from it and re-wrap it under the PIN's key ("heal"). That
//!    covers a phone that got its first PIN, which needs no `add`.
//! 4. Every change is one atomic write, so a crash leaves the old wrap or
//!    the new one; the steps above never remove an entry before the entry
//!    that replaces it is on disk.
//! 5. A version 1 wrap (sealed under the raw PIN) still opens once; the
//!    first successful unlock replaces it with a version 2 wrap in the same
//!    atomic write, which is what removes the version 1 entry.
//! 6. A wrap sealed under another pepper is never replaced silently: it is
//!    `Reset` until the user asks for a fresh keyring with `reset`.

use std::path::PathBuf;

use crate::helper::{KeySource, Keys, Refusal};
use crate::store::{self, Paths};
use crate::wrap::{self, KdfParams, Kind, Master, Wrap};

#[derive(Debug)]
pub enum Fail {
    /// The helper did not accept the PIN; the miss was counted.
    WrongPin,
    /// The helper is refusing every PIN for this many more seconds.
    LockedOut(u32),
    /// The helper could not be asked (the reason never holds a secret).
    Unavailable(String),
    /// The helper accepted the PIN but its key opens no entry: the PIN
    /// changed without the shell's `add` (recover with `add`, see README).
    Stale,
    /// There is no wrap, but a login keyring exists that it did not make.
    Foreign(PathBuf),
    /// The wrap was sealed under a pepper the helper no longer has. Saved
    /// passwords from before the reset cannot be opened.
    Reset,
    /// The wrap file cannot be read as a wrap.
    Damaged,
    /// `reset` was asked for, but the wrap still opens (or there is none).
    NotReset,
    /// Reading or writing the wrap failed.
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

impl From<Refusal> for Fail {
    fn from(r: Refusal) -> Fail {
        match r {
            Refusal::WrongPin => Fail::WrongPin,
            Refusal::LockedOut(s) => Fail::LockedOut(s),
            Refusal::Unavailable(why) => Fail::Unavailable(why),
        }
    }
}

pub struct Ctx {
    pub paths: Paths,
    /// Parameters for new entries; existing entries keep their own.
    pub params: KdfParams,
}

/// The wrap, with a file that does not parse as `Damaged`.
fn read_wrap(paths: &Paths) -> Result<Option<Wrap>, Fail> {
    match store::read(paths) {
        Err(store::Error::Wrap(wrap::Error::Format(_))) => Err(Fail::Damaged),
        other => other.map_err(Fail::from),
    }
}

/// A version 2 wrap must name the pepper the helper has now.
fn check_pepper(wrap: &Wrap, keys: &Keys) -> Result<(), Fail> {
    match wrap.pepper_id() {
        Some(id) if id != keys.pepper_id => Err(Fail::Reset),
        _ => Ok(()),
    }
}

/// A version 1 wrap: the master under the raw `pin`, or (for a PIN) from
/// its `nopin` entry.
fn open_v1(wrap: &Wrap, pin: &[u8]) -> Result<Option<Master>, Fail> {
    if let Some((_, master)) = wrap.open(Kind::of(pin), pin)? {
        return Ok(Some(master));
    }
    if !pin.is_empty() {
        if let Some((_, master)) = wrap.open(Kind::NoPin, b"")? {
            return Ok(Some(master));
        }
    }
    Ok(None)
}

impl Ctx {
    /// A new master and a wrap for it under `keys` (and the new key).
    fn fresh(&self, keys: &Keys, new: &[u8]) -> Result<(Wrap, Master), Fail> {
        if let Some(path) = self.paths.foreign_keyring() {
            return Err(Fail::Foreign(path));
        }
        let master = wrap::new_master()?;
        let mut wrap = Wrap::new(&keys.pepper_id);
        wrap.add(keys.kind(), &keys.key[..], &master, self.params)?;
        if let Some(nk) = &keys.new_key {
            if nk[..] != keys.key[..] {
                wrap.add(Kind::of(new), &nk[..], &master, self.params)?;
            }
        }
        Ok((wrap, master))
    }

    /// A version 2 wrap with one entry: `master` under `keys.key`.
    fn single(&self, keys: &Keys, master: &Master) -> Result<Wrap, Fail> {
        let mut wrap = Wrap::new(&keys.pepper_id);
        wrap.add(keys.kind(), &keys.key[..], master, self.params)?;
        Ok(wrap)
    }
}

/// The master for `pin`, creating the wrap on first use, pruning every
/// entry but the one the PIN opens, healing a `nopin` wrap (rule 3) and
/// migrating a version 1 wrap (rule 5).
pub fn unlock(ctx: &Ctx, src: &mut dyn KeySource, pin: &[u8]) -> Result<Master, Fail> {
    let lock = store::lock(&ctx.paths)?;
    let Some(wrap) = read_wrap(&ctx.paths)? else {
        let keys = src.keys(pin, None)?;
        let (wrap, master) = ctx.fresh(&keys, b"")?;
        store::write(&ctx.paths, &wrap, &lock)?;
        return Ok(master);
    };
    if wrap.is_v1() {
        let keys = src.keys(pin, None)?;
        let master = open_v1(&wrap, pin)?.ok_or(Fail::Stale)?;
        if !pin.is_empty() && !keys.has_pin {
            // The helper holds no PIN, yet a PIN opened the old wrap:
            // leave it for an unlock the helper agrees with.
            return Ok(master);
        }
        store::write(&ctx.paths, &ctx.single(&keys, &master)?, &lock)?;
        return Ok(master);
    }
    // Asking for the no-PIN key as well costs nothing when there is no
    // `nopin` entry to heal from, so only ask when there is one.
    let heal = !pin.is_empty() && wrap.has_kind(Kind::NoPin);
    let keys = src.keys(pin, heal.then_some(&b""[..]))?;
    check_pepper(&wrap, &keys)?;
    if let Some((i, master)) = wrap.open(keys.kind(), &keys.key[..])? {
        if wrap.entries.len() > 1 {
            store::write(&ctx.paths, &wrap.keep_only(i), &lock)?;
        }
        return Ok(master);
    }
    if let (Kind::Pin, Some(nopin)) = (keys.kind(), &keys.new_key) {
        if let Some((_, master)) = wrap.open(Kind::NoPin, &nopin[..])? {
            store::write(&ctx.paths, &ctx.single(&keys, &master)?, &lock)?;
            return Ok(master);
        }
    }
    Err(Fail::Stale)
}

/// The master when the phone has no PIN: the wrap holds exactly one entry
/// and it is `nopin`. Anything else is `None`. Never creates, never
/// rewrites, takes no lock (the daemon's sandbox may not let it write), so
/// it is safe to run every time the daemon starts. The helper is only
/// asked when the wrap could open without a PIN, and asking with no PIN is
/// never counted as a miss.
pub fn auto(ctx: &Ctx, src: &mut dyn KeySource) -> Result<Option<Master>, Fail> {
    let Some(wrap) = read_wrap(&ctx.paths)? else {
        return Ok(None);
    };
    if wrap.entries.len() != 1 || wrap.entries[0].kind != Kind::NoPin {
        return Ok(None);
    }
    if wrap.is_v1() {
        return Ok(wrap.open(Kind::NoPin, b"")?.map(|(_, master)| master));
    }
    let keys = match src.keys(b"", None) {
        Ok(keys) => keys,
        Err(Refusal::WrongPin | Refusal::LockedOut(_)) => return Ok(None),
        Err(e) => return Err(e.into()),
    };
    if keys.has_pin {
        return Ok(None);
    }
    check_pepper(&wrap, &keys)?;
    Ok(wrap
        .open(Kind::NoPin, &keys.key[..])?
        .map(|(_, master)| master))
}

/// Before a PIN change: make `new` open the wrap too, proving `current` to
/// the helper first (a wrong `current` counts as a miss).
///
/// With no PIN on record the helper releases no key for `new` (the first
/// PIN needs no `add`: rule 3 heals the `nopin` entry). When `current`'s key
/// opens nothing but `new`'s does, the master comes from `new`'s entry and
/// `current` is added: that is the way back from `Stale`.
pub fn add(ctx: &Ctx, src: &mut dyn KeySource, current: &[u8], new: &[u8]) -> Result<(), Fail> {
    let lock = store::lock(&ctx.paths)?;
    let Some(wrap) = read_wrap(&ctx.paths)? else {
        let keys = src.keys(current, Some(new))?;
        let (wrap, _) = ctx.fresh(&keys, new)?;
        return store::write(&ctx.paths, &wrap, &lock).map_err(Fail::from);
    };
    let keys = src.keys(current, Some(new))?;
    check_pepper(&wrap, &keys)?;
    let kind = keys.kind();
    let Some(nk) = &keys.new_key else {
        return Ok(());
    };
    let new_kind = Kind::of(new);
    let master = if wrap.is_v1() {
        match open_v1(&wrap, current)? {
            Some(master) => Some(master),
            None => wrap.open(Kind::of(new), new)?.map(|(_, m)| m),
        }
    } else {
        match wrap.open(kind, &keys.key[..])? {
            Some((_, master)) => Some(master),
            None => wrap.open(new_kind, &nk[..])?.map(|(_, m)| m),
        }
    };
    let master = master.ok_or(Fail::Stale)?;
    let mut out = if wrap.is_v1() {
        Wrap::new(&keys.pepper_id)
    } else {
        wrap.clone()
    };
    if out.open(kind, &keys.key[..])?.is_none() {
        out.add(kind, &keys.key[..], &master, ctx.params)?;
    }
    if nk[..] != keys.key[..] && out.open(new_kind, &nk[..])?.is_none() {
        out.add(new_kind, &nk[..], &master, ctx.params)?;
    }
    if out != wrap {
        store::write(&ctx.paths, &out, &lock)?;
    }
    Ok(())
}

/// After a PIN change failed: forget `new` again. Refuses unless `current`
/// still opens the wrap, so it can never leave the wrap unopenable.
pub fn remove(ctx: &Ctx, src: &mut dyn KeySource, current: &[u8], new: &[u8]) -> Result<(), Fail> {
    if current == new {
        return Ok(());
    }
    let lock = store::lock(&ctx.paths)?;
    let Some(wrap) = read_wrap(&ctx.paths)? else {
        return Ok(());
    };
    if wrap.is_v1() {
        // `add` always writes version 2, so a version 1 wrap holds no
        // entry for `new`.
        return Ok(());
    }
    let keys = src.keys(current, Some(new))?;
    check_pepper(&wrap, &keys)?;
    let Some(nk) = &keys.new_key else {
        return Ok(());
    };
    let Some((keep, _)) = wrap.open(keys.kind(), &keys.key[..])? else {
        return Err(Fail::Stale);
    };
    let new_kind = Kind::of(new);
    let mut kept = wrap.clone();
    kept.entries.clear();
    for (i, entry) in wrap.entries.iter().enumerate() {
        if i == keep || !wrap.entry_opens(i, new_kind, &nk[..])? {
            kept.entries.push(entry.clone());
        }
    }
    if kept.entries.len() != wrap.entries.len() {
        store::write(&ctx.paths, &kept, &lock)?;
    }
    Ok(())
}

/// Start a fresh keyring after the pepper was lost (or the wrap was
/// damaged): prove the PIN to the helper, then move the old login keyring
/// and the wrap aside as `<name>.reset-<stamp>`. Nothing is deleted. The
/// next unlock after a restart makes a new master; oo7 keeps the old
/// keyring open until then, so nothing new is handed to it here.
///
/// Refused (`NotReset`) while the wrap still matches the helper's pepper:
/// a fresh keyring is never made over one that still opens.
pub fn reset(ctx: &Ctx, src: &mut dyn KeySource, pin: &[u8], stamp: u64) -> Result<(), Fail> {
    let _lock = store::lock(&ctx.paths)?;
    let keys = src.keys(pin, None)?;
    match read_wrap(&ctx.paths) {
        Err(Fail::Damaged) => {}
        Err(e) => return Err(e),
        Ok(None) => return Err(Fail::NotReset),
        Ok(Some(wrap)) => match wrap.pepper_id() {
            Some(id) if id != keys.pepper_id => {}
            _ => return Err(Fail::NotReset),
        },
    }
    let data = &ctx.paths.data_home;
    let io = |e| Fail::Store(store::Error::Io(e));
    for keyring in ["keyrings/v1/login.keyring", "keyrings/login.keyring"] {
        store::move_aside(&data.join(keyring), stamp).map_err(io)?;
    }
    // The wrap goes last: until it is gone, a crash here still reads as
    // `Reset` and the reset can be run again.
    store::move_aside(&ctx.paths.wrap(), stamp).map_err(io)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::helper::fake::FakeHelper;
    use crate::store::{crash, temp_paths};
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

    fn read(ctx: &Ctx) -> Wrap {
        store::read(&ctx.paths).unwrap().unwrap()
    }

    fn kinds(ctx: &Ctx) -> Vec<Kind> {
        read(ctx).entries.iter().map(|e| e.kind).collect()
    }

    fn bytes(ctx: &Ctx) -> Vec<u8> {
        fs::read(ctx.paths.wrap()).unwrap()
    }

    fn write(ctx: &Ctx, wrap: &Wrap) {
        let lock = store::lock(&ctx.paths).unwrap();
        // Version 1 files are written by hand, as the old release did.
        if wrap.is_v1() {
            fs::create_dir_all(ctx.paths.dir()).unwrap();
            fs::write(ctx.paths.wrap(), wrap.serialize()).unwrap();
        } else {
            store::write(&ctx.paths, wrap, &lock).unwrap();
        }
    }

    /// The wrap on disk opens with the key the helper releases now.
    fn opens_with_current(ctx: &Ctx, fake: &FakeHelper) -> Master {
        let wrap = read(ctx);
        let kind = if fake.pin.is_some() {
            Kind::Pin
        } else {
            Kind::NoPin
        };
        if wrap.is_v1() {
            let pin = fake.pin.clone().unwrap_or_default();
            return open_v1(&wrap, &pin).unwrap().expect("v1 opens");
        }
        assert_eq!(wrap.pepper_id(), Some(fake.pepper_id().as_str()));
        if let Some((_, master)) = wrap.open(kind, &fake.current_key()[..]).unwrap() {
            return master;
        }
        // A PIN may also take the master from a `nopin` entry (rule 3).
        assert_eq!(kind, Kind::Pin, "no entry opens with the no-PIN key");
        wrap.open(Kind::NoPin, &fake.derive(b"")[..])
            .unwrap()
            .expect("an entry opens with the helper's current PIN")
            .1
    }

    #[test]
    fn first_unlock_creates_and_later_unlocks_agree() {
        let (root, ctx) = ctx("first");
        let mut fake = FakeHelper::new(b"1234");
        let m1 = unlock(&ctx, &mut fake, b"1234").unwrap();
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        assert!(bytes(&ctx).starts_with(b"xx-keyring-wrap 2 "));
        let before = bytes(&ctx);
        let m2 = unlock(&ctx, &mut fake, b"1234").unwrap();
        assert_eq!(*m1, *m2);
        assert_eq!(bytes(&ctx), before, "a plain unlock must not rewrite");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_copy_without_the_pepper_cannot_open() {
        let (root, ctx) = ctx("copy");
        let mut fake = FakeHelper::new(b"1234");
        unlock(&ctx, &mut fake, b"1234").unwrap();
        let copy = read(&ctx);
        // Someone with the file and the PIN, but not the pepper: neither the
        // PIN itself nor a key under any other pepper opens an entry.
        assert!(copy.open(Kind::Pin, b"1234").unwrap().is_none());
        for guess in [0u8, 1, 6, 8, 0xff] {
            let other = FakeHelper {
                pepper: [guess; 32],
                ..FakeHelper::new(b"1234")
            };
            assert!(copy
                .open(Kind::Pin, &other.derive(b"1234")[..])
                .unwrap()
                .is_none());
        }
        // The pepper id says which pepper it needs, without giving it away.
        assert_eq!(copy.pepper_id(), Some(fake.pepper_id().as_str()));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn wrong_pins_count_and_lock_out_without_writing() {
        let (root, ctx) = ctx("wrong");
        let mut fake = FakeHelper::new(b"1234");
        unlock(&ctx, &mut fake, b"1234").unwrap();
        let before = bytes(&ctx);
        for _ in 0..4 {
            assert!(matches!(
                unlock(&ctx, &mut fake, b"9999"),
                Err(Fail::WrongPin)
            ));
        }
        assert!(matches!(
            unlock(&ctx, &mut fake, b"9999"),
            Err(Fail::LockedOut(30))
        ));
        // Locked out means locked out, the right PIN included, and a PIN
        // change cannot be used to get around it.
        assert!(matches!(
            unlock(&ctx, &mut fake, b"1234"),
            Err(Fail::LockedOut(_))
        ));
        assert!(matches!(
            add(&ctx, &mut fake, b"1234", b"5678"),
            Err(Fail::LockedOut(_))
        ));
        assert_eq!(fake.fails, 5);
        assert_eq!(bytes(&ctx), before);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_wrong_current_pin_on_add_counts() {
        let (root, ctx) = ctx("addwrong");
        let mut fake = FakeHelper::new(b"1234");
        unlock(&ctx, &mut fake, b"1234").unwrap();
        let before = bytes(&ctx);
        assert!(matches!(
            add(&ctx, &mut fake, b"0000", b"5678"),
            Err(Fail::WrongPin)
        ));
        assert_eq!(fake.fails, 1);
        assert_eq!(bytes(&ctx), before);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn an_empty_pin_is_refused_uncounted_when_there_is_one() {
        let (root, ctx) = ctx("emptypin");
        let mut fake = FakeHelper::new(b"1234");
        unlock(&ctx, &mut fake, b"1234").unwrap();
        assert!(matches!(unlock(&ctx, &mut fake, b""), Err(Fail::WrongPin)));
        assert!(auto(&ctx, &mut fake).unwrap().is_none());
        assert_eq!(fake.fails, 0);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn pin_change_keeps_the_master_and_prunes_the_old_pin() {
        let (root, ctx) = ctx("change");
        let mut fake = FakeHelper::new(b"1234");
        let master = unlock(&ctx, &mut fake, b"1234").unwrap();
        add(&ctx, &mut fake, b"1234", b"5678").unwrap();
        assert_eq!(kinds(&ctx), [Kind::Pin, Kind::Pin]);
        fake.pin = Some(b"5678".to_vec());
        assert_eq!(*unlock(&ctx, &mut fake, b"5678").unwrap(), *master);
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        let old = fake.derive(b"1234");
        assert!(read(&ctx).open(Kind::Pin, &old[..]).unwrap().is_none());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn failed_pin_change_is_rolled_back() {
        let (root, ctx) = ctx("rollback");
        let mut fake = FakeHelper::new(b"1234");
        let master = unlock(&ctx, &mut fake, b"1234").unwrap();
        add(&ctx, &mut fake, b"1234", b"5678").unwrap();
        remove(&ctx, &mut fake, b"1234", b"5678").unwrap();
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        let new = fake.derive(b"5678");
        assert!(read(&ctx).open(Kind::Pin, &new[..]).unwrap().is_none());
        assert_eq!(*unlock(&ctx, &mut fake, b"1234").unwrap(), *master);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn remove_never_drops_the_last_way_in() {
        let (root, ctx) = ctx("remove");
        let mut fake = FakeHelper::new(b"1234");
        unlock(&ctx, &mut fake, b"1234").unwrap();
        let before = bytes(&ctx);
        assert!(matches!(
            remove(&ctx, &mut fake, b"0000", b"1234"),
            Err(Fail::WrongPin)
        ));
        remove(&ctx, &mut fake, b"1234", b"1234").unwrap();
        assert_eq!(bytes(&ctx), before);
        fs::remove_dir_all(root).unwrap();
    }

    /// One step of a PIN change; `Err` stops the run as a crash would.
    type Step = fn(&Ctx, &mut FakeHelper) -> Result<(), Fail>;

    /// Run `steps` with a crash injected at every write and point, and
    /// after each crash check that the wrap opens with the key the helper
    /// releases for the PIN it accepts at that moment, and that unlocking
    /// with that PIN gives the original master back.
    fn crash_everywhere(tag: &str, start: &[u8], setup: Step, steps: &[Step]) {
        for nth in 0..3 {
            for at in [crash::Point::BeforeRename, crash::Point::AfterRename] {
                let (root, ctx) = ctx(&format!("{tag}-{nth}-{at:?}"));
                let mut fake = FakeHelper::new(start);
                setup(&ctx, &mut fake).unwrap();
                let master = opens_with_current(&ctx, &fake);
                crash::arm(nth, at);
                for step in steps {
                    if step(&ctx, &mut fake).is_err() {
                        break;
                    }
                }
                crash::disarm();
                assert_eq!(
                    *opens_with_current(&ctx, &fake),
                    *master,
                    "{tag} {nth} {at:?}"
                );
                let pin = fake.pin.clone().unwrap_or_default();
                assert_eq!(*unlock(&ctx, &mut fake, &pin).unwrap(), *master);
                assert_eq!(*opens_with_current(&ctx, &fake), *master);
                assert_eq!(read(&ctx).entries.len(), 1, "{tag} {nth} {at:?}");
                fs::remove_dir_all(root).unwrap();
            }
        }
    }

    #[test]
    fn crash_anywhere_in_a_pin_change() {
        crash_everywhere(
            "c-change",
            b"1234",
            |c, f| unlock(c, f, b"1234").map(drop),
            &[
                |c, f| add(c, f, b"1234", b"5678"),
                |_, f| {
                    f.pin = Some(b"5678".to_vec());
                    Ok(())
                },
                |c, f| unlock(c, f, b"5678").map(drop),
            ],
        );
    }

    #[test]
    fn crash_anywhere_in_a_failed_pin_change() {
        crash_everywhere(
            "c-fail",
            b"1234",
            |c, f| unlock(c, f, b"1234").map(drop),
            &[
                |c, f| add(c, f, b"1234", b"5678"),
                // SetPin failed: the helper keeps 1234.
                |c, f| remove(c, f, b"1234", b"5678"),
            ],
        );
    }

    #[test]
    fn crash_anywhere_setting_the_first_pin() {
        crash_everywhere(
            "c-first",
            b"",
            |c, f| unlock(c, f, b"").map(drop),
            &[
                |c, f| add(c, f, b"", b"1234"),
                |_, f| {
                    f.pin = Some(b"1234".to_vec());
                    Ok(())
                },
                |c, f| unlock(c, f, b"1234").map(drop),
            ],
        );
    }

    #[test]
    fn crash_anywhere_removing_the_pin() {
        crash_everywhere(
            "c-unpin",
            b"1234",
            |c, f| unlock(c, f, b"1234").map(drop),
            &[
                |c, f| add(c, f, b"1234", b""),
                |_, f| {
                    f.pin = None;
                    Ok(())
                },
                |c, f| unlock(c, f, b"").map(drop),
            ],
        );
    }

    #[test]
    fn crash_anywhere_in_the_v1_migration() {
        crash_everywhere(
            "c-v1",
            b"1234",
            |c, _| {
                write(c, &wrap::v1(&[b"1234"], &wrap::new_master().unwrap()));
                Ok(())
            },
            &[|c, f| unlock(c, f, b"1234").map(drop)],
        );
    }

    #[test]
    fn version_1_migrates_on_the_first_unlock() {
        let (root, ctx) = ctx("v1");
        let master = wrap::new_master().unwrap();
        write(&ctx, &wrap::v1(&[b"1234"], &master));
        let mut fake = FakeHelper::new(b"1234");
        assert_eq!(*unlock(&ctx, &mut fake, b"1234").unwrap(), *master);
        let wrap = read(&ctx);
        assert!(!wrap.is_v1());
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        // The raw-PIN entry is gone: the file alone no longer opens.
        assert!(wrap.open(Kind::Pin, b"1234").unwrap().is_none());
        assert_eq!(*unlock(&ctx, &mut fake, b"1234").unwrap(), *master);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn version_1_with_a_wrong_pin_stays() {
        let (root, ctx) = ctx("v1wrong");
        let master = wrap::new_master().unwrap();
        write(&ctx, &wrap::v1(&[b"1234"], &master));
        let before = bytes(&ctx);
        let mut fake = FakeHelper::new(b"1234");
        assert!(matches!(
            unlock(&ctx, &mut fake, b"9999"),
            Err(Fail::WrongPin)
        ));
        // A PIN the helper accepts that does not open the old wrap.
        fake.pin = Some(b"5678".to_vec());
        assert!(matches!(unlock(&ctx, &mut fake, b"5678"), Err(Fail::Stale)));
        assert_eq!(bytes(&ctx), before);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn version_1_add_migrates_too() {
        let (root, ctx) = ctx("v1add");
        let master = wrap::new_master().unwrap();
        write(&ctx, &wrap::v1(&[b"1234"], &master));
        let mut fake = FakeHelper::new(b"1234");
        add(&ctx, &mut fake, b"1234", b"5678").unwrap();
        assert!(!read(&ctx).is_v1());
        assert_eq!(kinds(&ctx), [Kind::Pin, Kind::Pin]);
        fake.pin = Some(b"5678".to_vec());
        assert_eq!(*unlock(&ctx, &mut fake, b"5678").unwrap(), *master);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn version_1_nopin_and_auto() {
        let (root, ctx) = ctx("v1nopin");
        let master = wrap::new_master().unwrap();
        write(&ctx, &wrap::v1(&[b""], &master));
        let mut fake = FakeHelper::new(b"");
        assert_eq!(*auto(&ctx, &mut fake).unwrap().unwrap(), *master);
        assert!(read(&ctx).is_v1(), "auto never writes");
        assert_eq!(fake.calls, 0);
        assert_eq!(*unlock(&ctx, &mut fake, b"").unwrap(), *master);
        assert!(!read(&ctx).is_v1());
        assert_eq!(*auto(&ctx, &mut fake).unwrap().unwrap(), *master);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn no_pin_phone_and_auto() {
        let (root, ctx) = ctx("nopin");
        let mut fake = FakeHelper::new(b"");
        assert!(
            auto(&ctx, &mut fake).unwrap().is_none(),
            "auto never creates"
        );
        assert!(!ctx.paths.wrap().exists());
        let master = unlock(&ctx, &mut fake, b"").unwrap();
        assert_eq!(kinds(&ctx), [Kind::NoPin]);
        assert_eq!(*auto(&ctx, &mut fake).unwrap().unwrap(), *master);
        // Whatever is typed, with no PIN on record the no-PIN key is used.
        assert_eq!(*unlock(&ctx, &mut fake, b"1111").unwrap(), *master);
        assert_eq!(kinds(&ctx), [Kind::NoPin]);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn auto_does_nothing_once_there_is_a_pin() {
        let (root, ctx) = ctx("autopin");
        let mut fake = FakeHelper::new(b"");
        unlock(&ctx, &mut fake, b"").unwrap();
        // The first PIN needs no add: the helper has no PIN to prove.
        add(&ctx, &mut fake, b"", b"1234").unwrap();
        assert_eq!(kinds(&ctx), [Kind::NoPin]);
        fake.pin = Some(b"1234".to_vec());
        assert!(auto(&ctx, &mut fake).unwrap().is_none());
        unlock(&ctx, &mut fake, b"1234").unwrap();
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        let calls = fake.calls;
        assert!(auto(&ctx, &mut fake).unwrap().is_none());
        assert_eq!(fake.calls, calls, "a PIN wrap never asks the helper");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn removing_the_pin_goes_back_to_nopin() {
        let (root, ctx) = ctx("unpin");
        let mut fake = FakeHelper::new(b"1234");
        let master = unlock(&ctx, &mut fake, b"1234").unwrap();
        add(&ctx, &mut fake, b"1234", b"").unwrap();
        fake.pin = None;
        assert_eq!(*unlock(&ctx, &mut fake, b"").unwrap(), *master);
        assert_eq!(kinds(&ctx), [Kind::NoPin]);
        assert_eq!(*auto(&ctx, &mut fake).unwrap().unwrap(), *master);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_pin_heals_a_nopin_wrap() {
        let (root, ctx) = ctx("heal");
        let mut fake = FakeHelper::new(b"");
        let master = unlock(&ctx, &mut fake, b"").unwrap();
        fake.pin = Some(b"2468".to_vec());
        assert_eq!(*unlock(&ctx, &mut fake, b"2468").unwrap(), *master);
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        assert!(matches!(unlock(&ctx, &mut fake, b""), Err(Fail::WrongPin)));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_stale_wrap_is_recovered_with_add() {
        let (root, ctx) = ctx("stale");
        let mut fake = FakeHelper::new(b"1234");
        let master = unlock(&ctx, &mut fake, b"1234").unwrap();
        // The PIN changed without the shell's add.
        fake.pin = Some(b"5678".to_vec());
        let before = bytes(&ctx);
        assert!(matches!(unlock(&ctx, &mut fake, b"5678"), Err(Fail::Stale)));
        assert_eq!(bytes(&ctx), before);
        add(&ctx, &mut fake, b"5678", b"1234").unwrap();
        assert_eq!(*unlock(&ctx, &mut fake, b"5678").unwrap(), *master);
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_lost_pepper_reads_as_reset_and_nothing_is_replaced() {
        let (root, ctx) = ctx("lost");
        let mut fake = FakeHelper::new(b"1234");
        unlock(&ctx, &mut fake, b"1234").unwrap();
        let before = bytes(&ctx);
        fake.lose_pepper();
        assert!(matches!(unlock(&ctx, &mut fake, b"1234"), Err(Fail::Reset)));
        assert!(matches!(
            add(&ctx, &mut fake, b"1234", b"5678"),
            Err(Fail::Reset)
        ));
        assert!(matches!(
            remove(&ctx, &mut fake, b"1234", b"5678"),
            Err(Fail::Reset)
        ));
        assert_eq!(bytes(&ctx), before, "never silently replaced");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_lost_pepper_with_no_pin_reads_as_reset() {
        let (root, ctx) = ctx("lostnopin");
        let mut fake = FakeHelper::new(b"");
        unlock(&ctx, &mut fake, b"").unwrap();
        fake.lose_pepper();
        assert!(matches!(auto(&ctx, &mut fake), Err(Fail::Reset)));
        assert!(matches!(unlock(&ctx, &mut fake, b""), Err(Fail::Reset)));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn reset_moves_everything_aside_and_a_fresh_keyring_follows() {
        let (root, ctx) = ctx("reset");
        let mut fake = FakeHelper::new(b"1234");
        let old = unlock(&ctx, &mut fake, b"1234").unwrap();
        let oo7 = ctx.paths.data_home.join("keyrings/v1");
        fs::create_dir_all(&oo7).unwrap();
        fs::write(oo7.join("login.keyring"), b"old passwords").unwrap();
        let wrap_before = bytes(&ctx);
        fake.lose_pepper();
        assert!(matches!(
            reset(&ctx, &mut fake, b"9999", 7),
            Err(Fail::WrongPin)
        ));
        assert!(ctx.paths.wrap().exists());
        reset(&ctx, &mut fake, b"1234", 7).unwrap();
        assert!(!ctx.paths.wrap().exists());
        assert!(!oo7.join("login.keyring").exists());
        assert_eq!(
            fs::read(oo7.join("login.keyring.reset-7")).unwrap(),
            b"old passwords"
        );
        assert_eq!(
            fs::read(ctx.paths.dir().join("keyring.wrap.reset-7")).unwrap(),
            wrap_before
        );
        let new = unlock(&ctx, &mut fake, b"1234").unwrap();
        assert_ne!(*new, *old);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn reset_is_refused_while_the_wrap_still_opens() {
        let (root, ctx) = ctx("noreset");
        let mut fake = FakeHelper::new(b"1234");
        assert!(matches!(
            reset(&ctx, &mut fake, b"1234", 1),
            Err(Fail::NotReset)
        ));
        unlock(&ctx, &mut fake, b"1234").unwrap();
        assert!(matches!(
            reset(&ctx, &mut fake, b"1234", 1),
            Err(Fail::NotReset)
        ));
        assert!(ctx.paths.wrap().exists());
        // A version 1 wrap still opens with the PIN: not a reset either.
        let master = wrap::new_master().unwrap();
        write(&ctx, &wrap::v1(&[b"1234"], &master));
        assert!(matches!(
            reset(&ctx, &mut fake, b"1234", 1),
            Err(Fail::NotReset)
        ));
        assert!(read(&ctx).is_v1());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_damaged_wrap_is_reported_and_can_be_reset() {
        let (root, ctx) = ctx("damaged");
        let mut fake = FakeHelper::new(b"1234");
        fs::create_dir_all(ctx.paths.dir()).unwrap();
        fs::write(ctx.paths.wrap(), b"xx-keyring-wrap 2 zz\n").unwrap();
        assert!(matches!(
            unlock(&ctx, &mut fake, b"1234"),
            Err(Fail::Damaged)
        ));
        assert!(matches!(auto(&ctx, &mut fake), Err(Fail::Damaged)));
        reset(&ctx, &mut fake, b"1234", 3).unwrap();
        assert!(!ctx.paths.wrap().exists());
        unlock(&ctx, &mut fake, b"1234").unwrap();
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn helper_down_writes_nothing() {
        let (root, ctx) = ctx("down");
        let mut fake = FakeHelper::new(b"1234");
        fake.down = true;
        assert!(matches!(
            unlock(&ctx, &mut fake, b"1234"),
            Err(Fail::Unavailable(_))
        ));
        assert!(!ctx.paths.wrap().exists());
        fake.down = false;
        unlock(&ctx, &mut fake, b"1234").unwrap();
        let before = bytes(&ctx);
        fake.down = true;
        assert!(matches!(
            add(&ctx, &mut fake, b"1234", b"5678"),
            Err(Fail::Unavailable(_))
        ));
        assert_eq!(bytes(&ctx), before);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_foreign_keyring_is_never_overwritten() {
        let (root, ctx) = ctx("foreign");
        let mut fake = FakeHelper::new(b"1234");
        let v1 = ctx.paths.data_home.join("keyrings/v1");
        fs::create_dir_all(&v1).unwrap();
        fs::write(v1.join("login.keyring"), b"not ours").unwrap();
        assert!(matches!(
            unlock(&ctx, &mut fake, b"1234"),
            Err(Fail::Foreign(_))
        ));
        assert!(matches!(
            add(&ctx, &mut fake, b"1234", b"5678"),
            Err(Fail::Foreign(_))
        ));
        assert!(!ctx.paths.wrap().exists());
        assert_eq!(fs::read(v1.join("login.keyring")).unwrap(), b"not ours");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn add_before_any_unlock_creates_both_entries() {
        let (root, ctx) = ctx("addfresh");
        let mut fake = FakeHelper::new(b"1234");
        add(&ctx, &mut fake, b"1234", b"5678").unwrap();
        assert_eq!(kinds(&ctx), [Kind::Pin, Kind::Pin]);
        fake.pin = Some(b"5678".to_vec());
        let a = unlock(&ctx, &mut fake, b"5678").unwrap();
        assert_eq!(kinds(&ctx), [Kind::Pin]);
        assert_eq!(*unlock(&ctx, &mut fake, b"5678").unwrap(), *a);
        fs::remove_dir_all(root).unwrap();
    }
}
