// SPDX-License-Identifier: MPL-2.0
//! Where wrap keys come from: the root helper (`io.piercingxx.XXWM.Helper1`
//! on the system bus, `xx-wm/docs/helper.md`).
//!
//! `KeyringKey(s pin) → (ay key, u retry_after, b has_pin, s pepper_id)`
//! checks the PIN against the caller's own record, with the same lockout as
//! `VerifyPin`, and only then releases `HMAC-SHA256(pepper, domain || pin)`.
//! The pepper is 32 random bytes per user that only root can read, so the
//! key cannot be computed from the wrap file and a PIN guess alone. With no
//! PIN on record the key is the no-PIN key, whatever was sent.
//!
//! `KeyringKeyPair(s pin, s new_pin)` checks `pin` the same way and also
//! releases the key for `new_pin`, so a PIN change can add the new PIN's
//! entry to the wrap before the PIN changes (see `ops`).

use std::path::PathBuf;
use std::time::Duration;

use zeroize::Zeroizing;

use crate::dbus;

pub const KEY_LEN: usize = 32;
pub type Key = Zeroizing<[u8; KEY_LEN]>;

const BUS_NAME: &str = "io.piercingxx.XXWM.Helper1";
const OBJECT_PATH: &str = "/io/piercingxx/XXWM/Helper1";
/// Long enough for D-Bus activation of the helper and its scrypt check.
pub const DEFAULT_TIMEOUT: Duration = Duration::from_secs(25);
/// The helper's own limit (PIN_MAX_LEN); longer input is never sent.
const MAX_PIN: usize = 64;

/// What the helper released for a PIN it accepted.
pub struct Keys {
    /// The key for the PIN sent (the no-PIN key when `has_pin` is false).
    pub key: Key,
    /// The key for `new_pin`, when one was asked for and a PIN is on record.
    pub new_key: Option<Key>,
    /// Whether the helper holds a PIN for this user.
    pub has_pin: bool,
    /// Names the helper's pepper (not secret): a wrap sealed under another
    /// pepper cannot be opened here.
    pub pepper_id: String,
}

