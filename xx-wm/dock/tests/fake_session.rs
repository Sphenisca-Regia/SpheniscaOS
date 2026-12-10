// SPDX-License-Identifier: MPL-2.0
//! End-to-end tests of the real `xx-dock` binary against a fake session:
//!
//! - a fake Hyprland: `$XDG_RUNTIME_DIR/hypr/<sig>/.socket2.sock` serving
//!   monitor events, and `hyprland.lock` naming this process;
//! - a fake `hyprctl` and `systemctl` first on `PATH`: this same test
//!   binary, picked by `argv[0]`, keeping state in a JSON file and logging
//!   every call;
//! - a fake sysfs and udev database for keyboards.
//!
//! Nothing here talks to a real compositor or systemd: the daemon runs with
//! a cleared environment, `PATH` holds only the fakes, and every path is in
//! a temporary directory.
//!
//! `harness = false`: `main` is either a fake program or the test runner.
use std::collections::BTreeSet;
use std::ffi::OsStr;
use std::fs;
use std::io::Write;
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitCode, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use xx_dock::control;
use xx_dock::inputs::fake::{self as fake_input, FakeInput};

const TARGET: &str = "xx-desk.target";
const KEY_BITMAP: &str = "1000000000007 ff800000000007ff febeffdff3cfffff fffffffffffffffe";

// ---------------------------------------------------------------- fakes

/// Holds `<fake dir>/lock` (a directory, created atomically) while alive.
struct Lock(PathBuf);

impl Lock {
    fn take(dir: &Path) -> Lock {
        let path = dir.join("lock");
        let start = Instant::now();
        while fs::create_dir(&path).is_err() {
            if start.elapsed() > Duration::from_secs(20) {
                panic!("fake state lock stuck: {}", path.display());
            }
            thread::sleep(Duration::from_millis(1));
        }
        Lock(path)
    }
}

impl Drop for Lock {
    fn drop(&mut self) {
        let _ = fs::remove_dir(&self.0);
    }
}

fn read_state(dir: &Path) -> Value {
    serde_json::from_str(&fs::read_to_string(dir.join("state.json")).unwrap()).unwrap()
}

fn write_state(dir: &Path, v: &Value) {
    let tmp = dir.join("state.json.tmp");
    fs::write(&tmp, serde_json::to_string_pretty(v).unwrap()).unwrap();
    fs::rename(tmp, dir.join("state.json")).unwrap();
}

fn log_call(dir: &Path, line: &str) {
    let mut f = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(dir.join("calls.log"))
        .unwrap();
    writeln!(f, "{line}").unwrap();
}

fn slow_point(dir: &Path, what: &str) {
    if fs::read_to_string(dir.join("slow")).is_ok_and(|s| s.trim() == what) {
        log_call(dir, &format!("SLOW {what}"));
        thread::sleep(Duration::from_secs(2));
    }
}

/// Parses `hl.dsp.workspace.move({workspace = N, monitor = "NAME"})`.
fn parse_move(expr: &str) -> Option<(i64, String)> {
    let inner = expr
        .strip_prefix("hl.dsp.workspace.move({")?
        .strip_suffix("})")?;
    let (ws, mon) = inner.split_once(", ")?;
    let id = ws.strip_prefix("workspace = ")?.parse().ok()?;
    let name = mon
        .strip_prefix("monitor = \"")?
        .strip_suffix('"')?
        .to_owned();
    Some((id, name))
}

