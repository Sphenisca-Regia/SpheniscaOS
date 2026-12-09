// SPDX-License-Identifier: MPL-2.0
//! `xx-hypr-ipc shell`: the shell's link, one JSON object per line.
//!
//! Out (stdout), each sent when it changes and once at the start:
//!
//! ```text
//! {"windows": [{"id": "0x…", "app_id": "…", "title": "…", "focused": true, …}]}
//! {"locked": false}
//! {"mode": "handset"}
//! {"connected": false}      Hyprland's request socket could not be reached
//! ```
//!
//! In (stdin), each answered with `{"reply": OP, "ok": true}` or
//! `{"reply": OP, "ok": false, "error": "…"}` (with `"seq"` copied when the
//! request has one):
//!
//! ```text
//! {"op": "activate", "id": "0x…"}
//! {"op": "close", "id": "0x…"}
//! {"op": "workspace", "id": 3}
//! {"op": "dpms", "action": "on" | "off" | "toggle", "monitor": "DSI-1"}
//! {"op": "refresh"}        send windows, locked and mode again
//! ```
//!
//! The window list follows Hyprland's events and is read again in full
//! every `resync`; the lock state and the mode file are read every `poll`
//! (Hyprland has no lock event). The helper ends when stdin closes; it then
//! waits a bounded time for its threads (`JOIN_TIMEOUT`) and leaves any that
//! are still blocked to end with the process.
use std::io::{BufRead, ErrorKind, Read, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};

use crate::control::{self, Power};
use crate::events;
use crate::mode::{self, Mode};
use crate::model::{Address, Window};
use crate::{Error, Instance};

/// The longest request line read.
pub const INPUT_LIMIT: usize = 64 * 1024;
/// How long `run` waits for each of its threads once the link ends.
pub const JOIN_TIMEOUT: Duration = Duration::from_secs(2);

#[derive(Debug, Clone)]
pub struct Options {
    /// How often the lock state and the mode file are read.
    pub poll: Duration,
    /// How often the window list is read even without events.
    pub resync: Duration,
    /// How long to wait for more events before reading the list.
    pub settle: Duration,
    /// How long the event thread waits before it checks whether to stop.
    pub tick: Duration,
    /// The xx-dock mode file (`None`: no mode is reported).
    pub mode_file: Option<PathBuf>,
}

impl Default for Options {
    fn default() -> Self {
        Self {
            poll: Duration::from_secs(1),
            resync: Duration::from_secs(10),
            settle: Duration::from_millis(15),
            tick: Duration::from_millis(250),
            mode_file: mode::path(),
        }
    }
}

enum Msg {
    Refresh,
    Line(String),
    Overlong,
    InputClosed,
}

/// Run the link until `input` closes.
pub fn run<R, W>(inst: Instance, input: R, output: W, opts: Options) -> Result<(), Error>
where
    R: BufRead + Send + 'static,
    W: Write,
{
    let (tx, rx) = mpsc::channel();
    let stop = Arc::new(AtomicBool::new(false));
    let input_worker = spawn_input(input, tx.clone())?;
    let events_worker = spawn_events(inst.clone(), tx, Arc::clone(&stop), opts.tick)?;
    let join_timeout = JOIN_TIMEOUT.max(opts.tick * 2);
    let mut link = Link::new(inst, output, opts);
    let result = link.serve(&rx);
    stop.store(true, Ordering::Relaxed);
    drop(rx);
    // The event thread sees `stop` within one tick. The input thread has
    // ended if stdin closed; if the link ended for another reason it may be
    // blocked on stdin, which no timeout can interrupt, and ends with the
    // process.
    events_worker.join_within(join_timeout);
    input_worker.join_within(join_timeout);
    result
}

/// A thread with a bounded join.
struct Worker {
    handle: thread::JoinHandle<()>,
    /// Disconnected when the thread's closure has returned.
    done: Receiver<()>,
}

impl Worker {
    fn spawn(name: &str, f: impl FnOnce() + Send + 'static) -> Result<Self, Error> {
        let (done_tx, done) = mpsc::channel::<()>();
        let handle = thread::Builder::new().name(name.into()).spawn(move || {
            let _done = done_tx;
            f();
        })?;
        Ok(Self { handle, done })
    }

    /// Join if the thread ends within `timeout`; true if it did.
    fn join_within(self, timeout: Duration) -> bool {
        match self.done.recv_timeout(timeout) {
            Err(RecvTimeoutError::Disconnected) | Ok(()) => self.handle.join().is_ok(),
            Err(RecvTimeoutError::Timeout) => false,
        }
    }
}

