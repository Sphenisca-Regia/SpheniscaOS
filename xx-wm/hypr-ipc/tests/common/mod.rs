// SPDX-License-Identifier: MPL-2.0
//! A fake Hyprland: `.socket.sock` and `.socket2.sock` in a temp dir,
//! answering like Hyprland 0.57 (one request per connection, answer, close;
//! events as `NAME>>DATA` lines). No real compositor is involved.
#![allow(dead_code)]

use std::collections::HashMap;
use std::io::{ErrorKind, Read, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Value};

static COUNTER: AtomicUsize = AtomicUsize::new(0);

#[derive(Default)]
pub struct State {
    pub clients: Vec<Value>,
    pub active: Option<String>,
    pub locked: bool,
    pub monitors: Vec<Value>,
    /// Answer to every `dispatch` (default `ok`).
    pub dispatch_reply: Option<String>,
    /// Exact request → raw answer, taking precedence.
    pub raw: HashMap<String, String>,
    /// Requests that get no answer at all (the connection is held open).
    pub silent: Vec<String>,
    pub requests: Vec<String>,
}

pub struct Fake {
    pub dir: PathBuf,
    pub state: Arc<Mutex<State>>,
    listeners: Arc<Mutex<Vec<UnixStream>>>,
    stop: Arc<AtomicBool>,
}

pub fn client(addr: &str, class: &str, title: &str, ws: i64) -> Value {
    json!({
        "address": addr, "mapped": true, "hidden": false, "class": class, "title": title,
        "workspace": {"id": ws, "name": ws.to_string()}, "monitor": 0,
        "floating": false, "pinned": false,
    })
}

fn temp_dir() -> PathBuf {
    let n = COUNTER.fetch_add(1, Ordering::Relaxed);
    let dir = PathBuf::from("/tmp").join(format!("xx-hypr-ipc-{}-{n}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

impl Fake {
    pub fn start() -> Self {
        let dir = temp_dir();
        let state = Arc::new(Mutex::new(State {
            monitors: vec![json!({"name": "DSI-1", "dpmsStatus": true, "disabled": false})],
            ..State::default()
        }));
        let listeners = Arc::new(Mutex::new(Vec::new()));
        let stop = Arc::new(AtomicBool::new(false));
        let fake = Self {
            dir,
            state,
            listeners,
            stop,
        };
        fake.serve_requests();
        fake.serve_events();
        fake
    }

    pub fn instance(&self) -> hypr_ipc::Instance {
        hypr_ipc::Instance::at(&self.dir)
    }

    pub fn with<T>(&self, f: impl FnOnce(&mut State) -> T) -> T {
        f(&mut self.state.lock().unwrap())
    }

    pub fn requests(&self) -> Vec<String> {
        self.with(|s| s.requests.clone())
    }

    pub fn dispatches(&self) -> Vec<String> {
        self.requests()
            .into_iter()
            .filter_map(|r| r.strip_prefix("dispatch ").map(str::to_owned))
            .collect()
    }

    /// Send raw bytes to every event listener.
    pub fn send_events(&self, bytes: &[u8]) {
        let mut list = self.listeners.lock().unwrap();
        list.retain_mut(|s| s.write_all(bytes).is_ok());
    }

    pub fn event_listeners(&self) -> usize {
        self.listeners.lock().unwrap().len()
    }

    pub fn wait_for_listener(&self) {
        wait_until(Duration::from_secs(5), || self.event_listeners() > 0);
    }

    /// Close every event connection (Hyprland restarting the stream).
    pub fn drop_event_listeners(&self) {
        for s in self.listeners.lock().unwrap().drain(..) {
            let _ = s.shutdown(std::net::Shutdown::Both);
        }
    }

    /// Stop answering requests: the request socket goes away.
    pub fn remove_request_socket(&self) {
        let _ = std::fs::remove_file(self.dir.join(".socket.sock"));
    }

    fn serve_requests(&self) {
        let listener = UnixListener::bind(self.dir.join(".socket.sock")).unwrap();
        listener.set_nonblocking(true).unwrap();
        let state = Arc::clone(&self.state);
        let stop = Arc::clone(&self.stop);
        thread::spawn(move || {
            let mut held = Vec::new();
            while !stop.load(Ordering::Relaxed) {
                match listener.accept() {
                    Ok((mut stream, _)) => {
                        stream.set_nonblocking(false).unwrap();
                        stream
                            .set_read_timeout(Some(Duration::from_secs(2)))
                            .unwrap();
                        let mut buf = [0u8; 8192];
                        let n = stream.read(&mut buf).unwrap_or(0);
                        let req = String::from_utf8_lossy(&buf[..n]).into_owned();
                        let reply = answer(&state, &req);
                        match reply {
                            Some(text) => {
                                let _ = stream.write_all(text.as_bytes());
                            }
                            None => held.push(stream),
                        }
                    }
                    Err(e) if e.kind() == ErrorKind::WouldBlock => {
                        thread::sleep(Duration::from_millis(2))
                    }
                    Err(_) => return,
                }
            }
        });
    }

    fn serve_events(&self) {
        let listener = UnixListener::bind(self.dir.join(".socket2.sock")).unwrap();
        listener.set_nonblocking(true).unwrap();
        let listeners = Arc::clone(&self.listeners);
        let stop = Arc::clone(&self.stop);
        thread::spawn(move || {
            while !stop.load(Ordering::Relaxed) {
                match listener.accept() {
                    Ok((stream, _)) => {
                        stream.set_nonblocking(false).unwrap();
                        listeners.lock().unwrap().push(stream);
                    }
                    Err(e) if e.kind() == ErrorKind::WouldBlock => {
                        thread::sleep(Duration::from_millis(2))
                    }
                    Err(_) => return,
                }
            }
        });
    }
}

fn answer(state: &Mutex<State>, req: &str) -> Option<String> {
    let mut s = state.lock().unwrap();
    s.requests.push(req.to_owned());
    if s.silent.iter().any(|r| r == req) {
        return None;
    }
    if let Some(raw) = s.raw.get(req) {
        return Some(raw.clone());
    }
    Some(match req {
        "j/clients" => {
            // Hyprland's own layout: one object per line, trailing comma
            // removed, in brackets.
            let items: Vec<String> = s.clients.iter().map(|c| c.to_string()).collect();
            format!("[{}]", items.join(",\n"))
        }
        "j/activewindow" => match &s.active {
            Some(addr) => s
                .clients
                .iter()
                .find(|c| c["address"] == addr.as_str())
                .map(|c| c.to_string())
                .unwrap_or_else(|| "{}".into()),
            None => "{}".into(),
        },
        "j/locked" => format!("\n{{\n    \"locked\": {}\n}}\n", s.locked),
        "j/monitors all" => Value::Array(s.monitors.clone()).to_string(),
        r if r.starts_with("dispatch ") => s.dispatch_reply.clone().unwrap_or_else(|| "ok".into()),
        _ => "unknown request".into(),
    })
}

impl Drop for Fake {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
        self.drop_event_listeners();
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

pub fn wait_until(timeout: Duration, mut f: impl FnMut() -> bool) {
    let deadline = Instant::now() + timeout;
    while !f() {
        assert!(Instant::now() < deadline, "timed out waiting");
        thread::sleep(Duration::from_millis(5));
    }
}
