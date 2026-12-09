// SPDX-License-Identifier: MPL-2.0
//! Lowercase hex, for the wrap file and the secret handed to oo7.

use zeroize::Zeroizing;

const DIGITS: &[u8; 16] = b"0123456789abcdef";

/// Encode as lowercase hex. The result may hold a secret, so it is wiped
/// when dropped.
pub fn encode(bytes: &[u8]) -> Zeroizing<Vec<u8>> {
    let mut out = Zeroizing::new(Vec::with_capacity(bytes.len() * 2));
    for &b in bytes {
        out.push(DIGITS[usize::from(b >> 4)]);
        out.push(DIGITS[usize::from(b & 0x0f)]);
    }
    out
}

/// Encode as a lowercase hex `String` (for values that are not secret:
/// salts, nonces, ciphertext).
pub fn encode_string(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len() * 2);
    for &b in bytes {
        out.push(char::from(DIGITS[usize::from(b >> 4)]));
        out.push(char::from(DIGITS[usize::from(b & 0x0f)]));
    }
    out
}

fn nibble(c: u8) -> Option<u8> {
    match c {
        b'0'..=b'9' => Some(c - b'0'),
        b'a'..=b'f' => Some(c - b'a' + 10),
        _ => None,
    }
}

/// Decode lowercase hex; `None` for odd length or any other character.
pub fn decode(text: &str) -> Option<Vec<u8>> {
    let raw = text.as_bytes();
    if raw.len() % 2 != 0 {
        return None;
    }
    raw.chunks_exact(2)
        .map(|pair| Some(nibble(pair[0])? << 4 | nibble(pair[1])?))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trip() {
        let bytes: Vec<u8> = (0..=255).collect();
        let text = encode_string(&bytes);
        assert_eq!(&text[..8], "00010203");
        assert_eq!(&text[text.len() - 4..], "feff");
        assert_eq!(encode(&bytes).as_slice(), text.as_bytes());
        assert_eq!(decode(&text).unwrap(), bytes);
    }

    #[test]
    fn rejects_bad_text() {
        assert!(decode("abc").is_none());
        assert!(decode("0g").is_none());
        assert!(decode("AB").is_none());
        assert_eq!(decode("").unwrap(), Vec::<u8>::new());
    }
}