fn spawn_input<R: BufRead + Send + 'static>(
    mut input: R,
    tx: Sender<Msg>,
) -> Result<Worker, Error> {
    Worker::spawn("xx-hypr-ipc-in", move || {
        let mut buf = Vec::new();
        loop {
            buf.clear();
            let limit = u64::try_from(INPUT_LIMIT).unwrap_or(u64::MAX);
            match (&mut input).take(limit).read_until(b'\n', &mut buf) {
                Ok(0) => break,
                Ok(_) => {}
                Err(err) if err.kind() == ErrorKind::Interrupted => continue,
                Err(_) => break,
            }
            let msg = if buf.last() == Some(&b'\n') {
                Msg::Line(String::from_utf8_lossy(&buf).into_owned())
            } else if buf.len() >= INPUT_LIMIT {
                match skip_line(&mut input) {
                    Ok(true) => Msg::Overlong,
                    Ok(false) | Err(_) => break,
                }
            } else {
                Msg::Line(String::from_utf8_lossy(&buf).into_owned())
            };
            if tx.send(msg).is_err() {
                return;
            }
        }
        let _ = tx.send(Msg::InputClosed);
    })
}

/// Read and drop the rest of a line, a bounded chunk at a time. False at
/// the end of the input.
fn skip_line<R: BufRead>(input: &mut R) -> std::io::Result<bool> {
    let limit = u64::try_from(INPUT_LIMIT).unwrap_or(u64::MAX);
    let mut chunk = Vec::new();
    loop {
        chunk.clear();
        match input.by_ref().take(limit).read_until(b'\n', &mut chunk) {
            Ok(0) => return Ok(false),
            Ok(_) if chunk.last() == Some(&b'\n') => return Ok(true),
            Ok(_) => {}
            Err(err) if err.kind() == ErrorKind::Interrupted => {}
            Err(err) => return Err(err),
        }
    }
}

fn spawn_events(
    inst: Instance,
    tx: Sender<Msg>,
    stop: Arc<AtomicBool>,
    tick: Duration,
) -> Result<Worker, Error> {
    Worker::spawn("xx-hypr-ipc-events", move || {
        let mut backoff = Duration::from_millis(100);
        while !stop.load(Ordering::Relaxed) {
            if let Ok(stream) = events::connect(&inst, Some(tick)) {
                backoff = Duration::from_millis(100);
                // Things may have changed while the stream was down.
                if tx.send(Msg::Refresh).is_err() {
                    return;
                }
                for item in stream {
                    if stop.load(Ordering::Relaxed) {
                        return;
                    }
                    match item {
                        Ok(event) if event.affects_windows() => {
                            if tx.send(Msg::Refresh).is_err() {
                                return;
                            }
                        }
                        Ok(_) => {}
                        Err(err)
                            if matches!(
                                err.kind(),
                                ErrorKind::WouldBlock | ErrorKind::TimedOut
                            ) => {}
                        Err(_) => break,
                    }
                }
            }
            let until = Instant::now() + backoff;
            while Instant::now() < until && !stop.load(Ordering::Relaxed) {
                thread::sleep(tick.min(backoff));
            }
            backoff = (backoff * 2).min(Duration::from_secs(5));
        }
    })
}

struct Link<W> {
    inst: Instance,
    out: W,
    opts: Options,
    windows: Option<Vec<Window>>,
    locked: Option<bool>,
    mode: Option<Mode>,
    connected: Option<bool>,
    dirty: bool,
}

impl<W: Write> Link<W> {
    fn new(inst: Instance, out: W, opts: Options) -> Self {
        Self {
            inst,
            out,
            opts,
            windows: None,
            locked: None,
            mode: None,
            connected: None,
            dirty: true,
        }
    }

    fn serve(&mut self, rx: &Receiver<Msg>) -> Result<(), Error> {
        let mut next_poll = Instant::now();
        let mut next_resync = Instant::now() + self.opts.resync;
        loop {
            let now = Instant::now();
            if now >= next_poll {
                self.poll()?;
                next_poll = now + self.opts.poll;
            }
            if now >= next_resync {
                self.dirty = true;
                next_resync = now + self.opts.resync;
            }
            if self.dirty {
                // Let a burst of events land, then read the list once.
                let settle_until = Instant::now() + self.opts.settle;
                loop {
                    let left = settle_until.saturating_duration_since(Instant::now());
                    match rx.recv_timeout(left) {
                        Ok(msg) => {
                            if !self.handle(msg)? {
                                return Ok(());
                            }
                        }
                        Err(RecvTimeoutError::Timeout) => break,
                        Err(RecvTimeoutError::Disconnected) => return Ok(()),
                    }
                }
                self.dirty = false;
                self.refresh()?;
                continue;
            }
            let wait = next_poll
                .min(next_resync)
                .saturating_duration_since(Instant::now());
            match rx.recv_timeout(wait) {
                Ok(msg) => {
                    if !self.handle(msg)? {
                        return Ok(());
                    }
                }
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => return Ok(()),
            }
        }
    }

