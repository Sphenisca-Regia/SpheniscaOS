// SPDX-License-Identifier: MPL-2.0
//! The two GVariant values oo7's PAM socket speaks, little-endian, written
//! from the GVariant serialisation spec (not from oo7's code):
//!
//! - request `(ysayay)`: operation, user name, old secret, new secret;
//! - reply `(bs)`: success, error message.
//!
//! A struct lays out its members in order (all four here align to 1). Every
//! variable-size member except the last gets a framing offset (where it
//! ends), and the offsets follow the members in reverse order. Their width
//! is the smallest of 1, 2, 4 or 8 bytes that can address the whole value,
//! offsets included. In `(bs)` the string is the last member, so there is no
//! offset: one byte for the boolean, then the string and its NUL.

use zeroize::Zeroizing;

/// `PamOperation::Unlock` in oo7 0.7.1.
pub const OP_UNLOCK: u8 = 0;
/// `PamOperation::ChangePassword` in oo7 0.7.1 (unused: the wrap never
/// changes the keyring's own secret).
pub const OP_CHANGE_PASSWORD: u8 = 1;

#[derive(Debug, PartialEq, Eq)]
pub enum Error {
    /// A user name with a NUL byte cannot be a GVariant string.
    NulInString,
    /// The reply is not a `(bs)` value.
    BadReply(&'static str),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::NulInString => f.write_str("user name contains a NUL byte"),
            Error::BadReply(why) => write!(f, "malformed reply from the keyring daemon: {why}"),
        }
    }
}

impl std::error::Error for Error {}

/// Width of the framing offsets for a body of `body` bytes with `count`
/// offsets.
fn offset_width(body: usize, count: usize) -> usize {
    for width in [1usize, 2, 4] {
        let max = (1u64 << (8 * width)) - 1;
        if (body + count * width) as u64 <= max {
            return width;
        }
    }
    8
}

fn push_offset(out: &mut Vec<u8>, value: usize, width: usize) {
    let bytes = (value as u64).to_le_bytes();
    out.extend_from_slice(&bytes[..width]);
}

/// Serialise a `(ysayay)` request. The result holds the secrets, so it is
/// wiped when dropped.
pub fn encode_request(
    op: u8,
    user: &str,
    old: &[u8],
    new: &[u8],
) -> Result<Zeroizing<Vec<u8>>, Error> {
    if user.as_bytes().contains(&0) {
        return Err(Error::NulInString);
    }
    let body = 1 + user.len() + 1 + old.len() + new.len();
    let width = offset_width(body, 2);
    let mut out = Zeroizing::new(Vec::with_capacity(body + 2 * width));
    out.push(op);
    out.extend_from_slice(user.as_bytes());
    out.push(0);
    let end_user = out.len();
    out.extend_from_slice(old);
    let end_old = out.len();
    out.extend_from_slice(new);
    // Reverse order: the last offset written belongs to the first member.
    push_offset(&mut out, end_old, width);
    push_offset(&mut out, end_user, width);
    Ok(out)
}

/// Add the 4-byte little-endian length prefix the socket expects.
pub fn frame(body: &[u8]) -> Zeroizing<Vec<u8>> {
    let mut out = Zeroizing::new(Vec::with_capacity(4 + body.len()));
    out.extend_from_slice(&(body.len() as u32).to_le_bytes());
    out.extend_from_slice(body);
    out
}

/// Parse a `(bs)` reply body (without its length prefix).
pub fn decode_reply(bytes: &[u8]) -> Result<(bool, String), Error> {
    let (&flag, rest) = bytes.split_first().ok_or(Error::BadReply("empty"))?;
    let success = match flag {
        0 => false,
        1 => true,
        _ => return Err(Error::BadReply("boolean is not 0 or 1")),
    };
    let (&nul, text) = rest.split_last().ok_or(Error::BadReply("no string"))?;
    if nul != 0 {
        return Err(Error::BadReply("string is not NUL-terminated"));
    }
    if text.contains(&0) {
        return Err(Error::BadReply("NUL inside the string"));
    }
    Ok((success, String::from_utf8_lossy(text).into_owned()))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hex(bytes: &[u8]) -> String {
        bytes.iter().map(|b| format!("{b:02x}")).collect()
    }

    // Golden values from GLib's own serialiser on a little-endian x86_64
    // host (python3-gi):
    //   GLib.Variant('(ysayay)', ...).get_data_as_bytes()
    #[test]
    fn request_with_one_byte_offsets_matches_glib() {
        let got = encode_request(0, "u", b"ab", b"cde").unwrap();
        assert_eq!(hex(&got), "00750061626364650503");
    }

    #[test]
    fn unlock_request_with_a_hex_size_secret_matches_glib() {
        let secret: Vec<u8> = (0u8..64).collect();
        let got = encode_request(OP_UNLOCK, "phone", b"", &secret).unwrap();
        let mut want = String::from("0070686f6e6500");
        want.push_str(&hex(&secret));
        want.push_str("0707");
        assert_eq!(hex(&got), want);
    }

    #[test]
    fn empty_request_matches_glib() {
        let got = encode_request(0, "", b"", b"").unwrap();
        assert_eq!(hex(&got), "00000202");
    }

    #[test]
    fn request_with_two_byte_offsets_matches_glib() {
        // (1, 'user', 10 x 0x01, 300 x 0x02): 316 body bytes do not fit
        // one-byte offsets.
        let got = encode_request(OP_CHANGE_PASSWORD, "user", &[1; 10], &[2; 300]).unwrap();
        assert_eq!(got.len(), 320);
        assert_eq!(hex(&got[..20]), "0175736572000101010101010101010102020202");
        assert_eq!(hex(&got[got.len() - 8..]), "0202020210000600");
    }

    #[test]
    fn offset_width_boundaries() {
        assert_eq!(offset_width(253, 2), 1);
        assert_eq!(offset_width(254, 2), 2);
        assert_eq!(offset_width(65531, 2), 2);
        assert_eq!(offset_width(65532, 2), 4);
    }

    #[test]
    fn user_with_nul_is_refused() {
        assert_eq!(
            encode_request(0, "a\0b", b"", b"").unwrap_err(),
            Error::NulInString
        );
    }

    #[test]
    fn frame_prefixes_the_length() {
        assert_eq!(hex(&frame(&[9, 8, 7])), "03000000090807");
    }

    #[test]
    fn replies_match_glib() {
        // GLib.Variant('(bs)', (True, '')) and (False, 'bad').
        assert_eq!(decode_reply(&[1, 0]).unwrap(), (true, String::new()));
        assert_eq!(
            decode_reply(&[0, b'b', b'a', b'd', 0]).unwrap(),
            (false, "bad".to_string())
        );
    }

    #[test]
    fn malformed_replies_are_errors() {
        assert!(decode_reply(&[]).is_err());
        assert!(decode_reply(&[1]).is_err());
        assert!(decode_reply(&[2, 0]).is_err());
        assert!(decode_reply(&[1, b'x']).is_err());
        assert!(decode_reply(&[1, b'x', 0, b'y', 0]).is_err());
    }
}
