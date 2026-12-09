// SPDX-License-Identifier: MPL-2.0
//! The wrap: the keyring secret (a random 32-byte master), encrypted once
//! per PIN that may open it.
//!
//! Text format, one record per line:
//!
//! ```text
//! xx-keyring-wrap 2 <pepper id>
//! entry <pin|nopin> argon2id <m_kib> <t> <p> <salt hex> <nonce hex> <ciphertext hex>
//! ```
//!
//! Each entry is XChaCha20-Poly1305 over the master, under a key that
//! Argon2id (v0x13, 32-byte output) derives from a secret and a random
//! 16-byte salt. The associated data repeats the header line and the
//! entry's parameters, so neither the pepper id nor a parameter can be
//! edited without breaking the tag.
//!
//! In version 2 the secret is the 32-byte key the root helper releases for
//! a PIN it accepts: HMAC-SHA256 over the PIN under a pepper only root can
//! read (`KeyringKey`, docs/helper.md). A copy of this file without that
//! pepper cannot be opened, however short the PIN. The pepper id in the
//! header names the pepper the entries were sealed under, so a pepper that
//! was lost (a reinstall, a wiped /var/lib) reads as "reset", not as a
//! wrong PIN. A `nopin` entry is sealed under the helper's no-PIN key.
//!
//! Version 1 (`xx-keyring-wrap 1`, no pepper id) used the PIN itself as the
//! secret. It is still read, so an older wrap opens once more, and is
//! re-sealed as version 2 by the next write; nothing writes version 1.

use argon2::{Algorithm, Argon2, Params};
use chacha20poly1305::aead::{Aead, KeyInit, Payload};
use chacha20poly1305::{XChaCha20Poly1305, XNonce};
use zeroize::Zeroizing;

use crate::hex;

/// The version 1 header (read only).
pub const HEADER_V1: &str = "xx-keyring-wrap 1";
const HEADER_V2: &str = "xx-keyring-wrap 2";
pub const MASTER_LEN: usize = 32;
const SALT_LEN: usize = 16;
const NONCE_LEN: usize = 24;
const TAG_LEN: usize = 16;
/// The largest wrap file we read; a handful of entries is ~200 bytes each.
pub const MAX_FILE: usize = 64 * 1024;
const MAX_ENTRIES: usize = 64;

pub type Master = Zeroizing<[u8; MASTER_LEN]>;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct KdfParams {
    pub m_kib: u32,
    pub t: u32,
    pub p: u32,
}

/// 32 MiB, two passes, one lane: under a second on a phone-class core
/// (unverified on the Pixel's Tensor G4: see the P-steps).
pub const DEFAULT_PARAMS: KdfParams = KdfParams {
    m_kib: 32 * 1024,
    t: 2,
    p: 1,
};

/// Cheap parameters so the tests do not spend seconds in Argon2.
#[cfg(test)]
pub const CHEAP: KdfParams = KdfParams {
    m_kib: 64,
    t: 1,
    p: 1,
};

impl KdfParams {
    /// Bounds for parameters read from a file or the environment: enough
    /// to refuse a file that would make every unlock take minutes or GiBs.
    pub fn is_sane(&self) -> bool {
        (1..=16).contains(&self.t)
            && (1..=8).contains(&self.p)
            && self.m_kib >= 8 * self.p
            && self.m_kib <= 1024 * 1024
    }
}

/// Whether an entry is sealed under a PIN's key or the no-PIN key. A key
/// only ever tries entries of its own kind, so the no-PIN key never pays
/// for a PIN entry's Argon2 and a PIN never opens the `nopin` entry.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Pin,
    NoPin,
}

impl Kind {
    /// The kind a raw PIN has in a version 1 wrap ('' = no PIN).
    pub fn of(pin: &[u8]) -> Kind {
        if pin.is_empty() {
            Kind::NoPin
        } else {
            Kind::Pin
        }
    }

    fn name(self) -> &'static str {
        match self {
            Kind::Pin => "pin",
            Kind::NoPin => "nopin",
        }
    }
}

