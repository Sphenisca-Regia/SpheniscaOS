// SPDX-License-Identifier: MPL-2.0
//! Just enough of the D-Bus wire protocol to call one method on the system
//! bus and read its reply: SASL `EXTERNAL`, `Hello`, one method call,
//! skip anything that is not our reply.
//!
//! Written here rather than pulled in as a dependency: the helper sends two
//! strings and reads back byte arrays, a number, a boolean and a string,
//! and every buffer that holds a PIN or a key must be wiped after use
//! ([`Zeroizing`]), which a general D-Bus library does not promise.
//!
//! Spec: <https://dbus.freedesktop.org/doc/dbus-specification.html>
//! (message format, marshalling, authentication). Messages we send are
//! little-endian; replies in either byte order are read.

use std::io::{self, Read, Write};
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use zeroize::Zeroizing;

/// The largest message we accept. The helper's replies are under 200 bytes.
pub const MAX_MESSAGE: usize = 64 * 1024;
const MAX_AUTH_LINE: usize = 512;

pub const METHOD_CALL: u8 = 1;
pub const METHOD_RETURN: u8 = 2;
pub const ERROR: u8 = 3;

const FIELD_PATH: u8 = 1;
const FIELD_INTERFACE: u8 = 2;
const FIELD_MEMBER: u8 = 3;
const FIELD_ERROR_NAME: u8 = 4;
const FIELD_REPLY_SERIAL: u8 = 5;
const FIELD_DESTINATION: u8 = 6;
const FIELD_SIGNATURE: u8 = 8;

const DEFAULT_SYSTEM_BUS: &str = "/run/dbus/system_bus_socket";

#[derive(Debug)]
pub enum Error {
    Io(io::Error),
    /// The peer broke the protocol (the reason never holds a secret).
    Protocol(&'static str),
    /// The bus or the service replied with this D-Bus error name.
    Remote(String),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Io(e) => write!(f, "{e}"),
            Error::Protocol(why) => write!(f, "D-Bus protocol error: {why}"),
            Error::Remote(name) => write!(f, "{name}"),
        }
    }
}

impl std::error::Error for Error {}

impl From<io::Error> for Error {
    fn from(e: io::Error) -> Error {
        Error::Io(e)
    }
}

fn pad(len: usize, align: usize) -> usize {
    (align - len % align) % align
}

/// Marshals into a buffer that is wiped on drop. Callers size it up front
/// ([`Writer::with_capacity`]) so it never reallocates and leaves no copy
/// of a PIN in freed memory.
pub struct Writer {
    buf: Zeroizing<Vec<u8>>,
}

impl Writer {
    pub fn with_capacity(capacity: usize) -> Writer {
        Writer {
            buf: Zeroizing::new(Vec::with_capacity(capacity)),
        }
    }

    pub fn len(&self) -> usize {
        self.buf.len()
    }

    pub fn is_empty(&self) -> bool {
        self.buf.is_empty()
    }

    pub fn align(&mut self, n: usize) {
        let p = pad(self.buf.len(), n);
        self.buf.extend(std::iter::repeat_n(0, p));
    }

    pub fn byte(&mut self, b: u8) {
        self.buf.push(b);
    }

    pub fn u32(&mut self, v: u32) {
        self.align(4);
        self.buf.extend_from_slice(&v.to_le_bytes());
    }

    /// `s` or `o`: u32 length, the bytes, a NUL.
    pub fn string(&mut self, s: &[u8]) {
        self.u32(s.len() as u32);
        self.buf.extend_from_slice(s);
        self.buf.push(0);
    }

    /// `g`: u8 length, the bytes, a NUL.
    pub fn signature(&mut self, s: &str) {
        self.buf.push(s.len() as u8);
        self.buf.extend_from_slice(s.as_bytes());
        self.buf.push(0);
    }

    /// `ay`.
    pub fn bytes(&mut self, b: &[u8]) {
        self.u32(b.len() as u32);
        self.buf.extend_from_slice(b);
    }

    pub fn boolean(&mut self, v: bool) {
        self.u32(u32::from(v));
    }

    fn raw(&mut self, b: &[u8]) {
        self.buf.extend_from_slice(b);
    }

    fn patch_u32(&mut self, at: usize, v: u32) {
        self.buf[at..at + 4].copy_from_slice(&v.to_le_bytes());
    }

    pub fn into_inner(self) -> Zeroizing<Vec<u8>> {
        self.buf
    }
}

/// Reads marshalled values; positions are relative to the message start, so
/// a body reader must start at an 8-aligned offset (bodies always do).
pub struct Reader<'a> {
    buf: &'a [u8],
    pos: usize,
    big: bool,
}

