// SPDX-License-Identifier: MPL-2.0
//! The wrap: the keyring secret (a random 32-byte master), encrypted once
//! per PIN that may open it.
//!
//! Text format, one record per line:
//!
//! ```text
//! xx-keyring-wrap 1
//! entry <pin|nopin> argon2id <m_kib> <t> <p> <salt hex> <nonce hex> <ciphertext hex>
//! ```
//!
//! Each entry is XChaCha20-Poly1305 over the master, under a key that
//! Argon2id (v0x13, 32-byte output) derives from the PIN and a random
//! 16-byte salt. The associated data repeats the header and the entry's
//! parameters, so a parameter cannot be edited without breaking the tag.
//! An empty PIN (a phone with no PIN) gets a `nopin` entry: it keeps the
//! same shape but protects nothing, as the phone itself asks for nothing.

use argon2::{Algorithm, Argon2, Params, Version};
use chacha20poly1305::aead::{Aead, KeyInit, Payload};
use chacha20poly1305::{XChaCha20Poly1305, XNonce};
use zeroize::Zeroizing;

use crate::hex;

pub const HEADER: &str = "xx-keyring-wrap 1";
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

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Pin,
    NoPin,
}

impl Kind {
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
    pin: &[u8],
    params: &KdfParams,
    salt: &[u8; SALT_LEN],
) -> Result<Zeroizing<[u8; 32]>, Error> {
    let p = Params::new(params.m_kib, params.t, params.p, Some(32))
        .map_err(|_| Error::Crypto("argon2 parameters"))?;
    let mut key = Zeroizing::new([0u8; 32]);
    Argon2::new(Algorithm::Argon2id, Version::V0x13, p)
        .hash_password_into(pin, salt, &mut key[..])
        .map_err(|_| Error::Crypto("argon2"))?;
    Ok(key)
}

fn cipher(key: &[u8; 32]) -> Result<XChaCha20Poly1305, Error> {
    XChaCha20Poly1305::new_from_slice(key).map_err(|_| Error::Crypto("key length"))
}

impl Entry {
    fn aad(&self) -> String {
        format!(
            "{HEADER} {} argon2id {} {} {} {}",
            self.kind.name(),
            self.params.m_kib,
            self.params.t,
            self.params.p,
            hex::encode_string(&self.salt)
        )
    }

    /// Wrap `master` under `pin`.
    pub fn seal(pin: &[u8], master: &Master, params: KdfParams) -> Result<Entry, Error> {
        let mut entry = Entry {
            kind: Kind::of(pin),
            params,
            salt: random()?,
            nonce: random()?,
            ct: Vec::new(),
        };
        let key = derive(pin, &entry.params, &entry.salt)?;
        let aad = entry.aad();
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

    /// The master, if `pin` opens this entry. A PIN only tries entries of
    /// its own kind, so the empty PIN never pays for a PIN entry's Argon2
    /// and a PIN never opens the `nopin` entry.
    pub fn open(&self, pin: &[u8]) -> Result<Option<Master>, Error> {
        if Kind::of(pin) != self.kind {
            return Ok(None);
        }
        let key = derive(pin, &self.params, &self.salt)?;
        let aad = self.aad();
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

#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct Wrap {
    pub entries: Vec<Entry>,
}

impl Wrap {
    pub fn parse(text: &str) -> Result<Wrap, Error> {
        let mut lines = text.lines();
        if lines.next() != Some(HEADER) {
            return Err(Error::Format("missing or unknown header"));
        }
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
        Ok(Wrap { entries })
    }

    pub fn serialize(&self) -> String {
        let mut out = String::from(HEADER);
        out.push('\n');
        for entry in &self.entries {
            out.push_str(&entry.to_line());
            out.push('\n');
        }
        out
    }

    /// The index of the first entry `pin` opens, and the master.
    pub fn open(&self, pin: &[u8]) -> Result<Option<(usize, Master)>, Error> {
        for (i, entry) in self.entries.iter().enumerate() {
            if let Some(master) = entry.open(pin)? {
                return Ok(Some((i, master)));
            }
        }
        Ok(None)
    }

    pub fn has_kind(&self, kind: Kind) -> bool {
        self.entries.iter().any(|e| e.kind == kind)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn one(pin: &[u8]) -> (Wrap, Master) {
        let master = new_master().unwrap();
        let entry = Entry::seal(pin, &master, CHEAP).unwrap();
        (
            Wrap {
                entries: vec![entry],
            },
            master,
        )
    }

    #[test]
    fn right_pin_opens_wrong_pin_does_not() {
        let (wrap, master) = one(b"1234");
        let (i, got) = wrap.open(b"1234").unwrap().unwrap();
        assert_eq!(i, 0);
        assert_eq!(*got, *master);
        assert!(wrap.open(b"1235").unwrap().is_none());
        assert!(wrap.open(b"").unwrap().is_none());
    }

    #[test]
    fn no_pin_entry_opens_only_with_the_empty_pin() {
        let (wrap, master) = one(b"");
        assert_eq!(wrap.entries[0].kind, Kind::NoPin);
        assert_eq!(*wrap.open(b"").unwrap().unwrap().1, *master);
        assert!(wrap.open(b"0000").unwrap().is_none());
    }

    #[test]
    fn text_round_trip() {
        let (mut wrap, master) = one(b"1234");
        wrap.entries
            .push(Entry::seal(b"", &master, DEFAULT_PARAMS).unwrap());
        let text = wrap.serialize();
        assert!(text.starts_with("xx-keyring-wrap 1\nentry pin argon2id 64 1 1 "));
        assert!(text.contains("\nentry nopin argon2id 32768 2 1 "));
        assert!(!text.contains("1234"));
        assert_eq!(Wrap::parse(&text).unwrap(), wrap);
    }

    #[test]
    fn edited_parameters_break_the_tag() {
        let (wrap, _) = one(b"1234");
        let text = wrap
            .serialize()
            .replace("argon2id 64 1 1", "argon2id 64 2 1");
        let edited = Wrap::parse(&text).unwrap();
        assert!(edited.open(b"1234").unwrap().is_none());
    }

    #[test]
    fn swapped_kind_breaks_the_tag() {
        let (wrap, _) = one(b"1234");
        let text = wrap.serialize().replace("entry pin ", "entry nopin ");
        let edited = Wrap::parse(&text).unwrap();
        assert!(edited.open(b"").unwrap().is_none());
    }

    #[test]
    fn damaged_files_are_refused() {
        let (wrap, _) = one(b"1234");
        let good = wrap.serialize();
        let bad = [
            String::new(),
            "xx-keyring-wrap 2\n".to_string(),
            "xx-keyring-wrap 1\n".to_string(),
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
