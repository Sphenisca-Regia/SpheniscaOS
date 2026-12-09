// SPDX-License-Identifier: MPL-2.0
//! Which input devices count as a hardware keyboard (design §4.2).
//!
//! A device qualifies when all of these hold:
//!
//! * udev tagged it `ID_INPUT_KEYBOARD=1`;
//! * its key capability bitmap has all 26 letter keys;
//! * its bus is USB (`0x03`) or Bluetooth (`0x05`);
//! * it is not virtual: not `BUS_VIRTUAL` (`0x06`) and not a uinput device
//!   (devpath under `/devices/virtual/input/`).
//!
//! Bluetooth HID over GATT goes through uhid, whose devpath is under
//! `/devices/virtual/misc/uhid/`, so "virtual" must not mean "anything under
//! `/devices/virtual`".
//!
//! The phone's own keys (gpio-keys, bus host), touchscreens (bus I2C) and the
//! on-screen keyboards fail these tests. xx-keyboard and squeekboard use the
//! Wayland virtual-keyboard protocol and make no kernel device at all; their
//! names are on a deny list anyway, in case one is ever run over uinput.
use std::collections::BTreeMap;

/// Device properties: the kernel `uevent` keys of an `inputN` device merged
/// with udev's `E:` properties for it and its event node.
pub type Props = BTreeMap<String, String>;

pub const BUS_USB: u16 = 0x03;
pub const BUS_BLUETOOTH: u16 = 0x05;
pub const BUS_VIRTUAL: u16 = 0x06;

/// Names that never count, matched case-insensitively as substrings.
pub const DENIED_NAMES: [&str; 3] = ["gpio-keys", "squeekboard", "xx-keyboard"];

/// Linux key codes: KEY_Q..KEY_P, KEY_A..KEY_L, KEY_Z..KEY_M.
pub const LETTER_KEYS: [u32; 26] = [
    16, 17, 18, 19, 20, 21, 22, 23, 24, 25, // Q W E R T Y U I O P
    30, 31, 32, 33, 34, 35, 36, 37, 38, // A S D F G H J K L
    44, 45, 46, 47, 48, 49, 50, // Z X C V B N M
];

/// Why a device does or does not count.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    Keyboard,
    /// udev did not mark it `ID_INPUT_KEYBOARD=1`.
    NotKeyboard,
    /// uinput or `BUS_VIRTUAL`.
    Virtual,
    /// Not USB or Bluetooth (or no bus could be read).
    Bus,
    /// A touchscreen, whatever else it claims.
    Touchscreen,
    /// Some of the 26 letter keys are missing (or the bitmap is unreadable).
    NoLetters,
    /// On the built-in or configured deny list.
    Denied,
}

impl Verdict {
    pub fn as_str(&self) -> &'static str {
        match self {
            Verdict::Keyboard => "keyboard",
            Verdict::NotKeyboard => "not tagged ID_INPUT_KEYBOARD=1",
            Verdict::Virtual => "virtual device",
            Verdict::Bus => "bus is not USB or Bluetooth",
            Verdict::Touchscreen => "touchscreen",
            Verdict::NoLetters => "no letter keys",
            Verdict::Denied => "on the deny list",
        }
    }
}

fn prop<'a>(props: &'a Props, key: &str) -> Option<&'a str> {
    props.get(key).map(|v| v.trim())
}

/// The device name without the quotes the kernel puts around it.
pub fn name(props: &Props) -> String {
    prop(props, "NAME")
        .map(|n| n.trim_matches('"').to_owned())
        .unwrap_or_default()
}

/// `PRODUCT=bus/vendor/product/version`, all hex.
fn product(props: &Props) -> Option<[u16; 4]> {
    let text = prop(props, "PRODUCT")?;
    let mut out = [0u16; 4];
    let mut parts = text.split('/');
    for slot in out.iter_mut() {
        *slot = u16::from_str_radix(parts.next()?.trim(), 16).ok()?;
    }
    if parts.next().is_some() {
        return None;
    }
    Some(out)
}

/// The bus type, from `PRODUCT`, or from udev's `ID_BUS` when `PRODUCT` is
/// missing or unreadable.
pub fn bus(props: &Props) -> Option<u16> {
    if let Some([bus, ..]) = product(props) {
        return Some(bus);
    }
    match prop(props, "ID_BUS")? {
        "usb" => Some(BUS_USB),
        "bluetooth" => Some(BUS_BLUETOOTH),
        _ => None,
    }
}