fn fake_hyprctl(args: &[String]) -> ExitCode {
    let dir = PathBuf::from(std::env::var("XX_FAKE_DIR").unwrap());
    let sig = std::env::var("HYPRLAND_INSTANCE_SIGNATURE").unwrap_or_default();
    let joined = args.join(" ");
    let _lock = Lock::take(&dir);
    let mut st = read_state(&dir);
    if st["instance"].as_str() != Some(sig.as_str()) {
        log_call(
            &dir,
            &format!("REJECTED hyprctl {joined} (signature {sig:?})"),
        );
        println!("HYPRLAND_INSTANCE_SIGNATURE invalid");
        return ExitCode::from(1);
    }
    log_call(&dir, &format!("hyprctl {joined}"));
    let argv: Vec<&str> = args.iter().map(String::as_str).collect();
    match argv.as_slice() {
        ["-j", "monitors", "all"] => println!("{}", st["monitors"]),
        ["-j", "workspaces"] => println!("{}", st["workspaces"]),
        ["reload"] => {
            drop(_lock);
            slow_point(&dir, "reload");
            let _lock = Lock::take(&dir);
            let mut st = read_state(&dir);
            // What a reload makes Hyprland read: the profile link and the
            // mode file.
            let config_home = PathBuf::from(std::env::var("XDG_CONFIG_HOME").unwrap());
            let runtime = PathBuf::from(std::env::var("XDG_RUNTIME_DIR").unwrap());
            let profile = fs::read_link(config_home.join("hypr/xx/active"))
                .map(|p| p.to_string_lossy().into_owned())
                .unwrap_or_default();
            let mode = fs::read_to_string(runtime.join("xx-dock/mode"))
                .map(|m| m.trim().to_owned())
                .unwrap_or_else(|_| "handset".into());
            st["loaded"] = json!({"profile": profile, "mode": mode});
            write_state(&dir, &st);
            println!("ok");
        }
        ["dispatch", expr] => match parse_move(expr) {
            Some((id, name)) => {
                let mid = st["monitors"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .find(|m| m["name"] == name.as_str())
                    .map(|m| m["id"].clone());
                let Some(mid) = mid else {
                    println!("error: no monitor {name}");
                    return ExitCode::SUCCESS;
                };
                for w in st["workspaces"].as_array_mut().unwrap() {
                    if w["id"] == id {
                        w["monitor"] = json!(name);
                        w["monitorID"] = mid.clone();
                    }
                }
                write_state(&dir, &st);
                println!("ok");
            }
            None => println!("error: bad dispatch {expr}"),
        },
        _ => {
            println!("unknown request");
            return ExitCode::from(7);
        }
    }
    ExitCode::SUCCESS
}

fn fake_systemctl(args: &[String]) -> ExitCode {
    let dir = PathBuf::from(std::env::var("XX_FAKE_DIR").unwrap());
    let joined = args.join(" ");
    let argv: Vec<&str> = args.iter().map(String::as_str).collect();
    let ["--user", verb, unit] = argv.as_slice() else {
        log_call(&dir, &format!("REJECTED systemctl {joined}"));
        return ExitCode::from(1);
    };
    if *verb == "start" {
        slow_point(&dir, "start");
    }
    let _lock = Lock::take(&dir);
    log_call(&dir, &format!("systemctl {joined}"));
    let mut st = read_state(&dir);
    let mut units: BTreeSet<String> = serde_json::from_value(st["units"].clone()).unwrap();
    match *verb {
        "is-active" => {
            if units.contains(*unit) {
                println!("active");
                return ExitCode::SUCCESS;
            }
            println!("inactive");
            return ExitCode::from(3);
        }
        "start" => {
            units.insert((*unit).to_owned());
        }
        "stop" => {
            units.remove(*unit);
        }
        _ => return ExitCode::from(1),
    }
    st["units"] = json!(units);
    write_state(&dir, &st);
    ExitCode::SUCCESS
}

// ---------------------------------------------------------------- harness

/// The fake compositor's event socket.
struct Socket2 {
    dir: PathBuf,
    clients: Arc<Mutex<Vec<UnixStream>>>,
    stop: Arc<AtomicBool>,
    thread: Option<thread::JoinHandle<()>>,
}

impl Socket2 {
    fn serve(runtime: &Path, sig: &str) -> Socket2 {
        let dir = runtime.join("hypr").join(sig);
        fs::create_dir_all(&dir).unwrap();
        fs::write(
            dir.join("hyprland.lock"),
            format!("{}\nwayland-1\n", std::process::id()),
        )
        .unwrap();
        let listener = UnixListener::bind(dir.join(".socket2.sock")).unwrap();
        listener.set_nonblocking(true).unwrap();
        let clients = Arc::new(Mutex::new(Vec::new()));
        let stop = Arc::new(AtomicBool::new(false));
        let (c, s) = (clients.clone(), stop.clone());
        let thread = thread::spawn(move || {
            while !s.load(Ordering::Relaxed) {
                match listener.accept() {
                    Ok((stream, _)) => {
                        // Hyprland sends some noise too.
                        let mut stream = stream;
                        let _ = stream.write_all(b"activewindow>>kitty,~\n");
                        c.lock().unwrap().push(stream);
                    }
                    Err(_) => thread::sleep(Duration::from_millis(5)),
                }
            }
        });
        Socket2 {
            dir,
            clients,
            stop,
            thread: Some(thread),
        }
    }

    fn connected(&self) -> usize {
        self.clients.lock().unwrap().len()
    }

    fn emit(&self, line: &str) {
        let mut clients = self.clients.lock().unwrap();
        clients.retain_mut(|c| c.write_all(format!("{line}\n").as_bytes()).is_ok());
    }

    fn shut(mut self) {
        self.stop.store(true, Ordering::Relaxed);
        if let Some(t) = self.thread.take() {
            t.join().unwrap();
        }
        self.clients.lock().unwrap().clear();
        fs::remove_dir_all(&self.dir).unwrap();
    }
}

struct Session {
    root: PathBuf,
    runtime: PathBuf,
    config_home: PathBuf,
    fake: PathBuf,
    fakebin: PathBuf,
    sysfs: PathBuf,
    udev: PathBuf,
    profiles: PathBuf,
    socket: Option<Socket2>,
    restarts: u32,
    daemon: Option<Child>,
    debounce: Duration,
}

impl Session {
    fn new(tag: &str, debounce_ms: u64) -> Session {
        // Short names: the fake Hyprland's socket must fit a Unix socket
        // path (see check_socket_path_fits).
        let root = std::env::temp_dir().join(format!("xd-{tag}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let s = Session {
            runtime: root.join("run"),
            config_home: root.join("config"),
            fake: root.join("fake"),
            fakebin: root.join("bin"),
            sysfs: root.join("sys"),
            udev: root.join("udev"),
            profiles: root.join("profiles"),
            root,
            socket: None,
            restarts: 0,
            daemon: None,
            debounce: Duration::from_millis(debounce_ms),
        };
        s.check_socket_path_fits();
        for d in [
            &s.runtime,
            &s.config_home,
            &s.fake,
            &s.fakebin,
            &s.sysfs,
            &s.udev,
        ] {
            fs::create_dir_all(d).unwrap();
        }
        fs::set_permissions(&s.runtime, fs::Permissions::from_mode(0o700)).unwrap();
        for p in ["handset", "desk"] {
            fs::create_dir_all(s.profiles.join(p)).unwrap();
            fs::write(s.profiles.join(p).join("init.lua"), "-- fake profile\n").unwrap();
        }
        let me = std::env::current_exe().unwrap();
        for prog in ["hyprctl", "systemctl"] {
            std::os::unix::fs::symlink(&me, s.fakebin.join(prog)).unwrap();
        }
        let config = format!(
            "debounce_ms = {debounce_ms}\nresync_s = 0\nwatch_udev = false\n\
             profiles_root = \"{}\"\ncommand_timeout_ms = 10000\n\
             [paths]\nsysfs = \"{}\"\nudev_data = \"{}\"\n",
            s.profiles.display(),
            s.sysfs.display(),
            s.udev.display()
        );
        fs::create_dir_all(s.config_home.join("xx-dock")).unwrap();
        fs::write(s.config_home.join("xx-dock/config.toml"), config).unwrap();
        let sig = s.signature();
        write_state(
            &s.fake,
            &json!({
                "instance": sig,
                "monitors": [{
                    "id": 0, "name": "DSI-1", "description": "panel",
                    "activeWorkspace": {"id": 1, "name": "1"},
                    "focused": true, "disabled": false
                }],
                "workspaces": [
                    {"id": 1, "name": "1", "monitor": "DSI-1", "monitorID": 0, "windows": 2},
                    {"id": 2, "name": "2", "monitor": "DSI-1", "monitorID": 0, "windows": 1},
                    {"id": 3, "name": "3", "monitor": "DSI-1", "monitorID": 0, "windows": 0},
                    {"id": -98, "name": "special:scratch", "monitor": "DSI-1", "monitorID": 0, "windows": 1}
                ],
                "units": [],
                "loaded": {"profile": s.profiles.join("handset").to_string_lossy(), "mode": "handset"}
            }),
        );
        // The session script's link at login.
        fs::create_dir_all(s.config_home.join("hypr/xx")).unwrap();
        std::os::unix::fs::symlink(
            s.profiles.join("handset"),
            s.config_home.join("hypr/xx/active"),
        )
        .unwrap();
        let mut s = s;
        s.socket = Some(Socket2::serve(&s.runtime, &sig));
        s
    }

    /// Stop with a plain reason when `TMPDIR` is too deep for the fake
    /// Hyprland's socket, the longest path here: a Unix socket path holds
    /// at most 107 bytes (`sun_path` is 108 with the NUL), and the bind
    /// error alone does not say which directory to shorten.
    fn check_socket_path_fits(&self) {
        const SUN_PATH_MAX: usize = 107;
        let longest = self
            .runtime
            .join("hypr")
            .join(self.signature())
            .join(".socket2.sock");
        let len = longest.as_os_str().len();
        assert!(
            len <= SUN_PATH_MAX,
            "the fake Hyprland socket {} would be {len} bytes, over the \
             {SUN_PATH_MAX}-byte limit for a Unix socket path; run the tests \
             with TMPDIR set to a shorter directory (see the README's Checks)",
            longest.display()
        );
    }

    fn signature(&self) -> String {
        format!(
            "0f0e0d0c0b0a_{}_{}",
            1_700_000_000 + u64::from(self.restarts) * 100,
            self.restarts
        )
    }

    fn state(&self) -> Value {
        let _l = Lock::take(&self.fake);
        read_state(&self.fake)
    }

    fn edit(&self, f: impl FnOnce(&mut Value)) {
        let _l = Lock::take(&self.fake);
        let mut st = read_state(&self.fake);
        f(&mut st);
        write_state(&self.fake, &st);
    }

    fn calls(&self) -> Vec<String> {
        let _l = Lock::take(&self.fake);
        fs::read_to_string(self.fake.join("calls.log"))
            .unwrap_or_default()
            .lines()
            .map(str::to_owned)
            .collect()
    }

    fn start(&mut self) {
        let log = fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(self.root.join("daemon.log"))
            .unwrap();
        let child = Command::new(env!("CARGO_BIN_EXE_xx-dock"))
            .env_clear()
            .env("PATH", &self.fakebin)
            .env("HOME", &self.root)
            .env("XDG_RUNTIME_DIR", &self.runtime)
            .env("XDG_CONFIG_HOME", &self.config_home)
            .env("XX_FAKE_DIR", &self.fake)
            .env("XX_DOCK_DEBUG", "1")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(log)
            .spawn()
            .unwrap();
        self.daemon = Some(child);
        self.wait(
            "the daemon to connect to the event socket",
            Duration::from_secs(10),
            |s| s.socket.as_ref().is_some_and(|k| k.connected() > 0),
        );
    }

    fn kill(&mut self) {
        if let Some(mut c) = self.daemon.take() {
            let _ = c.kill();
            let _ = c.wait();
        }
    }

    fn daemon_log(&self) -> String {
        fs::read_to_string(self.root.join("daemon.log")).unwrap_or_default()
    }

    fn wait(&self, what: &str, limit: Duration, mut ok: impl FnMut(&Session) -> bool) {
        let start = Instant::now();
        while !ok(self) {
            if start.elapsed() > limit {
                panic!(
                    "timed out waiting for {what}\nstate: {:#}\ncalls (last 40): {:#?}\ndaemon log (tail):\n{}",
                    self.state(),
                    self.calls().iter().rev().take(40).rev().collect::<Vec<_>>(),
                    tail(&self.daemon_log(), 60)
                );
            }
            thread::sleep(Duration::from_millis(10));
        }
    }

    fn emit(&self, line: &str) {
        if let Some(s) = &self.socket {
            s.emit(line);
        }
    }

    fn plug(&self, name: &str) {
        let mut id = 0;
        self.edit(|st| {
            id = st["monitors"]
                .as_array()
                .unwrap()
                .iter()
                .filter_map(|m| m["id"].as_i64())
                .max()
                .unwrap_or(-1)
                + 1;
            let ws = 100 + id;
            st["monitors"].as_array_mut().unwrap().push(json!({
                "id": id, "name": name, "description": "external",
                "activeWorkspace": {"id": ws, "name": ws.to_string()},
                "focused": false, "disabled": false
            }));
            st["workspaces"].as_array_mut().unwrap().push(json!({
                "id": ws, "name": ws.to_string(), "monitor": name, "monitorID": id, "windows": 0
            }));
        });
        self.emit(&format!("monitoradded>>{name}"));
        self.emit(&format!("monitoraddedv2>>{id},{name},external"));
    }

    fn unplug(&self, name: &str) {
        let mut id = -1;
        self.edit(|st| {
            let mons = st["monitors"].as_array_mut().unwrap();
            if let Some(m) = mons.iter().find(|m| m["name"] == name) {
                id = m["id"].as_i64().unwrap();
            }
            mons.retain(|m| m["name"] != name);
            // Hyprland moves the workspaces of a removed monitor elsewhere;
            // here, to the panel. Empty ones go away.
            let wss = st["workspaces"].as_array_mut().unwrap();
            wss.retain(|w| w["monitor"] != name || w["windows"].as_i64() > Some(0));
            for w in wss.iter_mut() {
                if w["monitor"] == name {
                    w["monitor"] = json!("DSI-1");
                    w["monitorID"] = json!(0);
                }
            }
        });
        self.emit(&format!("monitorremoved>>{name}"));
        self.emit(&format!("monitorremovedv2>>{id},{name},external"));
    }

    fn add_keyboard(&self, n: u32) {
        self.add_input(n, "46d", "c31c", &format!("Fake USB Keyboard {n}"));
    }

    /// An input device with every letter key: a keyboard unless its ids or
    /// name are on an ignore list.
    fn add_input(&self, n: u32, vendor: &str, product: &str, name: &str) {
        let uevent =
            format!("PRODUCT=3/{vendor}/{product}/110\nNAME=\"{name}\"\nKEY={KEY_BITMAP}\n");
        fake_input::add(
            &self.sysfs,
            &self.udev,
            &FakeInput {
                n,
                devpath: format!(
                    "devices/pci0000:00/usb1/1-{n}/1-{n}:1.0/0003:{:0>4}:{:0>4}.000{n}/input/input{n}",
                    vendor.to_uppercase(),
                    product.to_uppercase()
                ),
                uevent: &uevent,
                udev: &[
                    ("ID_INPUT", "1"),
                    ("ID_INPUT_KEY", "1"),
                    ("ID_INPUT_KEYBOARD", "1"),
                    ("ID_BUS", "usb"),
                ],
            },
        )
        .unwrap();
        self.nudge();
    }

    fn remove_keyboard(&self, n: u32) {
        fake_input::remove(&self.sysfs, &self.udev, n).unwrap();
        self.nudge();
    }

    /// What a uevent does (the tests run with `watch_udev = false`).
    fn nudge(&self) {
        let reply = self.request("nudge");
        assert_eq!(reply, "ok");
    }

    fn request(&self, req: &str) -> String {
        control::request(
            &self.runtime.join("xx-dock/control"),
            req,
            Duration::from_secs(30),
        )
        .unwrap()
    }

    /// Restarts the fake Hyprland: new signature, new socket. Like the
    /// session script, it resets the link to handset first, and the new
    /// Hyprland loads that; the session's units went down with it.
    fn restart_hyprland(&mut self) {
        if let Some(s) = self.socket.take() {
            s.shut();
        }
        self.restarts += 1;
        let sig = self.signature();
        let link = self.config_home.join("hypr/xx/active");
        let tmp = self.config_home.join("hypr/xx/.active.tmp");
        std::os::unix::fs::symlink(self.profiles.join("handset"), &tmp).unwrap();
        fs::rename(&tmp, &link).unwrap();
        let mode = fs::read_to_string(self.runtime.join("xx-dock/mode"))
            .map(|m| m.trim().to_owned())
            .unwrap_or_else(|_| "handset".into());
        let handset = self.profiles.join("handset").to_string_lossy().into_owned();
        self.edit(|st| {
            st["instance"] = json!(sig);
            st["units"] = json!([]);
            st["loaded"] = json!({"profile": handset, "mode": mode});
        });
        self.socket = Some(Socket2::serve(&self.runtime, &sig));
    }

    fn expected(&self, monitors_external: usize, keyboards: usize) -> &'static str {
        if monitors_external > 0 {
            "desk"
        } else if keyboards > 0 {
            "keyboard"
        } else {
            "handset"
        }
    }

    /// Whether everything matches `mode`.
    fn converged(&self, mode: &str) -> Result<(), String> {
        let profile = if mode == "desk" { "desk" } else { "handset" };
        let want = self.profiles.join(profile);
        let link = fs::read_link(self.config_home.join("hypr/xx/active"))
            .map_err(|e| format!("link: {e}"))?;
        if link != want {
            return Err(format!("link {}", link.display()));
        }
        let file = fs::read_to_string(self.runtime.join("xx-dock/mode"))
            .map_err(|e| format!("mode file: {e}"))?;
        if file != format!("{mode}\n") {
            return Err(format!("mode file {file:?}"));
        }
        let st = self.state();
        let loaded = &st["loaded"];
        if loaded["profile"] != want.to_string_lossy().as_ref() || loaded["mode"] != mode {
            return Err(format!("loaded {loaded}"));
        }
        let up = st["units"].as_array().unwrap().iter().any(|u| u == TARGET);
        if up != (mode == "desk") {
            return Err(format!("{TARGET} active: {up}"));
        }
        let journal = fs::read_to_string(self.runtime.join("xx-dock/applied"))
            .map_err(|e| format!("journal: {e}"))?;
        let j: Value = serde_json::from_str(&journal).map_err(|e| format!("journal: {e}"))?;
        if j["done"] != true || j["mode"] != mode {
            return Err(format!("journal {j}"));
        }
        Ok(())
    }

    /// Waits until the session matches `mode` and then stays quiet (no
    /// helper calls) for three debounces.
    fn settle(&self, mode: &str) {
        let limit = Duration::from_secs(15);
        let start = Instant::now();
        loop {
            match self.converged(mode) {
                Ok(()) => {
                    let n = self.calls().len();
                    thread::sleep(self.debounce * 3);
                    if self.calls().len() == n && self.converged(mode).is_ok() {
                        return;
                    }
                }
                Err(why) if start.elapsed() > limit => {
                    panic!(
                        "stuck: wanted {mode}, {why}\nstate: {:#}\ncalls (last 40): {:#?}\ndaemon log (tail):\n{}",
                        self.state(),
                        self.calls().iter().rev().take(40).rev().collect::<Vec<_>>(),
                        tail(&self.daemon_log(), 60)
                    );
                }
                Err(_) => thread::sleep(Duration::from_millis(10)),
            }
        }
    }

    fn panel_windows(&self) -> Vec<i64> {
        self.state()["workspaces"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|w| {
                w["monitor"] == "DSI-1"
                    && w["windows"].as_i64() > Some(0)
                    && w["id"].as_i64() > Some(0)
            })
            .filter_map(|w| w["id"].as_i64())
            .collect()
    }
}

impl Drop for Session {
    fn drop(&mut self) {
        self.kill();
        if let Some(s) = self.socket.take() {
            s.shut();
        }
        if !thread::panicking() {
            let _ = fs::remove_dir_all(&self.root);
        }
    }
}

fn tail(text: &str, n: usize) -> String {
    let lines: Vec<&str> = text.lines().collect();
    lines[lines.len().saturating_sub(n)..].join("\n")
}

fn count(calls: &[String], prefix: &str) -> usize {
    calls.iter().filter(|c| c.starts_with(prefix)).count()
}

fn mutating(calls: &[String]) -> Vec<String> {
    calls
        .iter()
        .filter(|c| {
            c.starts_with("hyprctl reload")
                || c.starts_with("hyprctl dispatch")
                || c.starts_with("systemctl --user start")
                || c.starts_with("systemctl --user stop")
        })
        .cloned()
        .collect()
}

// ---------------------------------------------------------------- tests

fn dock_and_undock() {
    let mut s = Session::new("dock", 200);
    s.start();
    s.settle("handset");
    assert_eq!(
        count(&s.calls(), "hyprctl reload"),
        0,
        "nothing to change at start"
    );

    s.plug("HDMI-A-1");
    s.settle("desk");
    let calls = s.calls();
    assert_eq!(
        mutating(&calls),
        vec![
            "hyprctl reload".to_owned(),
            format!("systemctl --user start {TARGET}"),
            "hyprctl dispatch hl.dsp.workspace.move({workspace = 2, monitor = \"HDMI-A-1\"})"
                .to_owned(),
            "hyprctl dispatch hl.dsp.workspace.move({workspace = 1, monitor = \"HDMI-A-1\"})"
                .to_owned(),
        ],
        "focused workspace last; empty and special ones stay"
    );
    assert!(s.panel_windows().is_empty());
    let status: Value = serde_json::from_str(&s.request("status")).unwrap();
    assert_eq!(status["mode"], "desk");
    assert_eq!(status["docked_phone_screen"], "trackpad");
    assert_eq!(s.request("mode"), "desk");

    let n = s.calls().len();
    s.unplug("HDMI-A-1");
    s.settle("handset");
    let calls = s.calls()[n..].to_vec();
    assert_eq!(
        mutating(&calls),
        vec![
            format!("systemctl --user stop {TARGET}"),
            "hyprctl reload".to_owned()
        ]
    );
    assert!(
        calls.iter().all(|c| !c.starts_with("REJECTED")),
        "{calls:?}"
    );
}

fn keyboard_mode() {
    let mut s = Session::new("keyboard", 200);
    s.start();
    s.settle("handset");
    s.add_keyboard(7);
    s.settle("keyboard");
    assert_eq!(mutating(&s.calls()), vec!["hyprctl reload".to_owned()]);
    // A monitor wins over the keyboard.
    s.plug("DP-1");
    s.settle("desk");
    s.unplug("DP-1");
    s.settle("keyboard");
    s.remove_keyboard(7);
    s.settle("handset");
    assert_eq!(s.request("mode"), "handset");
}

/// A YubiKey's OTP interface looks like a full keyboard; the built-in list
/// keeps it from switching to keyboard mode, by id and by name. With
/// `ignore_security_keys = false` it counts again.
fn security_key() {
    let mut s = Session::new("seckey", 200);
    s.start();
    s.settle("handset");
    s.add_input(3, "1050", "407", "Yubico YubiKey OTP+FIDO+CCID");
    s.settle("handset");
    // Ids nobody lists: only the name catches it.
    s.add_input(4, "abcd", "1234", "Acme FIDO2 Security Key");
    s.settle("handset");
    assert!(mutating(&s.calls()).is_empty(), "{:?}", s.calls());
    // A real keyboard still counts with the keys plugged in.
    s.add_keyboard(5);
    s.settle("keyboard");
    s.remove_keyboard(5);
    s.settle("handset");
    // Built-in list off: the YubiKey is a keyboard again.
    s.kill();
    let path = s.config_home.join("xx-dock/config.toml");
    let text = fs::read_to_string(&path).unwrap();
    fs::write(&path, format!("ignore_security_keys = false\n{text}")).unwrap();
    s.start();
    s.settle("keyboard");
    s.remove_keyboard(3);
    s.remove_keyboard(4);
    s.settle("handset");
}

/// 50 cycles of random plugging, monitors and keyboards interleaved, each
/// a burst inside the debounce. After each one the session must match the
/// hardware, with exactly one reload per mode change and none otherwise.
fn soak() {
    let debounce = 300;
    let mut s = Session::new("soak", debounce);
    s.start();
    s.settle("handset");
    let monitors = ["HDMI-A-1", "DP-1"];
    let mut plugged = [false; 2];
    let mut keyboards = [false; 2];
    let mut mode = "handset";
    let mut seed: u64 = 0x5eed_d0c5;
    let mut rand = |n: u64| {
        seed = seed
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1_442_695_040_888_963_407);
        (seed >> 33) % n
    };
    let mut changes = 0;
    for cycle in 0..50 {
        let before = s.calls().len();
        let events = 1 + rand(6);
        for _ in 0..events {
            let which = rand(4) as usize;
            match which {
                0 | 1 => {
                    let i = which;
                    if plugged[i] {
                        s.unplug(monitors[i]);
                    } else {
                        s.plug(monitors[i]);
                    }
                    plugged[i] = !plugged[i];
                }
                _ => {
                    let i = which - 2;
                    let n = 20 + i as u32;
                    if keyboards[i] {
                        s.remove_keyboard(n);
                    } else {
                        s.add_keyboard(n);
                    }
                    keyboards[i] = !keyboards[i];
                }
            }
            // Flapping: the next event comes well inside the debounce.
            thread::sleep(Duration::from_millis(rand(40)));
        }
        let want = s.expected(
            plugged.iter().filter(|p| **p).count(),
            keyboards.iter().filter(|k| **k).count(),
        );
        s.settle(want);
        let calls = s.calls()[before..].to_vec();
        let what = format!("cycle {cycle}: {mode} -> {want}, calls {calls:#?}");
        assert!(calls.iter().all(|c| !c.starts_with("REJECTED")), "{what}");
        let reloads = count(&calls, "hyprctl reload");
        let starts = count(&calls, "systemctl --user start");
        let stops = count(&calls, "systemctl --user stop");
        let moves = count(&calls, "hyprctl dispatch");
        if want == mode {
            assert_eq!(mutating(&calls), Vec::<String>::new(), "{what}");
        } else {
            changes += 1;
            assert_eq!(reloads, 1, "{what}");
            assert_eq!(starts, usize::from(want == "desk"), "{what}");
            assert_eq!(stops, usize::from(mode == "desk"), "{what}");
            if want == "desk" {
                assert!(moves > 0, "{what}");
                assert!(s.panel_windows().is_empty(), "{what}");
            } else {
                assert_eq!(moves, 0, "{what}");
            }
        }
        mode = want;
    }
    assert!(changes >= 10, "the soak changed mode only {changes} times");
    // A forced reconcile on a settled session changes nothing.
    let n = s.calls().len();
    assert_eq!(s.request("reconcile"), format!("ok {mode}"));
    assert_eq!(mutating(&s.calls()[n..]), Vec::<String>::new());
    println!("  soak: 50 cycles, {changes} mode changes");
}