impl<'a> Reader<'a> {
    pub fn new(buf: &'a [u8], big_endian: bool) -> Reader<'a> {
        Reader {
            buf,
            pos: 0,
            big: big_endian,
        }
    }

    pub fn at_end(&self) -> bool {
        self.pos == self.buf.len()
    }

    fn take(&mut self, n: usize) -> Result<&'a [u8], Error> {
        let end = self
            .pos
            .checked_add(n)
            .filter(|&e| e <= self.buf.len())
            .ok_or(Error::Protocol("truncated message"))?;
        let out = &self.buf[self.pos..end];
        self.pos = end;
        Ok(out)
    }

    pub fn align(&mut self, n: usize) -> Result<(), Error> {
        let p = pad(self.pos, n);
        if self.take(p)?.iter().any(|&b| b != 0) {
            return Err(Error::Protocol("non-zero padding"));
        }
        Ok(())
    }

    pub fn byte(&mut self) -> Result<u8, Error> {
        Ok(self.take(1)?[0])
    }

    pub fn u32(&mut self) -> Result<u32, Error> {
        self.align(4)?;
        let b: [u8; 4] = self.take(4)?.try_into().expect("four bytes");
        Ok(if self.big {
            u32::from_be_bytes(b)
        } else {
            u32::from_le_bytes(b)
        })
    }

    fn nul(&mut self) -> Result<(), Error> {
        if self.byte()? != 0 {
            return Err(Error::Protocol("string without NUL"));
        }
        Ok(())
    }

    /// `s` or `o`, as UTF-8 without interior NULs.
    pub fn string(&mut self) -> Result<&'a str, Error> {
        let len = self.u32()? as usize;
        let raw = self.take(len)?;
        self.nul()?;
        if raw.contains(&0) {
            return Err(Error::Protocol("NUL inside a string"));
        }
        std::str::from_utf8(raw).map_err(|_| Error::Protocol("string is not UTF-8"))
    }

    pub fn signature(&mut self) -> Result<&'a str, Error> {
        let len = self.byte()? as usize;
        let raw = self.take(len)?;
        self.nul()?;
        std::str::from_utf8(raw).map_err(|_| Error::Protocol("bad signature"))
    }

    /// `ay`.
    pub fn bytes(&mut self) -> Result<&'a [u8], Error> {
        let len = self.u32()? as usize;
        self.take(len)
    }

    pub fn boolean(&mut self) -> Result<bool, Error> {
        match self.u32()? {
            0 => Ok(false),
            1 => Ok(true),
            _ => Err(Error::Protocol("bad boolean")),
        }
    }
}

/// One message as read off the wire.
pub struct Message {
    pub kind: u8,
    pub serial: u32,
    pub reply_serial: Option<u32>,
    pub path: Option<String>,
    pub interface: Option<String>,
    pub member: Option<String>,
    pub destination: Option<String>,
    pub error_name: Option<String>,
    pub signature: String,
    big: bool,
    /// The whole message, wiped on drop; the body starts at `body_start`.
    raw: Zeroizing<Vec<u8>>,
    body_start: usize,
}

impl Message {
    /// A reader over the body.
    pub fn body(&self) -> Reader<'_> {
        Reader::new(&self.raw[self.body_start..], self.big)
    }
}

/// A complete method call or reply, little-endian.
#[allow(clippy::too_many_arguments)]
pub fn encode(
    kind: u8,
    serial: u32,
    reply_serial: Option<u32>,
    destination: Option<&str>,
    path: Option<&str>,
    interface: Option<&str>,
    member: Option<&str>,
    error_name: Option<&str>,
    signature: &str,
    body: &[u8],
) -> Zeroizing<Vec<u8>> {
    let strings = [destination, path, interface, member, error_name]
        .iter()
        .map(|s| s.map_or(0, str::len) + 16)
        .sum::<usize>();
    let mut w = Writer::with_capacity(64 + strings + signature.len() + body.len());
    w.raw(&[b'l', kind, 0, 1]);
    w.u32(body.len() as u32);
    w.u32(serial);
    let len_at = w.len();
    w.u32(0);
    let start = w.len();
    let field = |w: &mut Writer, code: u8, ty: u8, value: &[u8]| {
        w.align(8);
        w.byte(code);
        w.raw(&[1, ty, 0]);
        match ty {
            b'g' => {
                w.byte(value.len() as u8);
                w.raw(value);
                w.byte(0);
            }
            b'u' => w.u32(u32::from_le_bytes(value.try_into().expect("u32"))),
            _ => w.string(value),
        }
    };
    if let Some(p) = path {
        field(&mut w, FIELD_PATH, b'o', p.as_bytes());
    }
    if let Some(i) = interface {
        field(&mut w, FIELD_INTERFACE, b's', i.as_bytes());
    }
    if let Some(m) = member {
        field(&mut w, FIELD_MEMBER, b's', m.as_bytes());
    }
    if let Some(e) = error_name {
        field(&mut w, FIELD_ERROR_NAME, b's', e.as_bytes());
    }
    if let Some(r) = reply_serial {
        field(&mut w, FIELD_REPLY_SERIAL, b'u', &r.to_le_bytes());
    }
    if let Some(d) = destination {
        field(&mut w, FIELD_DESTINATION, b's', d.as_bytes());
    }
    if !signature.is_empty() {
        field(&mut w, FIELD_SIGNATURE, b'g', signature.as_bytes());
    }
    let fields_len = (w.len() - start) as u32;
    w.patch_u32(len_at, fields_len);
    w.align(8);
    w.raw(body);
    w.into_inner()
}