#[derive(Debug)]
pub enum Error {
    /// The file is not a wrap we can read (the reason never holds a secret).
    Format(&'static str),
    /// The random source or a primitive failed.
    Crypto(&'static str),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Format(why) => write!(f, "the wrap file is damaged: {why}"),
            Error::Crypto(why) => write!(f, "crypto failure: {why}"),
        }
    }
}

impl std::error::Error for Error {}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Entry {
    pub kind: Kind,
    pub params: KdfParams,
    salt: [u8; SALT_LEN],
    nonce: [u8; NONCE_LEN],
    ct: Vec<u8>,
}

fn random<const N: usize>() -> Result<[u8; N], Error> {
    let mut out = [0u8; N];
    getrandom::fill(&mut out).map_err(|_| Error::Crypto("no random source"))?;
    Ok(out)
}

/// A fresh random master.
pub fn new_master() -> Result<Master, Error> {
    let mut master = Zeroizing::new([0u8; MASTER_LEN]);
    getrandom::fill(&mut master[..]).map_err(|_| Error::Crypto("no random source"))?;
    Ok(master)
}

fn derive(
    secret: &[u8],
    params: &KdfParams,
    salt: &[u8; SALT_LEN],
) -> Result<Zeroizing<[u8; 32]>, Error> {
    let p = Params::new(params.m_kib, params.t, params.p, Some(32))
        .map_err(|_| Error::Crypto("argon2 parameters"))?;
    let mut key = Zeroizing::new([0u8; 32]);
    Argon2::new(Algorithm::Argon2id, argon2::Version::V0x13, p)
        .hash_password_into(secret, salt, &mut key[..])
        .map_err(|_| Error::Crypto("argon2"))?;
    Ok(key)
}

fn cipher(key: &[u8; 32]) -> Result<XChaCha20Poly1305, Error> {
    XChaCha20Poly1305::new_from_slice(key).map_err(|_| Error::Crypto("key length"))
}

impl Entry {
    fn aad(&self, header: &str) -> String {
        format!(
            "{header} {} argon2id {} {} {} {}",
            self.kind.name(),
            self.params.m_kib,
            self.params.t,
            self.params.p,
            hex::encode_string(&self.salt)
        )
    }

    /// Wrap `master` under `secret` (a helper key in version 2, the PIN in
    /// version 1). `header` is the wrap's header line, bound into the tag.
    fn seal(
        kind: Kind,
        secret: &[u8],
        master: &Master,
        params: KdfParams,
        header: &str,
    ) -> Result<Entry, Error> {
        let mut entry = Entry {
            kind,
            params,
            salt: random()?,
            nonce: random()?,
            ct: Vec::new(),
        };
        let key = derive(secret, &entry.params, &entry.salt)?;
        let aad = entry.aad(header);
        entry.ct = cipher(&key)?
            .encrypt(
                XNonce::from_slice(&entry.nonce),
                Payload {
                    msg: &master[..],
                    aad: aad.as_bytes(),
                },
            )
            .map_err(|_| Error::Crypto("seal"))?;
        Ok(entry)
    }

    /// The master, if `secret` of kind `kind` opens this entry.
    fn open(&self, kind: Kind, secret: &[u8], header: &str) -> Result<Option<Master>, Error> {
        if kind != self.kind {
            return Ok(None);
        }
        let key = derive(secret, &self.params, &self.salt)?;
        let aad = self.aad(header);
        let plain = match cipher(&key)?.decrypt(
            XNonce::from_slice(&self.nonce),
            Payload {
                msg: &self.ct,
                aad: aad.as_bytes(),
            },
        ) {
            Ok(plain) => Zeroizing::new(plain),
            Err(_) => return Ok(None),
        };
        if plain.len() != MASTER_LEN {
            return Err(Error::Format("wrapped secret has the wrong length"));
        }
        let mut master = Zeroizing::new([0u8; MASTER_LEN]);
        master.copy_from_slice(&plain);
        Ok(Some(master))
    }