fn hyprland_restart() {
    let mut s = Session::new("restart", 200);
    s.start();
    s.plug("HDMI-A-1");
    s.settle("desk");
    s.restart_hyprland();
    s.wait("the daemon to reconnect", Duration::from_secs(15), |s| {
        s.socket.as_ref().is_some_and(|k| k.connected() > 0)
    });
    s.settle("desk");
    let calls = s.calls();
    assert!(
        calls.iter().all(|c| !c.starts_with("REJECTED")),
        "{calls:#?}"
    );
}

/// SIGKILL in the middle of a switch, at two points, then a new daemon.
fn crash_mid_switch() {
    let mut s = Session::new("crash", 200);
    s.start();
    s.settle("handset");
    for point in ["reload", "start"] {
        fs::write(s.fake.join("slow"), point).unwrap();
        s.plug("HDMI-A-1");
        s.wait("the slow call", Duration::from_secs(15), |s| {
            s.calls().iter().any(|c| c == &format!("SLOW {point}"))
        });
        s.kill();
        fs::remove_file(s.fake.join("slow")).unwrap();
        // The helper the daemon was waiting for still finishes.
        thread::sleep(Duration::from_millis(2500));
        let journal: Value =
            serde_json::from_str(&fs::read_to_string(s.runtime.join("xx-dock/applied")).unwrap())
                .unwrap();
        assert_eq!(journal["done"], false, "cut off at {point}: {journal}");
        // The stale control socket is still there; the new daemon replaces it.
        assert!(s.runtime.join("xx-dock/control").exists());
        s.start();
        s.settle("desk");
        assert!(s.panel_windows().is_empty(), "after a crash at {point}");
        s.unplug("HDMI-A-1");
        s.settle("handset");
    }
}

