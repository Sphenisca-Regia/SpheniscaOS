// SPDX-License-Identifier: MPL-2.0
//! The mode xx-dock publishes in `$XDG_RUNTIME_DIR/xx-dock/mode`: one word
//! (`handset`, `keyboard` or `desk`), or a JSON object with a string
//! `mode` field. Anything else, or no file, is handset. This is the same
//! reading as the handset profile's mode.lua.
use std::env;
use std::fmt;
use std::fs::File;
use std::io::Read;
use std::path::{Path, PathBuf};

/// The most of the file that is read.
pub const READ_LIMIT: u64 = 4096;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Handset,
    Keyboard,
    Desk,
}

impl Mode {
    pub fn as_str(&self) -> &'static str {
        match self {
            Mode::Handset => "handset",
            Mode::Keyboard => "keyboard",
            Mode::Desk => "desk",
        }
    }

    fn from_word(word: &str) -> Option<Self> {
        match word {
            "handset" => Some(Mode::Handset),
            "keyboard" => Some(Mode::Keyboard),
            "desk" => Some(Mode::Desk),
            _ => None,
        }
    }
}

impl fmt::Display for Mode {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// Lua's `%s`: space, \t, \n, \v, \f, \r.
fn is_lua_space(b: u8) -> bool {
    matches!(b, b' ' | b'\t' | b'\n' | 0x0b | 0x0c | b'\r')
}

/// The word of a whole-file `^%s*(%a+)%s*$`.
fn lone_word(text: &[u8]) -> Option<&[u8]> {
    let start = text.iter().position(|b| !is_lua_space(*b))?;
    let end = text.iter().rposition(|b| !is_lua_space(*b))?;
    let word = text.get(start..=end)?;
    word.iter().all(u8::is_ascii_alphabetic).then_some(word)
}

/// The word of the first `"mode"%s*:%s*"(%a+)"`.
fn json_word(text: &[u8]) -> Option<&[u8]> {
    const KEY: &[u8] = b"\"mode\"";
    let mut from = 0;
    while let Some(rest) = text.get(from..) {
        let at = rest.windows(KEY.len()).position(|w| w == KEY)?;
        from += at + 1;
        let mut i = from - 1 + KEY.len();
        let skip = |mut i: usize| {
            while text.get(i).is_some_and(|b| is_lua_space(*b)) {
                i += 1;
            }
            i
        };
        i = skip(i);
        if text.get(i) != Some(&b':') {
            continue;
        }
        i = skip(i + 1);
        if text.get(i) != Some(&b'"') {
            continue;
        }
        let start = i + 1;
        let mut end = start;
        while text.get(end).is_some_and(u8::is_ascii_alphabetic) {
            end += 1;
        }
        if end > start && text.get(end) == Some(&b'"') {
            return text.get(start..end);
        }
    }
    None
}

/// Read the file's contents.
pub fn parse(text: &[u8]) -> Mode {
    lone_word(text)
        .or_else(|| json_word(text))
        .and_then(|w| std::str::from_utf8(w).ok())
        .and_then(Mode::from_word)
        .unwrap_or(Mode::Handset)
}

/// `$XDG_RUNTIME_DIR/xx-dock/mode`, if the runtime directory is set.
pub fn path() -> Option<PathBuf> {
    env::var_os("XDG_RUNTIME_DIR")
        .filter(|r| !r.is_empty())
        .map(|r| PathBuf::from(r).join("xx-dock").join("mode"))
}

/// The mode in `file` (handset when it cannot be read).
pub fn read_from(file: &Path) -> Mode {
    let mut text = Vec::new();
    match File::open(file).and_then(|f| f.take(READ_LIMIT).read_to_end(&mut text)) {
        Ok(_) => parse(&text),
        Err(_) => Mode::Handset,
    }
}

/// The mode now.
pub fn read() -> Mode {
    path().map_or(Mode::Handset, |p| read_from(&p))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn words() {
        assert_eq!(parse(b"keyboard"), Mode::Keyboard);
        assert_eq!(parse(b"  desk\n"), Mode::Desk);
        assert_eq!(parse(b"handset\r\n"), Mode::Handset);
        assert_eq!(parse(b"KEYBOARD"), Mode::Handset);
        assert_eq!(parse(b"keyboard desk"), Mode::Handset);
        assert_eq!(parse(b"tablet"), Mode::Handset);
        assert_eq!(parse(b""), Mode::Handset);
        assert_eq!(parse(b"\x00\xff"), Mode::Handset);
    }

    #[test]
    fn json() {
        assert_eq!(
            parse(br#"{"mode": "keyboard", "since": 3}"#),
            Mode::Keyboard
        );
        assert_eq!(parse(b"{\"mode\"\t:\n\"desk\"}"), Mode::Desk);
        assert_eq!(parse(br#"{"x": "mode", "mode": "desk"}"#), Mode::Desk);
        assert_eq!(parse(br#"{"mode": 1, "y": {"mode": "desk"}}"#), Mode::Desk);
        assert_eq!(parse(br#"{"mode": "keyboard2"}"#), Mode::Handset);
        assert_eq!(parse(br#"{"mode": ""}"#), Mode::Handset);
        assert_eq!(parse(br#"{"mode": "#), Mode::Handset);
        assert_eq!(parse(br#""mode""#), Mode::Handset);
    }

    #[test]
    fn files() {
        let dir = std::env::temp_dir().join(format!("xx-hypr-mode-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("mode");
        assert_eq!(read_from(&file), Mode::Handset);
        std::fs::write(&file, "keyboard\n").unwrap();
        assert_eq!(read_from(&file), Mode::Keyboard);
        let mut long = vec![b' '; 5000];
        long.extend_from_slice(b"desk");
        std::fs::write(&file, long).unwrap();
        assert_eq!(read_from(&file), Mode::Handset);
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