    /// False when the link should end.
    fn handle(&mut self, msg: Msg) -> Result<bool, Error> {
        match msg {
            Msg::Refresh => self.dirty = true,
            Msg::InputClosed => return Ok(false),
            Msg::Overlong => self.reply(None, Value::Null, Err("request too long".into()))?,
            Msg::Line(line) => self.request(&line)?,
        }
        Ok(true)
    }

    fn request(&mut self, line: &str) -> Result<(), Error> {
        let line = line.trim();
        if line.is_empty() {
            return Ok(());
        }
        let Ok(Value::Object(req)) = serde_json::from_str::<Value>(line) else {
            return self.reply(None, Value::Null, Err("not a JSON object".into()));
        };
        let seq = req.get("seq").cloned();
        let op = req.get("op").and_then(Value::as_str).unwrap_or_default();
        let result = match op {
            "activate" | "close" => match id_address(&req) {
                Ok(address) => {
                    let done = if op == "activate" {
                        control::activate(&self.inst, address)
                    } else {
                        control::close(&self.inst, address)
                    };
                    self.dirty = true;
                    done.map_err(|e| e.to_string())
                }
                Err(err) => Err(err),
            },
            "workspace" => match req.get("id").and_then(Value::as_i64) {
                Some(id) => control::workspace(&self.inst, id).map_err(|e| e.to_string()),
                None => Err("workspace needs a numeric id".into()),
            },
            "dpms" => {
                let power = req
                    .get("action")
                    .and_then(Value::as_str)
                    .and_then(Power::parse);
                let monitor = req.get("monitor").and_then(Value::as_str);
                match power {
                    Some(power) => {
                        control::set_power(&self.inst, power, monitor).map_err(|e| e.to_string())
                    }
                    None => Err("dpms needs action on, off or toggle".into()),
                }
            }
            "refresh" => {
                self.windows = None;
                self.locked = None;
                self.mode = None;
                self.connected = None;
                self.dirty = true;
                self.poll()?;
                Ok(())
            }
            "" => Err("no op".into()),
            other => Err(format!("unknown op {other:?}")),
        };
        self.reply(seq, Value::String(op.to_owned()), result)
    }

    fn reply(
        &mut self,
        seq: Option<Value>,
        op: Value,
        result: Result<(), String>,
    ) -> Result<(), Error> {
        let mut obj = Map::new();
        obj.insert("reply".into(), op);
        match result {
            Ok(()) => {
                obj.insert("ok".into(), Value::Bool(true));
            }
            Err(err) => {
                obj.insert("ok".into(), Value::Bool(false));
                obj.insert("error".into(), Value::String(err));
            }
        }
        if let Some(seq) = seq {
            obj.insert("seq".into(), seq);
        }
        self.emit(&Value::Object(obj))
    }

    fn emit(&mut self, value: &Value) -> Result<(), Error> {
        let text = serde_json::to_string(value).map_err(|e| Error::BadArgument(e.to_string()))?;
        self.out.write_all(text.as_bytes())?;
        self.out.write_all(b"\n")?;
        self.out.flush()?;
        Ok(())
    }

    fn set_connected(&mut self, connected: bool) -> Result<(), Error> {
        if self.connected != Some(connected) {
            self.connected = Some(connected);
            self.emit(&json!({ "connected": connected }))?;
        }
        Ok(())
    }

    fn refresh(&mut self) -> Result<(), Error> {
        match control::windows(&self.inst) {
            Ok(list) => {
                self.set_connected(true)?;
                if self.windows.as_ref() != Some(&list) {
                    let items: Vec<Value> = list.iter().map(Window::to_json).collect();
                    self.emit(&json!({ "windows": items }))?;
                    self.windows = Some(list);
                }
            }
            Err(Error::Io(_)) => self.set_connected(false)?,
            // A reply that does not parse: keep what was last sent.
            Err(_) => {}
        }
        Ok(())
    }

    fn poll(&mut self) -> Result<(), Error> {
        if let Some(file) = &self.opts.mode_file {
            let mode = mode::read_from(file);
            if self.mode != Some(mode) {
                self.mode = Some(mode);
                self.emit(&json!({ "mode": mode.as_str() }))?;
            }
        }
        match control::locked(&self.inst) {
            Ok(locked) => {
                self.set_connected(true)?;
                if self.locked != Some(locked) {
                    self.locked = Some(locked);
                    self.emit(&json!({ "locked": locked }))?;
                }
            }
            Err(Error::Io(_)) => self.set_connected(false)?,
            Err(_) => {}
        }
        Ok(())
    }
}

fn id_address(req: &Map<String, Value>) -> Result<Address, String> {
    req.get("id")
        .and_then(Value::as_str)
        .and_then(Address::parse)
        .ok_or_else(|| "id must be a window address".to_owned())
}