/// A second daemon refuses to start while the first runs.
fn single_instance() {
    let mut s = Session::new("single", 200);
    s.start();
    s.settle("handset");
    let out = Command::new(env!("CARGO_BIN_EXE_xx-dock"))
        .env_clear()
        .env("PATH", &s.fakebin)
        .env("HOME", &s.root)
        .env("XDG_RUNTIME_DIR", &s.runtime)
        .env("XDG_CONFIG_HOME", &s.config_home)
        .env("XX_FAKE_DIR", &s.fake)
        .output()
        .unwrap();
    assert!(!out.status.success());
    assert!(String::from_utf8_lossy(&out.stderr).contains("another xx-dock is running"));
    assert_eq!(s.request("mode"), "handset");
}

fn run_tests(filter: Option<&str>) -> ExitCode {
    // Never reach a real session from here.
    for var in ["HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY"] {
        assert!(
            std::env::var_os(var).is_none(),
            "{var} must be unset for these tests"
        );
    }
    let tests: [(&str, fn()); 7] = [
        ("dock_and_undock", dock_and_undock),
        ("keyboard_mode", keyboard_mode),
        ("security_key", security_key),
        ("single_instance", single_instance),
        ("hyprland_restart", hyprland_restart),
        ("crash_mid_switch", crash_mid_switch),
        ("soak", soak),
    ];
    let mut failed = Vec::new();
    let mut ran = 0;
    for (name, test) in tests {
        if filter.is_some_and(|f| !name.contains(f)) {
            continue;
        }
        ran += 1;
        let start = Instant::now();
        let ok = std::panic::catch_unwind(test).is_ok();
        println!(
            "test {name} ... {} ({:.1}s)",
            if ok { "ok" } else { "FAILED" },
            start.elapsed().as_secs_f64()
        );
        if !ok {
            failed.push(name);
        }
    }
    println!(
        "\ntest result: {}. {} passed; {} failed",
        if failed.is_empty() { "ok" } else { "FAILED" },
        ran - failed.len(),
        failed.len()
    );
    if failed.is_empty() {
        ExitCode::SUCCESS
    } else {
        ExitCode::FAILURE
    }
}

fn main() -> ExitCode {
    let mut args = std::env::args();
    let argv0 = args.next().unwrap_or_default();
    let rest: Vec<String> = args.collect();
    match Path::new(&argv0).file_name().and_then(OsStr::to_str) {
        Some("hyprctl") => fake_hyprctl(&rest),
        Some("systemctl") => fake_systemctl(&rest),
        _ => run_tests(
            rest.iter()
                .find(|a| !a.starts_with('-'))
                .map(String::as_str),
        ),
    }
}