impl Keys {
    /// The kind of wrap entry `key` opens.
    pub fn kind(&self) -> crate::wrap::Kind {
        if self.has_pin {
            crate::wrap::Kind::Pin
        } else {
            crate::wrap::Kind::NoPin
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Refusal {
    /// The helper did not accept the PIN (the attempt was counted).
    WrongPin,
    /// Locked out for this many more seconds.
    LockedOut(u32),
    /// The helper could not be asked, or failed (never holds a secret).
    Unavailable(String),
}

pub trait KeySource {
    /// Keys for `pin`, and for `new_pin` when given.
    fn keys(&mut self, pin: &[u8], new_pin: Option<&[u8]>) -> Result<Keys, Refusal>;
}

/// Pepper ids are lowercase hex; the helper sends 32 characters.
pub fn valid_pepper_id(id: &str) -> bool {
    (8..=64).contains(&id.len()) && id.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

/// PINs go over the bus as D-Bus strings: UTF-8, no NUL.
fn pin_text(pin: &[u8]) -> Option<&[u8]> {
    (pin.len() <= MAX_PIN && !pin.contains(&0) && std::str::from_utf8(pin).is_ok()).then_some(pin)
}

fn key_from(raw: &[u8]) -> Result<Key, Refusal> {
    if raw.len() != KEY_LEN {
        return Err(Refusal::Unavailable(
            "the helper sent a key of the wrong length".into(),
        ));
    }
    let mut key = Zeroizing::new([0u8; KEY_LEN]);
    key.copy_from_slice(raw);
    Ok(key)
}

/// The real helper on the system bus. Connects on first use.
pub struct SystemHelper {
    path: Option<PathBuf>,
    timeout: Duration,
    conn: Option<dbus::Conn>,
}

impl SystemHelper {
    pub fn new(path: Option<PathBuf>, timeout: Duration) -> SystemHelper {
        SystemHelper {
            path,
            timeout,
            conn: None,
        }
    }

    /// The bus from `DBUS_SYSTEM_BUS_ADDRESS` (or the standard socket).
    pub fn from_env() -> SystemHelper {
        SystemHelper::new(dbus::system_bus_path(), DEFAULT_TIMEOUT)
    }

    fn unavailable(e: dbus::Error) -> Refusal {
        Refusal::Unavailable(match e {
            dbus::Error::Remote(name) if name.ends_with(".UnknownMethod") => {
                format!("{name} (the PIN service is older than this helper)")
            }
            other => other.to_string(),
        })
    }
}

impl KeySource for SystemHelper {
    fn keys(&mut self, pin: &[u8], new_pin: Option<&[u8]>) -> Result<Keys, Refusal> {
        // The helper would refuse such text as well; nothing worth counting.
        let pin = pin_text(pin).ok_or(Refusal::WrongPin)?;
        let new_pin = match new_pin {
            Some(p) => Some(pin_text(p).ok_or(Refusal::WrongPin)?),
            None => None,
        };
        let mut body = dbus::Writer::with_capacity(16 + 2 * MAX_PIN);
        body.string(pin);
        let (member, signature, reply_sig) = match new_pin {
            Some(p) => {
                body.string(p);
                ("KeyringKeyPair", "ss", "ayayubs")
            }
            None => ("KeyringKey", "s", "ayubs"),
        };
        let body = body.into_inner();
        if self.conn.is_none() {
            let path = self
                .path
                .clone()
                .ok_or_else(|| Refusal::Unavailable("no usable system bus address".into()))?;
            self.conn = Some(dbus::Conn::connect(&path, self.timeout).map_err(Self::unavailable)?);
        }
        let conn = self.conn.as_mut().expect("connected above");
        let reply = conn
            .call(BUS_NAME, OBJECT_PATH, BUS_NAME, member, signature, &body)
            .map_err(Self::unavailable)?;
        if reply.signature != reply_sig {
            return Err(Refusal::Unavailable(format!(
                "unexpected reply signature {:?}",
                reply.signature
            )));
        }
        let bad = |e: dbus::Error| Refusal::Unavailable(e.to_string());
        let mut r = reply.body();
        let key = r.bytes().map_err(bad)?;
        let new_key = if new_pin.is_some() {
            Some(r.bytes().map_err(bad)?)
        } else {
            None
        };
        let retry = r.u32().map_err(bad)?;
        let has_pin = r.boolean().map_err(bad)?;
        let pepper_id = r.string().map_err(bad)?;
        if !r.at_end() {
            return Err(Refusal::Unavailable("trailing bytes in the reply".into()));
        }
        if key.is_empty() {
            return Err(if retry > 0 {
                Refusal::LockedOut(retry)
            } else {
                Refusal::WrongPin
            });
        }
        if !valid_pepper_id(pepper_id) {
            return Err(Refusal::Unavailable(
                "the helper sent a bad pepper id".into(),
            ));
        }
        Ok(Keys {
            key: key_from(key)?,
            new_key: match new_key {
                Some(k) if !k.is_empty() => Some(key_from(k)?),
                _ => None,
            },
            has_pin,
            pepper_id: pepper_id.to_owned(),
        })
    }
}

/// A helper in memory for the tests: one user's PIN record and pepper, the
/// same lockout rule as the real one (five free misses, then 30 s more per
/// miss), and a key derivation that depends on the pepper and the PIN the
/// same way HMAC does (not HMAC itself: the tests need no hash crate).
#[cfg(test)]
pub mod fake {
    use super::*;

    pub struct FakeHelper {
        pub pepper: [u8; 32],
        pub pin: Option<Vec<u8>>,
        pub fails: u32,
        pub locked: u32,
        pub down: bool,
        pub calls: usize,
    }

    impl FakeHelper {
        /// A helper holding `pin` (`b""`: no PIN on record).
        pub fn new(pin: &[u8]) -> FakeHelper {
            FakeHelper {
                pepper: [7; 32],
                pin: (!pin.is_empty()).then(|| pin.to_vec()),
                fails: 0,
                locked: 0,
                down: false,
                calls: 0,
            }
        }

        /// The pepper is gone (a reinstall): a new one is made on next use.
        pub fn lose_pepper(&mut self) {
            self.pepper = [self.pepper[0].wrapping_add(1); 32];
        }

        pub fn derive(&self, pin: &[u8]) -> Key {
            let mut key = Zeroizing::new([0u8; KEY_LEN]);
            let mut h: u64 = 0xcbf2_9ce4_8422_2325;
            for (i, out) in key.iter_mut().enumerate() {
                for &b in pin.iter().chain(&[0xff, i as u8]) {
                    h ^= u64::from(b);
                    h = h.wrapping_mul(0x0100_0000_01b3);
                }
                *out = self.pepper[i] ^ (h >> 24) as u8;
            }
            key
        }

        pub fn pepper_id(&self) -> String {
            crate::hex::encode_string(&self.derive(b"\0pepper id")[..16])
        }

        /// The key the helper hands out for a PIN it accepts now.
        pub fn current_key(&self) -> Key {
            self.derive(self.pin.as_deref().unwrap_or(b""))
        }
    }

    impl KeySource for FakeHelper {
        fn keys(&mut self, pin: &[u8], new_pin: Option<&[u8]>) -> Result<Keys, Refusal> {
            self.calls += 1;
            if self.down {
                return Err(Refusal::Unavailable("fake helper down".into()));
            }
            let Some(record) = self.pin.clone() else {
                return Ok(Keys {
                    key: self.derive(b""),
                    new_key: None,
                    has_pin: false,
                    pepper_id: self.pepper_id(),
                });
            };
            if self.locked > 0 {
                return Err(Refusal::LockedOut(self.locked));
            }
            if pin.is_empty() {
                return Err(Refusal::WrongPin);
            }
            if pin != record.as_slice() {
                self.fails += 1;
                if self.fails >= 5 {
                    self.locked = 30 * (self.fails - 4);
                    return Err(Refusal::LockedOut(self.locked));
                }
                return Err(Refusal::WrongPin);
            }
            self.fails = 0;
            Ok(Keys {
                key: self.derive(pin),
                new_key: new_pin.map(|p| self.derive(p)),
                has_pin: true,
                pepper_id: self.pepper_id(),
            })
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pepper_ids() {
        assert!(valid_pepper_id("0123456789abcdef0123456789abcdef"));
        assert!(!valid_pepper_id("0123456789ABCDEF"));
        assert!(!valid_pepper_id("abc"));
        assert!(!valid_pepper_id(&"a".repeat(65)));
        assert!(!valid_pepper_id("0123456789abcdeg"));
    }

    #[test]
    fn pin_text_rules() {
        assert!(pin_text(b"1234").is_some());
        assert!(pin_text(b"").is_some());
        assert!(pin_text(b"12\x0034").is_none());
        assert!(pin_text(b"\xff\xfe").is_none());
        assert!(pin_text(&[b'1'; 65]).is_none());
    }

    #[test]
    fn bad_pins_never_reach_the_bus() {
        // No bus at all: a call would fail as Unavailable, not WrongPin.
        let mut helper = SystemHelper::new(None, Duration::from_millis(10));
        assert_eq!(helper.keys(b"\xff", None).err(), Some(Refusal::WrongPin));
        assert_eq!(
            helper.keys(b"1234", Some(b"1\x002")).err(),
            Some(Refusal::WrongPin)
        );
        assert!(matches!(
            helper.keys(b"1234", None).err(),
            Some(Refusal::Unavailable(_))
        ));
    }

    #[test]
    fn fake_keys_depend_on_pin_and_pepper() {
        let mut fake = fake::FakeHelper::new(b"1234");
        let a = fake.derive(b"1234");
        assert_ne!(*a, *fake.derive(b"1235"));
        assert_ne!(*a, *fake.derive(b""));
        let id = fake.pepper_id();
        fake.lose_pepper();
        assert_ne!(*a, *fake.derive(b"1234"));
        assert_ne!(id, fake.pepper_id());
    }
}