    fn to_line(&self) -> String {
        format!(
            "entry {} argon2id {} {} {} {} {} {}",
            self.kind.name(),
            self.params.m_kib,
            self.params.t,
            self.params.p,
            hex::encode_string(&self.salt),
            hex::encode_string(&self.nonce),
            hex::encode_string(&self.ct)
        )
    }

    fn from_line(line: &str) -> Result<Entry, Error> {
        let f: Vec<&str> = line.split(' ').collect();
        if f.len() != 9 || f[0] != "entry" {
            return Err(Error::Format("not an entry line"));
        }
        let kind = match f[1] {
            "pin" => Kind::Pin,
            "nopin" => Kind::NoPin,
            _ => return Err(Error::Format("unknown entry kind")),
        };
        if f[2] != "argon2id" {
            return Err(Error::Format("unknown key derivation"));
        }
        let num = |s: &str| -> Result<u32, Error> {
            if s.is_empty() || s.len() > 9 || !s.bytes().all(|b| b.is_ascii_digit()) {
                return Err(Error::Format("bad number"));
            }
            s.parse().map_err(|_| Error::Format("bad number"))
        };
        let params = KdfParams {
            m_kib: num(f[3])?,
            t: num(f[4])?,
            p: num(f[5])?,
        };
        if !params.is_sane() {
            return Err(Error::Format("key derivation parameters out of bounds"));
        }
        let fixed = |s: &str, len: usize| -> Result<Vec<u8>, Error> {
            match hex::decode(s) {
                Some(v) if v.len() == len => Ok(v),
                _ => Err(Error::Format("bad hex field")),
            }
        };
        let mut salt = [0u8; SALT_LEN];
        salt.copy_from_slice(&fixed(f[6], SALT_LEN)?);
        let mut nonce = [0u8; NONCE_LEN];
        nonce.copy_from_slice(&fixed(f[7], NONCE_LEN)?);
        let ct = fixed(f[8], MASTER_LEN + TAG_LEN)?;
        Ok(Entry {
            kind,
            params,
            salt,
            nonce,
            ct,
        })
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Version {
    /// Entries sealed under the raw PIN (read only).
    V1,
    /// Entries sealed under keys from the root helper's pepper named here.
    V2 { pepper_id: String },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Wrap {
    pub version: Version,
    pub entries: Vec<Entry>,
}

impl Wrap {
    /// An empty version 2 wrap for the helper pepper `pepper_id`.
    pub fn new(pepper_id: &str) -> Wrap {
        Wrap {
            version: Version::V2 {
                pepper_id: pepper_id.to_owned(),
            },
            entries: Vec::new(),
        }
    }

    fn header(&self) -> String {
        match &self.version {
            Version::V1 => HEADER_V1.to_owned(),
            Version::V2 { pepper_id } => format!("{HEADER_V2} {pepper_id}"),
        }
    }

    /// The pepper a version 2 wrap was sealed under.
    pub fn pepper_id(&self) -> Option<&str> {
        match &self.version {
            Version::V1 => None,
            Version::V2 { pepper_id } => Some(pepper_id),
        }
    }

    pub fn is_v1(&self) -> bool {
        self.version == Version::V1
    }

    pub fn parse(text: &str) -> Result<Wrap, Error> {
        let mut lines = text.lines();
        let version = match lines.next() {
            Some(HEADER_V1) => Version::V1,
            Some(line) => match line
                .strip_prefix(HEADER_V2)
                .and_then(|r| r.strip_prefix(' '))
            {
                Some(id) if crate::helper::valid_pepper_id(id) => Version::V2 {
                    pepper_id: id.to_owned(),
                },
                _ => return Err(Error::Format("missing or unknown header")),
            },
            None => return Err(Error::Format("missing or unknown header")),
        };
        let mut entries = Vec::new();
        for line in lines {
            if line.is_empty() {
                continue;
            }
            if entries.len() == MAX_ENTRIES {
                return Err(Error::Format("too many entries"));
            }
            entries.push(Entry::from_line(line)?);
        }
        if entries.is_empty() {
            return Err(Error::Format("no entries"));
        }
        Ok(Wrap { version, entries })
    }

    pub fn serialize(&self) -> String {
        let mut out = self.header();
        out.push('\n');
        for entry in &self.entries {
            out.push_str(&entry.to_line());
            out.push('\n');
        }
        out
    }

    /// Seal `master` under `secret` as a new entry of kind `kind`.
    pub fn add(
        &mut self,
        kind: Kind,
        secret: &[u8],
        master: &Master,
        params: KdfParams,
    ) -> Result<(), Error> {
        let entry = Entry::seal(kind, secret, master, params, &self.header())?;
        self.entries.push(entry);
        Ok(())
    }

    /// The index of the first entry of kind `kind` that `secret` opens, and
    /// the master.
    pub fn open(&self, kind: Kind, secret: &[u8]) -> Result<Option<(usize, Master)>, Error> {
        let header = self.header();
        for (i, entry) in self.entries.iter().enumerate() {
            if let Some(master) = entry.open(kind, secret, &header)? {
                return Ok(Some((i, master)));
            }
        }
        Ok(None)
    }

    /// Whether the entry at `i` opens with `secret` of kind `kind`.
    pub fn entry_opens(&self, i: usize, kind: Kind, secret: &[u8]) -> Result<bool, Error> {
        Ok(self.entries[i]
            .open(kind, secret, &self.header())?
            .is_some())
    }

    /// The same wrap with only the entry at `i`.
    pub fn keep_only(&self, i: usize) -> Wrap {
        Wrap {
            version: self.version.clone(),
            entries: vec![self.entries[i].clone()],
        }
    }

    pub fn has_kind(&self, kind: Kind) -> bool {
        self.entries.iter().any(|e| e.kind == kind)
    }
}

/// A version 1 wrap as the previous release wrote it (for the tests).
#[cfg(test)]
pub fn v1(pins: &[&[u8]], master: &Master) -> Wrap {
    let mut wrap = Wrap {
        version: Version::V1,
        entries: Vec::new(),
    };
    for pin in pins {
        wrap.add(Kind::of(pin), pin, master, CHEAP).unwrap();
    }
    wrap
}

#[cfg(test)]
mod tests {
    use super::*;

    const PID: &str = "0123456789abcdef0123456789abcdef";

    fn one(kind: Kind, secret: &[u8]) -> (Wrap, Master) {
        let master = new_master().unwrap();
        let mut wrap = Wrap::new(PID);
        wrap.add(kind, secret, &master, CHEAP).unwrap();
        (wrap, master)
    }

    #[test]
    fn right_key_opens_wrong_key_does_not() {
        let (wrap, master) = one(Kind::Pin, &[1; 32]);
        let (i, got) = wrap.open(Kind::Pin, &[1; 32]).unwrap().unwrap();
        assert_eq!(i, 0);
        assert_eq!(*got, *master);
        assert!(wrap.open(Kind::Pin, &[2; 32]).unwrap().is_none());
        assert!(wrap.open(Kind::NoPin, &[1; 32]).unwrap().is_none());
    }

    #[test]
    fn text_round_trip() {
        let (mut wrap, master) = one(Kind::Pin, &[1; 32]);
        wrap.add(Kind::NoPin, &[2; 32], &master, DEFAULT_PARAMS)
            .unwrap();
        let text = wrap.serialize();
        assert!(text.starts_with(&format!(
            "xx-keyring-wrap 2 {PID}\nentry pin argon2id 64 1 1 "
        )));
        assert!(text.contains("\nentry nopin argon2id 32768 2 1 "));
        assert_eq!(Wrap::parse(&text).unwrap(), wrap);
        assert_eq!(Wrap::parse(&text).unwrap().pepper_id(), Some(PID));
    }

    #[test]
    fn version_1_still_reads_and_opens_with_the_pin() {
        let master = new_master().unwrap();
        let wrap = v1(&[b"1234", b""], &master);
        let text = wrap.serialize();
        assert!(text.starts_with("xx-keyring-wrap 1\nentry pin argon2id 64 1 1 "));
        let parsed = Wrap::parse(&text).unwrap();
        assert!(parsed.is_v1() && parsed.pepper_id().is_none());
        assert_eq!(
            *parsed.open(Kind::Pin, b"1234").unwrap().unwrap().1,
            *master
        );
        assert_eq!(*parsed.open(Kind::NoPin, b"").unwrap().unwrap().1, *master);
    }

    #[test]
    fn edited_header_breaks_the_tag() {
        let (wrap, _) = one(Kind::Pin, &[1; 32]);
        let text = wrap.serialize();
        // Another pepper id, or a downgrade to version 1.
        let other = text.replace(PID, "fedcba9876543210fedcba9876543210");
        let other = Wrap::parse(&other).unwrap();
        assert!(other.open(Kind::Pin, &[1; 32]).unwrap().is_none());
        let first = text.lines().next().unwrap();
        let down = Wrap::parse(&text.replacen(first, HEADER_V1, 1)).unwrap();
        assert!(down.open(Kind::Pin, &[1; 32]).unwrap().is_none());
    }

    #[test]
    fn edited_parameters_break_the_tag() {
        let (wrap, _) = one(Kind::Pin, &[1; 32]);
        let text = wrap
            .serialize()
            .replace("argon2id 64 1 1", "argon2id 64 2 1");
        let edited = Wrap::parse(&text).unwrap();
        assert!(edited.open(Kind::Pin, &[1; 32]).unwrap().is_none());
    }

    #[test]
    fn swapped_kind_breaks_the_tag() {
        let (wrap, _) = one(Kind::Pin, &[1; 32]);
        let text = wrap.serialize().replace("entry pin ", "entry nopin ");
        let edited = Wrap::parse(&text).unwrap();
        assert!(edited.open(Kind::NoPin, &[1; 32]).unwrap().is_none());
    }

    #[test]
    fn damaged_files_are_refused() {
        let (wrap, _) = one(Kind::Pin, &[1; 32]);
        let good = wrap.serialize();
        let bad = [
            String::new(),
            "xx-keyring-wrap 2\n".to_string(),
            format!("xx-keyring-wrap 2 {PID}\n"),
            "xx-keyring-wrap 1\n".to_string(),
            good.replace(PID, "ZZ"),
            good.replace(PID, ""),
            good.replace(&format!("2 {PID}"), &format!("3 {PID}")),
            good.replace("argon2id 64 1 1", "argon2id 64 99 1"),
            good.replace("argon2id 64 1 1", "argon2id 4 1 1"),
            good.replace("argon2id 64 1 1", "argon2id 99999999 1 1"),
            good.replace("argon2id", "scrypt"),
            good.replace("entry pin", "entry fingerprint"),
            good.trim_end().to_string() + "00\n",
            good.trim_end().to_string() + " extra\n",
        ];
        for text in bad {
            assert!(Wrap::parse(&text).is_err(), "accepted {text:?}");
        }
    }

    #[test]
    fn keep_only_keeps_the_version() {
        let (mut wrap, master) = one(Kind::Pin, &[1; 32]);
        wrap.add(Kind::Pin, &[2; 32], &master, CHEAP).unwrap();
        let kept = wrap.keep_only(1);
        assert_eq!(kept.entries.len(), 1);
        assert_eq!(*kept.open(Kind::Pin, &[2; 32]).unwrap().unwrap().1, *master);
        assert!(wrap.entry_opens(0, Kind::Pin, &[1; 32]).unwrap());
        assert!(!wrap.entry_opens(0, Kind::Pin, &[2; 32]).unwrap());
    }

    #[test]
    fn param_bounds() {
        assert!(DEFAULT_PARAMS.is_sane());
        assert!(CHEAP.is_sane());
        assert!(!KdfParams {
            m_kib: 15,
            t: 1,
            p: 2
        }
        .is_sane());
        assert!(!KdfParams {
            m_kib: 64,
            t: 0,
            p: 1
        }
        .is_sane());
        assert!(!KdfParams {
            m_kib: 64,
            t: 1,
            p: 9
        }
        .is_sane());
    }

    #[test]
    fn masters_are_random() {
        assert_ne!(*new_master().unwrap(), *new_master().unwrap());
    }
}