fn remaining(deadline: Instant) -> io::Result<Duration> {
    let left = deadline.saturating_duration_since(Instant::now());
    if left.is_zero() {
        return Err(io::Error::new(
            io::ErrorKind::TimedOut,
            "D-Bus call timed out",
        ));
    }
    Ok(left)
}

/// Read one message. Its size is checked before anything is allocated.
pub fn read_message(stream: &mut UnixStream, deadline: Instant) -> Result<Message, Error> {
    let mut fixed = [0u8; 16];
    stream.set_read_timeout(Some(remaining(deadline)?))?;
    stream.read_exact(&mut fixed)?;
    let big = match fixed[0] {
        b'l' => false,
        b'B' => true,
        _ => return Err(Error::Protocol("unknown byte order")),
    };
    if fixed[3] != 1 {
        return Err(Error::Protocol("unknown protocol version"));
    }
    let num = |at: usize| {
        let b: [u8; 4] = fixed[at..at + 4].try_into().expect("four bytes");
        (if big {
            u32::from_be_bytes(b)
        } else {
            u32::from_le_bytes(b)
        }) as usize
    };
    let (body_len, fields_len) = (num(4), num(12));
    if body_len > MAX_MESSAGE || fields_len > MAX_MESSAGE {
        return Err(Error::Protocol("message too large"));
    }
    let body_start = 16 + fields_len + pad(16 + fields_len, 8);
    let total = body_start + body_len;
    if total > MAX_MESSAGE {
        return Err(Error::Protocol("message too large"));
    }
    let mut raw = Zeroizing::new(vec![0u8; total]);
    raw[..16].copy_from_slice(&fixed);
    let mut got = 16;
    while got < total {
        stream.set_read_timeout(Some(remaining(deadline)?))?;
        match stream.read(&mut raw[got..]) {
            Ok(0) => return Err(Error::Protocol("connection closed")),
            Ok(n) => got += n,
            Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
            Err(e) => return Err(e.into()),
        }
    }
    parse(raw, big, fields_len, body_start)
}

fn parse(
    raw: Zeroizing<Vec<u8>>,
    big: bool,
    fields_len: usize,
    body_start: usize,
) -> Result<Message, Error> {
    let mut msg = Message {
        kind: raw[1],
        serial: 0,
        reply_serial: None,
        path: None,
        interface: None,
        member: None,
        destination: None,
        error_name: None,
        signature: String::new(),
        big,
        raw: Zeroizing::new(Vec::new()),
        body_start,
    };
    {
        let mut r = Reader::new(&raw[..16 + fields_len], big);
        r.take(8)?;
        msg.serial = r.u32()?;
        r.u32()?;
        while !r.at_end() {
            r.align(8)?;
            let code = r.byte()?;
            let sig = r.signature()?;
            match (code, sig) {
                (FIELD_REPLY_SERIAL, "u") => msg.reply_serial = Some(r.u32()?),
                (FIELD_SIGNATURE, "g") => msg.signature = r.signature()?.to_owned(),
                (_, "s") | (_, "o") => {
                    let v = r.string()?.to_owned();
                    match code {
                        FIELD_PATH => msg.path = Some(v),
                        FIELD_INTERFACE => msg.interface = Some(v),
                        FIELD_MEMBER => msg.member = Some(v),
                        FIELD_ERROR_NAME => msg.error_name = Some(v),
                        FIELD_DESTINATION => msg.destination = Some(v),
                        _ => {}
                    }
                }
                (_, "u") => {
                    r.u32()?;
                }
                (_, "g") => {
                    r.signature()?;
                }
                _ => return Err(Error::Protocol("unknown header field type")),
            }
        }
    }
    // The padding between the fields and the body must be zero.
    if raw[16 + fields_len..body_start].iter().any(|&b| b != 0) {
        return Err(Error::Protocol("non-zero padding"));
    }
    msg.raw = raw;
    Ok(msg)
}