/// Whether bit `code` is set in a kernel capability bitmap: hex words of
/// `word_bits` bits, separated by spaces, most significant word first (the
/// format of `capabilities/key` and the uevent `KEY=`). `None` when the text
/// is not such a bitmap.
pub fn bitmap_has(bitmap: &str, code: u32, word_bits: u32) -> Option<bool> {
    if word_bits == 0 || word_bits > 64 {
        return None;
    }
    let words: Vec<&str> = bitmap.split_whitespace().collect();
    let mut values = Vec::with_capacity(words.len());
    for w in &words {
        if w.is_empty() || w.len() > (word_bits as usize).div_ceil(4) {
            return None;
        }
        let v = u64::from_str_radix(w, 16).ok()?;
        if word_bits < 64 && v >> word_bits != 0 {
            return None;
        }
        values.push(v);
    }
    let index = (code / word_bits) as usize;
    if index >= values.len() {
        return Some(false);
    }
    let word = values.get(values.len() - 1 - index).copied()?;
    Some(word >> (code % word_bits) & 1 == 1)
}

/// The kernel prints the bitmap in `unsigned long` words: 64 bits on the
/// 64-bit targets xx-os runs on.
pub const NATIVE_WORD_BITS: u32 = usize::BITS;

pub fn has_letters(bitmap: &str, word_bits: u32) -> bool {
    LETTER_KEYS
        .iter()
        .all(|&k| bitmap_has(bitmap, k, word_bits) == Some(true))
}

/// Whether `pattern` from `ignored_keyboards` matches: `vvvv:pppp` (hex USB or
/// Bluetooth ids) matches the ids, anything else is a case-insensitive
/// substring of the name.
fn ignored_by(pattern: &str, name_lower: &str, ids: Option<(u16, u16)>) -> bool {
    let pattern = pattern.trim();
    if pattern.is_empty() {
        return false;
    }
    if let Some((v, p)) = pattern.split_once(':') {
        if let (Ok(v), Ok(p)) = (u16::from_str_radix(v, 16), u16::from_str_radix(p, 16)) {
            return ids == Some((v, p));
        }
    }
    name_lower.contains(&pattern.to_lowercase())
}

/// Decides whether one input device is a hardware keyboard.
pub fn classify(props: &Props, ignored: &[String]) -> Verdict {
    classify_with(props, ignored, NATIVE_WORD_BITS)
}

