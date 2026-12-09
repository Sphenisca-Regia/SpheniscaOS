// SPDX-License-Identifier: MPL-2.0
//! Hyprland: finding the running instance, listening to its event socket and
//! asking it things through `hyprctl`.
//!
//! Checked against Hyprland v0.57.2 (11cbc6c):
//!
//! * the instance dir is `$XDG_RUNTIME_DIR/hypr/<signature>/`, with
//!   `.socket.sock` (requests, `src/ipc/s1/Unix.cpp`), `.socket2.sock`
//!   (events, `src/ipc/s2/Unix.cpp`) and `hyprland.lock` (`<pid>\n<wayland
//!   socket>\n`, `CCompositor::createLockFile`); signatures look like
//!   `<hash>_<unix time>_<random>` (`hyprctl/src/main.cpp` `parseInstance`);
//! * events are lines `NAME>>DATA`; the monitor ones are `monitoradded>>NAME`,
//!   `monitoraddedv2>>ID,NAME,DESC`, `monitorremoved>>NAME` and
//!   `monitorremovedv2>>ID,NAME,DESC` (`src/output/Monitor.cpp`);
//! * `hyprctl` joins its arguments with spaces, takes the instance from
//!   `HYPRLAND_INSTANCE_SIGNATURE`, and exits 0 unless the reply starts with
//!   `error`, so success is read from the reply text;
//! * under a Lua config `dispatch X` evaluates `return hl.dispatch(X)`
//!   (`src/ipc/s1/Commands.cpp` `dispatchRequest`); moving a workspace is
//!   `hl.dsp.workspace.move({workspace = ..., monitor = ...})`
//!   (`src/config/lua/bindings/LuaBindingsDispatchers.cpp` `hlWorkspaceMove`).
use std::io::{self, Read};
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::mpsc::Sender;
use std::thread;
use std::time::Duration;

use serde_json::Value;

use crate::error::{preview, Error};
use crate::mode::Output;
use crate::process;
use crate::system::{Compositor, Workspace};

/// The four events that mean the set of outputs changed.
pub const MONITOR_EVENTS: [&str; 4] = [
    "monitoradded",
    "monitoraddedv2",
    "monitorremoved",
    "monitorremovedv2",
];

/// The longest event line kept; longer ones (window titles can be long) are
/// dropped whole.
pub const MAX_LINE: usize = 64 << 10;

/// Whether an event line is one of the monitor events. Never panics,
/// whatever the line.
pub fn is_monitor_event(line: &str) -> bool {
    line.split_once(">>")
        .is_some_and(|(name, _)| MONITOR_EVENTS.contains(&name))
}

/// A signature safe to put in a path.
pub fn valid_signature(sig: &str) -> bool {
    !sig.is_empty()
        && sig.len() <= 255
        && sig != "."
        && sig != ".."
        && !sig.contains('/')
        && !sig.contains('\0')
}

/// The unix time in a signature, used to pick the newest instance.
fn signature_time(sig: &str) -> u64 {
    let mut parts = sig.split('_');
    parts.next();
    parts.next().and_then(|t| t.parse().ok()).unwrap_or(0)
}

/// The pid in a live instance's `hyprland.lock`, if the process exists.
fn live_pid(dir: &Path) -> Option<u32> {
    let text = std::fs::read_to_string(dir.join("hyprland.lock")).ok()?;
    let pid: u32 = text.lines().next()?.trim().parse().ok()?;
    Path::new("/proc")
        .join(pid.to_string())
        .exists()
        .then_some(pid)
}

/// The running Hyprland instance: `preferred` (from
/// `HYPRLAND_INSTANCE_SIGNATURE`) when it is alive, else the newest live
/// instance under `runtime/hypr`. Hyprland restarts get a new signature, so
/// the environment xx-dock started with can be stale.
pub fn find_instance(runtime: &Path, preferred: Option<&str>) -> Option<String> {
    let root = runtime.join("hypr");
    if let Some(sig) = preferred.filter(|s| valid_signature(s)) {
        if live_pid(&root.join(sig)).is_some() {
            return Some(sig.to_owned());
        }
    }
    let mut best: Option<(u64, String)> = None;
    for entry in std::fs::read_dir(&root).ok()?.flatten() {
        let Ok(sig) = entry.file_name().into_string() else {
            continue;
        };
        if !valid_signature(&sig) || live_pid(&entry.path()).is_none() {
            continue;
        }
        let key = (signature_time(&sig), sig);
        if best.as_ref().is_none_or(|b| key > *b) {
            best = Some(key);
        }
    }
    best.map(|(_, sig)| sig)
}

/// Splits a byte stream into lines, dropping lines over `max` bytes and
/// replacing invalid UTF-8.
pub struct LineReader<R> {
    inner: R,
    buf: Vec<u8>,
    max: usize,
    skipping: bool,
}