/// The system bus socket: the first `unix:path=` in
/// `DBUS_SYSTEM_BUS_ADDRESS`, else the well-known path.
pub fn system_bus_path() -> Option<PathBuf> {
    match std::env::var("DBUS_SYSTEM_BUS_ADDRESS") {
        Ok(addr) => unix_path(&addr),
        Err(_) => Some(PathBuf::from(DEFAULT_SYSTEM_BUS)),
    }
}

/// The socket path of the first `unix:path=…` address in `addr`, with the
/// spec's `%xx` escapes undone. Other transports are not supported.
pub fn unix_path(addr: &str) -> Option<PathBuf> {
    for one in addr.split(';') {
        let Some(rest) = one.strip_prefix("unix:") else {
            continue;
        };
        for kv in rest.split(',') {
            if let Some(value) = kv.strip_prefix("path=") {
                return unescape(value).map(|v| {
                    use std::os::unix::ffi::OsStringExt;
                    PathBuf::from(std::ffi::OsString::from_vec(v))
                });
            }
        }
    }
    None
}

fn unescape(value: &str) -> Option<Vec<u8>> {
    let mut out = Vec::with_capacity(value.len());
    let mut bytes = value.bytes();
    while let Some(b) = bytes.next() {
        if b == b'%' {
            let hi = (bytes.next()? as char).to_digit(16)?;
            let lo = (bytes.next()? as char).to_digit(16)?;
            out.push((hi * 16 + lo) as u8);
        } else {
            out.push(b);
        }
    }
    (!out.is_empty()).then_some(out)
}

/// A connection to a bus, authenticated and registered (`Hello`).
pub struct Conn {
    stream: UnixStream,
    serial: u32,
    timeout: Duration,
}

impl Conn {
    pub fn connect(path: &Path, timeout: Duration) -> Result<Conn, Error> {
        let deadline = Instant::now() + timeout;
        let mut stream = UnixStream::connect(path)?;
        stream.set_write_timeout(Some(timeout))?;
        let uid = rustix::process::getuid().as_raw().to_string();
        let mut auth = b"\0AUTH EXTERNAL ".to_vec();
        auth.extend(crate::hex::encode_string(uid.as_bytes()).bytes());
        auth.extend_from_slice(b"\r\n");
        stream.write_all(&auth)?;
        let line = read_line(&mut stream, deadline)?;
        if !line.starts_with(b"OK ") {
            return Err(Error::Protocol("the bus refused EXTERNAL authentication"));
        }
        stream.write_all(b"BEGIN\r\n")?;
        let mut conn = Conn {
            stream,
            serial: 0,
            timeout,
        };
        conn.call(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "Hello",
            "",
            &[],
        )?;
        Ok(conn)
    }

    /// Call a method and wait for its reply; signals and anything else that
    /// is not the reply are skipped. A D-Bus error reply is
    /// [`Error::Remote`] with the error's name.
    pub fn call(
        &mut self,
        destination: &str,
        path: &str,
        interface: &str,
        member: &str,
        signature: &str,
        body: &[u8],
    ) -> Result<Message, Error> {
        self.serial = self.serial.wrapping_add(1).max(1);
        let serial = self.serial;
        let msg = encode(
            METHOD_CALL,
            serial,
            None,
            Some(destination),
            Some(path),
            Some(interface),
            Some(member),
            None,
            signature,
            body,
        );
        self.stream.write_all(&msg)?;
        let deadline = Instant::now() + self.timeout;
        loop {
            let reply = read_message(&mut self.stream, deadline)?;
            if reply.reply_serial != Some(serial) {
                continue;
            }
            match reply.kind {
                METHOD_RETURN => return Ok(reply),
                ERROR => {
                    return Err(Error::Remote(
                        reply
                            .error_name
                            .unwrap_or_else(|| "unnamed D-Bus error".into()),
                    ))
                }
                _ => continue,
            }
        }
    }
}

