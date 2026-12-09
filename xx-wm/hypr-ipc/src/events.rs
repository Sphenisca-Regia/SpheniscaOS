// SPDX-License-Identifier: MPL-2.0
//! The event socket: one `NAME>>DATA` line per event (src/ipc/s2/Unix.cpp,
//! v0.57.2). Hyprland cuts DATA to 1024 bytes; addresses in events are
//! bare hex. There are no lock, unlock or screen-power events: those
//! states are read with a request.
use std::io::{self, BufRead, ErrorKind, Read};
use std::os::unix::net::UnixStream;
use std::time::Duration;

use crate::{Error, Instance};

/// Lines longer than this are dropped whole.
pub const LINE_LIMIT: usize = 64 * 1024;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Event {
    pub name: String,
    pub data: String,
}

impl Event {
    /// One line, with or without its newline. `None` for anything that is
    /// not `NAME>>DATA` with a plain name.
    pub fn parse(line: &str) -> Option<Self> {
        let line = line.strip_suffix('\n').unwrap_or(line);
        let line = line.strip_suffix('\r').unwrap_or(line);
        let (name, data) = line.split_once(">>")?;
        if name.is_empty()
            || name.len() > 64
            || !name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
        {
            return None;
        }
        Some(Self {
            name: name.to_owned(),
            data: data.to_owned(),
        })
    }

    /// Whether the event can change the window list, its titles, the
    /// focused window or the workspaces they are on.
    pub fn affects_windows(&self) -> bool {
        matches!(
            self.name.as_str(),
            "openwindow"
                | "closewindow"
                | "windowtitle"
                | "windowtitlev2"
                | "activewindow"
                | "activewindowv2"
                | "movewindow"
                | "movewindowv2"
                | "workspace"
                | "workspacev2"
                | "focusedmon"
                | "focusedmonv2"
                | "changefloatingmode"
                | "pin"
                | "fullscreen"
                | "minimized"
                | "moveintogroup"
                | "moveoutofgroup"
                | "monitoradded"
                | "monitoraddedv2"
                | "monitorremoved"
                | "monitorremovedv2"
                | "moveworkspace"
                | "moveworkspacev2"
                | "renameworkspace"
                | "changeworkspaceid"
                | "destroyworkspace"
                | "destroyworkspacev2"
                | "configreloaded"
        )
    }
}

/// Events read from a byte stream. Lines that do not parse are skipped,
/// as are lines over [`LINE_LIMIT`]; a partial last line is dropped.
pub struct Events<R> {
    reader: R,
    buf: Vec<u8>,
    skipping: bool,
}

impl<R: BufRead> Events<R> {
    pub fn new(reader: R) -> Self {
        Self {
            reader,
            buf: Vec::new(),
            skipping: false,
        }
    }
}

impl<R: BufRead> Iterator for Events<R> {
    type Item = io::Result<Event>;

    /// A read timeout comes back as an error item and keeps the part of a
    /// line read so far; the next call goes on from there.
    fn next(&mut self) -> Option<Self::Item> {
        loop {
            let room = LINE_LIMIT.saturating_sub(self.buf.len());
            match (&mut self.reader)
                .take(u64::try_from(room).unwrap_or(u64::MAX))
                .read_until(b'\n', &mut self.buf)
            {
                Ok(_) => {}
                Err(err) if err.kind() == ErrorKind::Interrupted => continue,
                Err(err) => return Some(Err(err)),
            }
            if self.buf.last() == Some(&b'\n') {
                let line = std::mem::take(&mut self.buf);
                if std::mem::replace(&mut self.skipping, false) {
                    continue;
                }
                if let Some(event) = Event::parse(&String::from_utf8_lossy(&line)) {
                    return Some(Ok(event));
                }
                continue;
            }
            if self.buf.len() >= LINE_LIMIT {
                self.buf.clear();
                self.skipping = true;
                continue;
            }
            // End of stream (nothing read, or a last line with no newline).
            self.buf.clear();
            return None;
        }
    }
}

/// Connect to the event socket (within `request::CONNECT_TIMEOUT`).
/// `read_timeout` bounds each wait for a line (`None`: wait for ever).
pub fn connect(
    inst: &Instance,
    read_timeout: Option<Duration>,
) -> Result<Events<io::BufReader<UnixStream>>, Error> {
    let stream = crate::request::connect(&inst.events(), crate::request::CONNECT_TIMEOUT)?;
    stream.set_read_timeout(read_timeout)?;
    Ok(Events::new(io::BufReader::new(stream)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ev(name: &str, data: &str) -> Event {
        Event {
            name: name.into(),
            data: data.into(),
        }
    }

    #[test]
    fn parses_lines() {
        assert_eq!(
            Event::parse("openwindow>>55d1,2,foot,~\n"),
            Some(ev("openwindow", "55d1,2,foot,~"))
        );
        assert_eq!(
            Event::parse("activewindow>>,"),
            Some(ev("activewindow", ","))
        );
        assert_eq!(
            Event::parse("windowtitlev2>>a1,x>>y\r\n"),
            Some(ev("windowtitlev2", "a1,x>>y"))
        );
        for bad in ["", "\n", ">>x", "no separator", "bad name>>x", "näme>>x"] {
            assert_eq!(Event::parse(bad), None, "{bad:?}");
        }
    }

    #[test]
    fn stream_skips_junk_overlong_and_partial_lines() {
        let mut input = Vec::new();
        input.extend_from_slice(b"workspace>>2\n");
        input.extend_from_slice(b"garbage\n\xff\xfe\n");
        input.extend(std::iter::repeat_n(b'a', LINE_LIMIT * 2 + 5));
        input.extend_from_slice(b">>x\n");
        input.extend_from_slice(b"closewindow>>a1\n");
        input.extend_from_slice(b"openwindow>>partial");
        let got: Vec<Event> = Events::new(&input[..]).map(|e| e.unwrap()).collect();
        assert_eq!(got, vec![ev("workspace", "2"), ev("closewindow", "a1")]);
    }

    #[test]
    fn which_events_refresh_the_list() {
        assert!(ev("openwindow", "").affects_windows());
        assert!(ev("activewindowv2", "").affects_windows());
        assert!(ev("configreloaded", "").affects_windows());
        assert!(!ev("openlayer", "osk").affects_windows());
        assert!(!ev("activelayout", "").affects_windows());
    }
}