impl<R: Read> LineReader<R> {
    pub fn new(inner: R, max: usize) -> Self {
        Self {
            inner,
            buf: Vec::new(),
            max,
            skipping: false,
        }
    }

    /// The next line without its newline. `Ok(None)` at end of stream.
    pub fn next_line(&mut self) -> io::Result<Option<String>> {
        let mut chunk = [0u8; 4096];
        loop {
            if let Some(pos) = self.buf.iter().position(|&b| b == b'\n') {
                let rest = self.buf.split_off(pos + 1);
                let mut line = std::mem::replace(&mut self.buf, rest);
                line.pop();
                // The tail of a line already over the limit, or a whole
                // over-long line that arrived in one read.
                if self.skipping || line.len() > self.max {
                    self.skipping = false;
                    continue;
                }
                return Ok(Some(String::from_utf8_lossy(&line).into_owned()));
            }
            if self.buf.len() > self.max {
                self.buf.clear();
                self.skipping = true;
            }
            let n = match self.inner.read(&mut chunk) {
                Ok(n) => n,
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) => return Err(e),
            };
            if n == 0 {
                return Ok(None);
            }
            self.buf.extend_from_slice(chunk.get(..n).unwrap_or(&[]));
        }
    }
}

/// What the event listener reports.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Event {
    /// Connected to an instance's event socket (at start, or after a
    /// Hyprland restart).
    Connected(String),
    /// A monitor came or went (the raw line).
    Monitor(String),
    /// The event socket closed.
    Disconnected,
}

/// Listens to the event socket on a thread, reconnecting with a backoff of
/// 0.5 s to 5 s whenever it closes. Stops when `tx` has no receiver.
pub fn spawn_listener<F>(
    runtime: PathBuf,
    preferred: Option<String>,
    tx: Sender<F>,
    wrap: fn(Event) -> F,
) -> io::Result<thread::JoinHandle<()>>
where
    F: Send + 'static,
{
    thread::Builder::new()
        .name("hypr-events".into())
        .spawn(move || listen(&runtime, preferred.as_deref(), &tx, wrap))
}

fn listen<F>(runtime: &Path, preferred: Option<&str>, tx: &Sender<F>, wrap: fn(Event) -> F) {
    const MIN: Duration = Duration::from_millis(500);
    const MAX: Duration = Duration::from_secs(5);
    let mut backoff = MIN;
    let mut said_waiting = false;
    loop {
        let stream = find_instance(runtime, preferred).and_then(|sig| {
            let path = runtime.join("hypr").join(&sig).join(".socket2.sock");
            match UnixStream::connect(&path) {
                Ok(s) => Some((sig, s)),
                Err(e) => {
                    crate::debug!("cannot connect to {}: {e}", path.display());
                    None
                }
            }
        });
        let Some((sig, stream)) = stream else {
            if !said_waiting {
                crate::info!("waiting for Hyprland");
                said_waiting = true;
            }
            thread::sleep(backoff);
            backoff = (backoff * 2).min(MAX);
            continue;
        };
        said_waiting = false;
        backoff = MIN;
        crate::info!("listening to Hyprland events ({sig})");
        if tx.send(wrap(Event::Connected(sig))).is_err() {
            return;
        }
        let mut lines = LineReader::new(stream, MAX_LINE);
        loop {
            match lines.next_line() {
                Ok(Some(line)) => {
                    if is_monitor_event(&line) {
                        crate::debug!("event {}", preview(&line));
                        if tx.send(wrap(Event::Monitor(line))).is_err() {
                            return;
                        }
                    }
                }
                Ok(None) => {
                    crate::info!("Hyprland event socket closed");
                    break;
                }
                Err(e) => {
                    crate::warn!("Hyprland event socket: {e}");
                    break;
                }
            }
        }
        if tx.send(wrap(Event::Disconnected)).is_err() {
            return;
        }
        thread::sleep(MIN);
    }
}