pub fn classify_with(props: &Props, ignored: &[String], word_bits: u32) -> Verdict {
    if prop(props, "ID_INPUT_KEYBOARD") != Some("1") {
        return Verdict::NotKeyboard;
    }
    let bus = bus(props);
    let uinput = prop(props, "DEVPATH").is_some_and(|p| p.starts_with("/devices/virtual/input/"));
    if uinput || bus == Some(BUS_VIRTUAL) {
        return Verdict::Virtual;
    }
    if !matches!(bus, Some(BUS_USB) | Some(BUS_BLUETOOTH)) {
        return Verdict::Bus;
    }
    if prop(props, "ID_INPUT_TOUCHSCREEN") == Some("1") {
        return Verdict::Touchscreen;
    }
    if !has_letters(prop(props, "KEY").unwrap_or(""), word_bits) {
        return Verdict::NoLetters;
    }
    let name = name(props).to_lowercase();
    let ids = product(props).map(|[_, v, p, _]| (v, p));
    if DENIED_NAMES.iter().any(|d| name.contains(d))
        || ignored.iter().any(|pat| ignored_by(pat, &name, ids))
    {
        return Verdict::Denied;
    }
    Verdict::Keyboard
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The KEY= bitmap of a common USB keyboard (Logitech K120), as the
    /// kernel prints it on a 64-bit machine.
    const FULL_KB: &str = "1000000000007 ff800000000007ff febeffdff3cfffff fffffffffffffffe";
    /// A keyboard's "Consumer Control" interface: media keys only.
    const CONSUMER: &str = "1 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 3ff 0 0 0 0 0 0 0 0 7 0 0 0";
    /// gpio-keys on a phone: power and volume.
    const GPIO: &str = "10000000000000 0";
    /// A touchscreen: BTN_TOUCH only.
    const TOUCH: &str = "400 0 0 0 0 0";

    fn props(pairs: &[(&str, &str)]) -> Props {
        pairs
            .iter()
            .map(|(k, v)| ((*k).to_owned(), (*v).to_owned()))
            .collect()
    }

    #[test]
    fn table() {
        let none: Vec<String> = vec![];
        let yubi = vec!["1050:0407".to_owned()];
        let by_name = vec!["yubico".to_owned()];
        #[rustfmt::skip]
        let table: Vec<(&str, Props, &Vec<String>, Verdict)> = vec![
            ("usb keyboard", props(&[
                ("PRODUCT", "3/46d/c31c/110"), ("NAME", "\"Logitech USB Keyboard\""),
                ("KEY", FULL_KB), ("ID_INPUT", "1"), ("ID_INPUT_KEY", "1"),
                ("ID_INPUT_KEYBOARD", "1"), ("ID_BUS", "usb"),
                ("DEVPATH", "/devices/platform/soc/a600000.usb/xhci-hcd.0.auto/usb1/1-1/1-1:1.0/0003:046D:C31C.0001/input/input5"),
            ]), &none, Verdict::Keyboard),
            ("bluetooth keyboard over uhid (HoG)", props(&[
                ("PRODUCT", "5/46d/b342/1"), ("NAME", "\"Keyboard K380\""),
                ("KEY", FULL_KB), ("ID_INPUT_KEYBOARD", "1"),
                ("DEVPATH", "/devices/virtual/misc/uhid/0005:046D:B342.0003/input/input22"),
            ]), &none, Verdict::Keyboard),
            ("bluetooth keyboard over hidp", props(&[
                ("PRODUCT", "5/4c/267/11b"), ("NAME", "\"Magic Keyboard\""),
                ("KEY", FULL_KB), ("ID_INPUT_KEYBOARD", "1"),
                ("DEVPATH", "/devices/platform/soc/bluetooth/hci0/hci0:256/0005:004C:0267.0004/input/input23"),
            ]), &none, Verdict::Keyboard),
            ("PRODUCT missing, ID_BUS=usb", props(&[
                ("NAME", "\"Some Keyboard\""), ("KEY", FULL_KB),
                ("ID_INPUT_KEYBOARD", "1"), ("ID_BUS", "usb"),
            ]), &none, Verdict::Keyboard),
            ("PRODUCT malformed, ID_BUS=bluetooth", props(&[
                ("PRODUCT", "zz/1/2"), ("KEY", FULL_KB),
                ("ID_INPUT_KEYBOARD", "1"), ("ID_BUS", "bluetooth"),
            ]), &none, Verdict::Keyboard),
            ("PRODUCT malformed, no ID_BUS", props(&[
                ("PRODUCT", "3/46d"), ("KEY", FULL_KB), ("ID_INPUT_KEYBOARD", "1"),
            ]), &none, Verdict::Bus),
            ("consumer control of the same keyboard", props(&[
                ("PRODUCT", "3/46d/c31c/110"), ("NAME", "\"Logitech USB Keyboard Consumer Control\""),
                ("KEY", CONSUMER), ("ID_INPUT_KEY", "1"),
            ]), &none, Verdict::NotKeyboard),
            ("consumer control tagged as keyboard anyway", props(&[
                ("PRODUCT", "3/46d/c31c/110"), ("KEY", CONSUMER), ("ID_INPUT_KEYBOARD", "1"),
            ]), &none, Verdict::NoLetters),
            ("gpio-keys", props(&[
                ("PRODUCT", "19/1/1/100"), ("NAME", "\"gpio-keys\""), ("KEY", GPIO),
                ("ID_INPUT_KEY", "1"), ("DEVPATH", "/devices/platform/gpio-keys/input/input0"),
            ]), &none, Verdict::NotKeyboard),
            ("gpio-keys even if tagged keyboard", props(&[
                ("PRODUCT", "19/1/1/100"), ("NAME", "\"gpio-keys\""), ("KEY", FULL_KB),
                ("ID_INPUT_KEYBOARD", "1"),
            ]), &none, Verdict::Bus),
            ("i2c touchscreen", props(&[
                ("PRODUCT", "18/27c6/1001/100"), ("NAME", "\"Goodix Capacitive TouchScreen\""),
                ("KEY", TOUCH), ("ID_INPUT_TOUCHSCREEN", "1"),
            ]), &none, Verdict::NotKeyboard),
            ("usb touchscreen tagged keyboard", props(&[
                ("PRODUCT", "3/eef/1/1"), ("KEY", FULL_KB), ("ID_INPUT_KEYBOARD", "1"),
                ("ID_INPUT_TOUCHSCREEN", "1"),
            ]), &none, Verdict::Touchscreen),
            ("squeekboard over uinput", props(&[
                ("PRODUCT", "6/0/0/0"), ("NAME", "\"squeekboard\""), ("KEY", FULL_KB),
                ("ID_INPUT_KEYBOARD", "1"), ("DEVPATH", "/devices/virtual/input/input42"),
            ]), &none, Verdict::Virtual),
            ("uinput device claiming USB", props(&[
                ("PRODUCT", "3/1234/5678/1"), ("NAME", "\"ydotoold virtual device\""),
                ("KEY", FULL_KB), ("ID_INPUT_KEYBOARD", "1"),
                ("DEVPATH", "/devices/virtual/input/input50"),
            ]), &none, Verdict::Virtual),
            ("xx-keyboard name on a USB bus", props(&[
                ("PRODUCT", "3/1/1/1"), ("NAME", "\"XX-Keyboard\""), ("KEY", FULL_KB),
                ("ID_INPUT_KEYBOARD", "1"),
            ]), &none, Verdict::Denied),
            ("yubikey counts by default", props(&[
                ("PRODUCT", "3/1050/407/110"), ("NAME", "\"Yubico YubiKey OTP+FIDO+CCID\""),
                ("KEY", FULL_KB), ("ID_INPUT_KEYBOARD", "1"),
            ]), &none, Verdict::Keyboard),
            ("yubikey ignored by id", props(&[
                ("PRODUCT", "3/1050/407/110"), ("NAME", "\"Yubico YubiKey OTP+FIDO+CCID\""),
                ("KEY", FULL_KB), ("ID_INPUT_KEYBOARD", "1"),
            ]), &yubi, Verdict::Denied),
            ("yubikey ignored by name", props(&[
                ("PRODUCT", "3/1050/407/110"), ("NAME", "\"Yubico YubiKey OTP+FIDO+CCID\""),
                ("KEY", FULL_KB), ("ID_INPUT_KEYBOARD", "1"),
            ]), &by_name, Verdict::Denied),
            ("ID_INPUT_KEYBOARD=0", props(&[
                ("PRODUCT", "3/46d/c31c/110"), ("KEY", FULL_KB), ("ID_INPUT_KEYBOARD", "0"),
            ]), &none, Verdict::NotKeyboard),
            ("KEY missing", props(&[
                ("PRODUCT", "3/46d/c31c/110"), ("ID_INPUT_KEYBOARD", "1"),
            ]), &none, Verdict::NoLetters),
            ("KEY garbage", props(&[
                ("PRODUCT", "3/46d/c31c/110"), ("KEY", "not hex at all"), ("ID_INPUT_KEYBOARD", "1"),
            ]), &none, Verdict::NoLetters),
            ("KEY word too long", props(&[
                ("PRODUCT", "3/46d/c31c/110"), ("KEY", "1fffffffffffffffff"), ("ID_INPUT_KEYBOARD", "1"),
            ]), &none, Verdict::NoLetters),
            ("nothing at all", props(&[]), &none, Verdict::NotKeyboard),
        ];
        for (what, p, ign, want) in table {
            assert_eq!(classify_with(&p, ign, 64), want, "{what}");
        }
    }

    #[test]
    fn bitmap() {
        assert_eq!(bitmap_has("1", 0, 64), Some(true));
        assert_eq!(bitmap_has("2", 0, 64), Some(false));
        assert_eq!(bitmap_has("1 0", 64, 64), Some(true));
        assert_eq!(bitmap_has("1 0", 0, 64), Some(false));
        assert_eq!(bitmap_has("0", 200, 64), Some(false));
        assert_eq!(bitmap_has("", 3, 64), Some(false));
        assert_eq!(bitmap_has("g", 3, 64), None);
        assert_eq!(bitmap_has("1", 3, 0), None);
        // 32-bit words: the same K120 bitmap a 32-bit kernel would print.
        let k120_32 = "10000 7 ff800000 7ff febeffdf f3cfffff ffffffff fffffffe";
        assert!(has_letters(k120_32, 32));
        assert_eq!(bitmap_has("100000000", 0, 32), None);
        assert!(has_letters(FULL_KB, 64));
        assert!(!has_letters(CONSUMER, 64));
        assert!(!has_letters(GPIO, 64));
    }

    #[test]
    fn every_letter_is_needed() {
        for &k in &LETTER_KEYS {
            let mut word: u64 = 0;
            for &l in &LETTER_KEYS {
                if l != k {
                    word |= 1 << l;
                }
            }
            assert!(!has_letters(&format!("{word:x}"), 64), "missing {k}");
            word |= 1 << k;
            assert!(has_letters(&format!("{word:x}"), 64));
        }
    }

    #[test]
    fn names() {
        let p = props(&[("NAME", " \"A \\\"B\\\"\" ")]);
        assert_eq!(name(&p), "A \\\"B\\");
        assert_eq!(name(&Props::new()), "");
    }
}
