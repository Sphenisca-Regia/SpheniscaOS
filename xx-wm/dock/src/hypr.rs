// SPDX-License-Identifier: MPL-2.0
//! Hyprland: finding the running instance, listening to its event socket and
//! asking it things through `hyprctl`.
//!
//! The event socket is read with the `xx-hypr-ipc` library (`hypr_ipc`), the
//! same reader the shell uses. Requests still go through `hyprctl`: the
//! end-to-end tests (`tests/fake_session.rs`) fake that program, and
//! `hyprctl` takes care of the instance's request socket.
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
use std::io;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::mpsc::Sender;
use std::thread;
use std::time::Duration;

use hypr_ipc::events::Event as HyprEvent;
use hypr_ipc::Instance;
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

/// Whether an event line is one of the monitor events, read the way
/// `hypr_ipc` reads event lines. Never panics, whatever the line.
pub fn is_monitor_event(line: &str) -> bool {
    HyprEvent::parse(line).is_some_and(|e| is_monitor(&e))
}

fn is_monitor(event: &HyprEvent) -> bool {
    MONITOR_EVENTS.contains(&event.name.as_str())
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
/// the environment xx-dock started with can be stale. (`hypr_ipc` takes the
/// instance from the environment only, so this search stays here.)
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
        // hypr_ipc's connect gives up after 5 s, so a stalled Hyprland
        // (full listen backlog) cannot hold this thread.
        let stream = find_instance(runtime, preferred).and_then(|sig| {
            let inst = Instance::at(runtime.join("hypr").join(&sig));
            match hypr_ipc::events::connect(&inst, None) {
                Ok(events) => Some((sig, events)),
                Err(e) => {
                    crate::debug!("cannot connect to {}: {e}", inst.events().display());
                    None
                }
            }
        });
        let Some((sig, events)) = stream else {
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
        // Lines over 64 KiB and lines that are not `NAME>>DATA` are
        // dropped by hypr_ipc; invalid UTF-8 is replaced.
        let mut closed = true;
        for item in events {
            match item {
                Ok(event) if is_monitor(&event) => {
                    let line = format!("{}>>{}", event.name, event.data);
                    crate::debug!("event {}", preview(&line));
                    if tx.send(wrap(Event::Monitor(line))).is_err() {
                        return;
                    }
                }
                Ok(_) => {}
                Err(e) => {
                    crate::warn!("Hyprland event socket: {e}");
                    closed = false;
                    break;
                }
            }
        }
        if closed {
            crate::info!("Hyprland event socket closed");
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
    fn monitor_events_from_a_stream() {
        // The listener's reading: hypr_ipc's event lines, monitor ones kept.
        let mut data: Vec<u8> = b"a>>1\nmonitoradded>>X\n".to_vec();
        data.extend_from_slice(&[0xff, 0xfe, b'>', b'>', b'\n']);
        data.extend(std::iter::repeat_n(b'z', hypr_ipc::events::LINE_LIMIT + 10));
        data.extend_from_slice(b"\nmonitorremoved>>Y\nlast>>1\nmonitoradded>>partial");
        let kept: Vec<String> = hypr_ipc::events::Events::new(&data[..])
            .map(|e| e.unwrap())
            .filter(is_monitor)
            .map(|e| format!("{}>>{}", e.name, e.data))
            .collect();
        // The over-long line and the partial last line are dropped whole.
        assert_eq!(kept, ["monitoradded>>X", "monitorremoved>>Y"]);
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