/// A Lua string literal for any text.
pub fn lua_string(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            c if c.is_ascii_control() => out.push_str(&format!("\\{:03}", u32::from(c))),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

/// The dispatch expression that moves workspace `id` to `monitor`.
pub fn move_expr(id: i64, monitor: &str) -> String {
    format!(
        "hl.dsp.workspace.move({{workspace = {id}, monitor = {}}})",
        lua_string(monitor)
    )
}

/// Reads `hyprctl -j monitors all`. Entries without a name are skipped.
pub fn parse_monitors(text: &str) -> Result<Vec<Output>, Error> {
    let v: Value = serde_json::from_str(text)
        .map_err(|e| Error::BadReply(format!("monitors: {e}: {}", preview(text))))?;
    let arr = v
        .as_array()
        .ok_or_else(|| Error::BadReply(format!("monitors: not a list: {}", preview(text))))?;
    Ok(arr
        .iter()
        .filter_map(|m| {
            let name = m.get("name")?.as_str()?;
            Some(Output {
                id: m.get("id").and_then(Value::as_i64).unwrap_or(-1),
                name: name.to_owned(),
                disabled: m.get("disabled").and_then(Value::as_bool).unwrap_or(false),
                active_workspace: m
                    .get("activeWorkspace")
                    .and_then(|w| w.get("id"))
                    .and_then(Value::as_i64),
                focused: m.get("focused").and_then(Value::as_bool).unwrap_or(false),
            })
        })
        .collect())
}

/// Reads `hyprctl -j workspaces`. Entries without an id are skipped.
pub fn parse_workspaces(text: &str) -> Result<Vec<Workspace>, Error> {
    let v: Value = serde_json::from_str(text)
        .map_err(|e| Error::BadReply(format!("workspaces: {e}: {}", preview(text))))?;
    let arr = v
        .as_array()
        .ok_or_else(|| Error::BadReply(format!("workspaces: not a list: {}", preview(text))))?;
    Ok(arr
        .iter()
        .filter_map(|w| {
            Some(Workspace {
                id: w.get("id")?.as_i64()?,
                name: w
                    .get("name")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_owned(),
                monitor: w
                    .get("monitor")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_owned(),
                windows: w.get("windows").and_then(Value::as_i64).unwrap_or(0),
            })
        })
        .collect())
}

/// [`Compositor`] through the `hyprctl` program.
pub struct Hyprctl {
    pub program: String,
    pub runtime: PathBuf,
    pub preferred: Option<String>,
    pub timeout: Duration,
    instance: Option<String>,
}

impl Hyprctl {
    pub fn new(
        program: String,
        runtime: PathBuf,
        preferred: Option<String>,
        timeout: Duration,
    ) -> Self {
        Self {
            program,
            runtime,
            preferred,
            timeout,
            instance: None,
        }
    }

    fn run(&mut self, args: &[&str]) -> Result<String, Error> {
        let sig = match &self.instance {
            Some(s) => s.clone(),
            None => self.instance()?,
        };
        let mut cmd = Command::new(&self.program);
        cmd.args(args).env("HYPRLAND_INSTANCE_SIGNATURE", &sig);
        let out = process::run(cmd, self.timeout)?;
        if !out.status.success() {
            return Err(Error::Command(format!(
                "hyprctl {}: {}",
                args.join(" "),
                out.describe()
            )));
        }
        Ok(out.stdout)
    }

    fn command(&mut self, args: &[&str]) -> Result<(), Error> {
        let reply = self.run(args)?;
        if reply.trim_start().starts_with("ok") {
            Ok(())
        } else {
            Err(Error::Command(format!(
                "hyprctl {}: {}",
                args.join(" "),
                preview(&reply)
            )))
        }
    }
}

impl Compositor for Hyprctl {
    fn instance(&mut self) -> Result<String, Error> {
        let found = find_instance(&self.runtime, self.preferred.as_deref());
        self.instance.clone_from(&found);
        found.ok_or_else(|| {
            Error::NoInstance(format!(
                "none alive under {}",
                self.runtime.join("hypr").display()
            ))
        })
    }

    fn monitors(&mut self) -> Result<Vec<Output>, Error> {
        parse_monitors(&self.run(&["-j", "monitors", "all"])?)
    }

    fn workspaces(&mut self) -> Result<Vec<Workspace>, Error> {
        parse_workspaces(&self.run(&["-j", "workspaces"])?)
    }

    fn reload(&mut self) -> Result<(), Error> {
        self.command(&["reload"])
    }

    fn move_workspace(&mut self, id: i64, monitor: &str) -> Result<(), Error> {
        let expr = move_expr(id, monitor);
        self.command(&["dispatch", &expr])
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn monitor_events() {
        assert!(is_monitor_event("monitoradded>>HDMI-A-1"));
        assert!(is_monitor_event("monitoraddedv2>>1,HDMI-A-1,Some Desc"));
        assert!(is_monitor_event("monitorremoved>>DP-1"));
        assert!(is_monitor_event("monitorremovedv2>>2,DP-1,x>>y"));
        assert!(is_monitor_event("monitoradded>>"));
        for junk in [
            "",
            ">>",
            "monitoradded",
            "workspace>>1",
            "activewindow>>kitty,monitoradded>>x",
            "MONITORADDED>>x",
            "\u{fffd}\u{0}>>",
            " monitoradded>>x",
        ] {
            assert!(!is_monitor_event(junk), "{junk:?}");
        }
    }

    #[test]
    fn line_reader() {
        let data: Vec<u8> = [
            &b"a>>1\nmonitoradded>>X\n"[..],
            &[0xff, 0xfe, b'>', b'>', b'\n'],
            &[b'z'; 200],
            b"\nlast>>1\npartial",
        ]
        .concat();
        let mut r = LineReader::new(&data[..], 64);
        assert_eq!(r.next_line().unwrap().as_deref(), Some("a>>1"));
        assert_eq!(r.next_line().unwrap().as_deref(), Some("monitoradded>>X"));
        assert_eq!(
            r.next_line().unwrap().as_deref(),
            Some("\u{fffd}\u{fffd}>>")
        );
        // The 200-byte line is dropped whole.
        assert_eq!(r.next_line().unwrap().as_deref(), Some("last>>1"));
        assert_eq!(r.next_line().unwrap(), None);
    }

    #[test]
    fn lua_strings() {
        assert_eq!(lua_string("HDMI-A-1"), "\"HDMI-A-1\"");
        assert_eq!(lua_string("a\"b\\c\nd\u{1}"), "\"a\\\"b\\\\c\\nd\\001\"");
        assert_eq!(
            move_expr(3, "DP-1"),
            "hl.dsp.workspace.move({workspace = 3, monitor = \"DP-1\"})"
        );
        assert_eq!(
            move_expr(2, "x\"}) os.exit() --"),
            "hl.dsp.workspace.move({workspace = 2, monitor = \"x\\\"}) os.exit() --\"})"
        );
    }

    #[test]
    fn monitors_json() {
        // The shape of `hyprctl -j monitors all` (fields trimmed).
        let text = r#"[
          {"id": 0, "name": "DSI-1", "description": "panel", "make": "", "model": "",
           "width": 1080, "height": 2424, "activeWorkspace": {"id": 3, "name": "3"},
           "specialWorkspace": {"id": 0, "name": ""}, "focused": true,
           "dpmsStatus": true, "disabled": false},
          {"id": 1, "name": "HDMI-A-1", "activeWorkspace": {"id": 7, "name": "7"},
           "focused": false, "disabled": true},
          {"id": 2},
          "junk"
        ]"#;
        let m = parse_monitors(text).unwrap();
        assert_eq!(m.len(), 2);
        assert_eq!(m[0].name, "DSI-1");
        assert_eq!(m[0].active_workspace, Some(3));
        assert!(m[0].focused);
        assert!(m[1].disabled);
        assert!(parse_monitors("{}").is_err());
        assert!(parse_monitors("not json").is_err());
        assert!(parse_monitors("[]").unwrap().is_empty());
    }

    #[test]
    fn workspaces_json() {
        let text = r#"[
          {"id": 1, "name": "1", "monitor": "DSI-1", "monitorID": 0, "windows": 2,
           "hasfullscreen": false, "lastwindow": "0x1", "lastwindowtitle": "t",
           "ispersistent": false},
          {"id": -98, "name": "special:magic", "monitor": "DSI-1", "windows": 1},
          {"name": "no id"}
        ]"#;
        let w = parse_workspaces(text).unwrap();
        assert_eq!(w.len(), 2);
        assert_eq!(w[0].windows, 2);
        assert_eq!(w[1].id, -98);
    }

    #[test]
    fn instances() {
        let root = std::env::temp_dir().join(format!("xx-dock-hypr-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let hypr = root.join("hypr");
        assert_eq!(find_instance(&root, None), None);
        let me = std::process::id();
        let mk = |sig: &str, pid: u32| {
            std::fs::create_dir_all(hypr.join(sig)).unwrap();
            std::fs::write(
                hypr.join(sig).join("hyprland.lock"),
                format!("{pid}\nwayland-1\n"),
            )
            .unwrap();
        };
        mk("aaa_100_1", me);
        mk("bbb_200_1", me);
        mk("ccc_300_1", u32::MAX - 1); // dead
        std::fs::create_dir_all(hypr.join("ddd_400_1")).unwrap(); // no lock
        assert_eq!(find_instance(&root, None).as_deref(), Some("bbb_200_1"));
        assert_eq!(
            find_instance(&root, Some("aaa_100_1")).as_deref(),
            Some("aaa_100_1")
        );
        assert_eq!(
            find_instance(&root, Some("ccc_300_1")).as_deref(),
            Some("bbb_200_1")
        );
        assert_eq!(
            find_instance(&root, Some("../x")).as_deref(),
            Some("bbb_200_1")
        );
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn signatures() {
        assert!(valid_signature("abc_123_456"));
        assert!(!valid_signature(""));
        assert!(!valid_signature(".."));
        assert!(!valid_signature("a/b"));
        assert_eq!(signature_time("abc_123_456"), 123);
        assert_eq!(signature_time("abc"), 0);
    }
}