fn read_line(stream: &mut UnixStream, deadline: Instant) -> Result<Vec<u8>, Error> {
    let mut line = Vec::new();
    let mut byte = [0u8; 1];
    while !line.ends_with(b"\r\n") {
        if line.len() > MAX_AUTH_LINE {
            return Err(Error::Protocol("authentication line too long"));
        }
        stream.set_read_timeout(Some(remaining(deadline)?))?;
        match stream.read(&mut byte) {
            Ok(0) => return Err(Error::Protocol("connection closed")),
            Ok(_) => line.push(byte[0]),
            Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
            Err(e) => return Err(e.into()),
        }
    }
    line.truncate(line.len() - 2);
    Ok(line)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn addresses() {
        assert_eq!(
            unix_path("unix:path=/run/dbus/system_bus_socket"),
            Some(PathBuf::from("/run/dbus/system_bus_socket"))
        );
        assert_eq!(
            unix_path("tcp:host=x;unix:guid=1,path=/tmp/a%20b"),
            Some(PathBuf::from("/tmp/a b"))
        );
        assert_eq!(unix_path("unix:abstract=/tmp/x"), None);
        assert_eq!(unix_path("unix:path=/tmp/%zz"), None);
        assert_eq!(unix_path(""), None);
    }

    /// The header layout of a method call, checked by hand against the
    /// spec's marshalling rules.
    #[test]
    fn method_call_layout() {
        let mut body = Writer::with_capacity(16);
        body.string(b"12");
        let msg = encode(
            METHOD_CALL,
            7,
            None,
            Some("a.b"),
            Some("/a"),
            Some("a.b"),
            Some("M"),
            None,
            "s",
            &body.into_inner(),
        );
        let mut expect: Vec<u8> = vec![b'l', 1, 0, 1, 7, 0, 0, 0, 7, 0, 0, 0];
        let fields: Vec<u8> = [
            &[1u8, 1, b'o', 0, 2, 0, 0, 0, b'/', b'a', 0, 0, 0, 0, 0, 0][..],
            &[2, 1, b's', 0, 3, 0, 0, 0, b'a', b'.', b'b', 0, 0, 0, 0, 0],
            &[3, 1, b's', 0, 1, 0, 0, 0, b'M', 0, 0, 0, 0, 0, 0, 0],
            &[6, 1, b's', 0, 3, 0, 0, 0, b'a', b'.', b'b', 0, 0, 0, 0, 0],
            &[8, 1, b'g', 0, 1, b's', 0],
        ]
        .concat();
        expect.extend((fields.len() as u32).to_le_bytes());
        expect.extend(&fields);
        expect.push(0); // pad the header from 87 to 88 bytes
        expect.extend([2, 0, 0, 0, b'1', b'2', 0]);
        assert_eq!(&msg[..], &expect[..]);
    }

    #[test]
    fn round_trip_through_the_parser() {
        let mut body = Writer::with_capacity(64);
        body.bytes(&[9; 32]);
        body.u32(30);
        body.boolean(true);
        body.string(b"abc");
        let raw = encode(
            METHOD_RETURN,
            3,
            Some(2),
            Some(":1.5"),
            None,
            None,
            None,
            None,
            "ayubs",
            &body.into_inner(),
        );
        let fields_len = u32::from_le_bytes(raw[12..16].try_into().unwrap()) as usize;
        let body_start = 16 + fields_len + pad(16 + fields_len, 8);
        let msg = parse(Zeroizing::new(raw.to_vec()), false, fields_len, body_start).unwrap();
        assert_eq!((msg.kind, msg.serial, msg.reply_serial), (2, 3, Some(2)));
        assert_eq!(msg.signature, "ayubs");
        assert_eq!(msg.destination.as_deref(), Some(":1.5"));
        let mut r = msg.body();
        assert_eq!(r.bytes().unwrap(), &[9; 32]);
        assert_eq!(r.u32().unwrap(), 30);
        assert!(r.boolean().unwrap());
        assert_eq!(r.string().unwrap(), "abc");
        assert!(r.at_end());
    }

    #[test]
    fn big_endian_values() {
        let data = [0, 0, 0, 2, b'h', b'i', 0];
        let mut r = Reader::new(&data, true);
        assert_eq!(r.string().unwrap(), "hi");
    }

    #[test]
    fn malformed_values_are_refused() {
        // Length past the end.
        assert!(Reader::new(&[9, 0, 0, 0, b'a', 0], false).string().is_err());
        // Missing NUL.
        assert!(Reader::new(&[1, 0, 0, 0, b'a', b'b'], false)
            .string()
            .is_err());
        // NUL inside.
        assert!(Reader::new(&[2, 0, 0, 0, b'a', 0, 0], false)
            .string()
            .is_err());
        // Non-zero padding.
        let mut r = Reader::new(&[1, 9, 9, 9, 1, 0, 0, 0], false);
        r.byte().unwrap();
        assert!(r.u32().is_err());
        assert!(Reader::new(&[2, 0, 0, 0], false).boolean().is_err());
    }
}
