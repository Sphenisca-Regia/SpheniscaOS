// SPDX-License-Identifier: MPL-2.0
//! The shell link (`xx-hypr-ipc shell`) against a fake Hyprland.
mod common;

use std::io::{BufReader, Write};
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;

use common::{client, wait_until, Fake};
use hypr_ipc::shell::{self, Options};
use hypr_ipc::Error;
use serde_json::{json, Value};

const WAIT: Duration = Duration::from_secs(5);

/// Collects what the link writes.
#[derive(Clone, Default)]
struct Sink(Arc<Mutex<Vec<u8>>>);

impl Write for Sink {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        self.0.lock().unwrap().extend_from_slice(buf);
        Ok(buf.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

impl Sink {
    fn lines(&self) -> Vec<Value> {
        let bytes = self.0.lock().unwrap().clone();
        String::from_utf8(bytes)
            .unwrap()
            .lines()
            .map(|l| serde_json::from_str(l).unwrap())
            .collect()
    }

    fn wait_for(&self, what: impl Fn(&Value) -> bool) -> Value {
        let mut found = None;
        wait_until(WAIT, || {
            found = self.lines().into_iter().find(|v| what(v));
            found.is_some()
        });
        found.unwrap()
    }

    fn count(&self, what: impl Fn(&Value) -> bool) -> usize {
        self.lines().into_iter().filter(|v| what(v)).count()
    }
}

struct Running {
    input: UnixStream,
    out: Sink,
    done: JoinHandle<Result<(), Error>>,
}

impl Running {
    fn send(&mut self, line: &str) {
        self.input.write_all(line.as_bytes()).unwrap();
        self.input.write_all(b"\n").unwrap();
    }

    fn finish(self) {
        self.input.shutdown(std::net::Shutdown::Both).unwrap();
        let mut done = Some(self.done);
        wait_until(WAIT, || done.as_ref().is_some_and(JoinHandle::is_finished));
        done.take().unwrap().join().unwrap().unwrap();
    }
}

fn options(mode_file: Option<PathBuf>) -> Options {
    Options {
        poll: Duration::from_millis(50),
        resync: Duration::from_secs(60),
        settle: Duration::from_millis(5),
        tick: Duration::from_millis(20),
        mode_file,
    }
}

fn start(fake: &Fake, opts: Options) -> Running {
    let (ours, theirs) = UnixStream::pair().unwrap();
    let out = Sink::default();
    let inst = fake.instance();
    let sink = out.clone();
    let done = thread::spawn(move || shell::run(inst, BufReader::new(theirs), sink, opts));
    Running {
        input: ours,
        out,
        done,
    }
}

fn has(key: &'static str) -> impl Fn(&Value) -> bool {
    move |v| v.get(key).is_some()
}

fn ids(v: &Value) -> Vec<String> {
    v["windows"]
        .as_array()
        .unwrap()
        .iter()
        .map(|w| w["id"].as_str().unwrap().to_owned())
        .collect()
}

#[test]
fn sends_state_at_the_start() {
    let fake = Fake::start();
    fake.with(|s| {
        s.clients = vec![client("0xa1", "foot", "~", 1)];
        s.active = Some("0xa1".into());
    });
    let mode_file = fake.dir.join("mode");
    std::fs::write(&mode_file, "keyboard\n").unwrap();
    let run = start(&fake, options(Some(mode_file)));
    let windows = run.out.wait_for(has("windows"));
    assert_eq!(
        windows["windows"][0],
        json!({"id": "0xa1", "app_id": "foot", "title": "~", "workspace": 1,
               "workspace_name": "1", "monitor": 0, "floating": false,
               "pinned": false, "focused": true})
    );
    assert_eq!(run.out.wait_for(has("locked")), json!({"locked": false}));
    assert_eq!(run.out.wait_for(has("mode")), json!({"mode": "keyboard"}));
    assert_eq!(
        run.out.wait_for(has("connected")),
        json!({"connected": true})
    );
    run.finish();
}

#[test]
fn events_bring_a_new_window_list() {
    let fake = Fake::start();
    fake.with(|s| s.clients = vec![client("0xa1", "foot", "~", 1)]);
    let run = start(&fake, options(None));
    run.out.wait_for(has("windows"));
    fake.wait_for_listener();
    // Let the refresh that follows connecting land first.
    thread::sleep(Duration::from_millis(100));

    fake.with(|s| {
        s.clients
            .push(client("0xb2", "org.gnome.Calls", "Calls", 2))
    });
    // An event the list does not depend on changes nothing ...
    fake.send_events(b"submap>>resize\n");
    thread::sleep(Duration::from_millis(100));
    assert_eq!(run.out.count(has("windows")), 1);
    // ... a window event, split over two writes, does.
    fake.send_events(b"openwindow>>b2,2,org.gnome.");
    thread::sleep(Duration::from_millis(30));
    fake.send_events(b"Calls,Calls\n");
    let list = run.out.wait_for(|v| {
        v.get("windows")
            .is_some_and(|w| w.as_array().unwrap().len() == 2)
    });
    assert_eq!(ids(&list), vec!["0xa1", "0xb2"]);

    // Junk on the event socket is skipped, and the next event still counts.
    fake.with(|s| s.clients.remove(0));
    let mut junk = vec![0xffu8, b'>', b'>', 0, b'\n'];
    junk.extend(std::iter::repeat_n(b'x', 70 * 1024));
    junk.extend_from_slice(b"\n>>no name\nclosewindow>>a1\n");
    fake.send_events(&junk);
    run.out
        .wait_for(|v| v.get("windows").is_some() && ids(v) == ["0xb2"]);
    assert_eq!(run.out.count(has("windows")), 3);
    run.finish();
}

#[test]
fn the_event_stream_is_reopened() {
    let fake = Fake::start();
    let run = start(&fake, options(None));
    run.out.wait_for(has("windows"));
    fake.wait_for_listener();
    fake.drop_event_listeners();
    fake.with(|s| s.clients = vec![client("0xc3", "foot", "~", 1)]);
    // Reconnecting reads the list again without any event.
    let list = run.out.wait_for(|v| {
        v.get("windows")
            .is_some_and(|w| !w.as_array().unwrap().is_empty())
    });
    assert_eq!(ids(&list), vec!["0xc3"]);
    run.finish();
}

#[test]
fn requests_are_answered() {
    let fake = Fake::start();
    fake.with(|s| s.clients = vec![client("0xa1", "foot", "~", 1)]);
    let mut run = start(&fake, options(None));
    run.out.wait_for(has("windows"));

    run.send(r#"{"op":"activate","id":"0xa1","seq":1}"#);
    run.send(r#"{"op":"close","id":"0xdead","seq":2}"#);
    run.send(r#"{"op":"workspace","id":3,"seq":3}"#);
    run.send(r#"{"op":"dpms","action":"off","monitor":"DSI-1","seq":4}"#);
    run.send(r#"{"op":"dpms","action":"off","monitor":"HDMI-A-1","seq":5}"#);
    run.send(r#"{"op":"dpms","action":"sideways","seq":6}"#);
    run.send(r#"{"op":"fly","seq":7}"#);
    run.send(r#"{"op":"activate","id":12,"seq":8}"#);
    run.send("[1,2,3]");
    run.send("not json at all \u{1}");
    run.send("");
    run.send(r#"{"op":"workspace","id":0,"seq":9}"#);

    let reply = |seq: i64| {
        run.out
            .wait_for(move |v| v.get("reply").is_some() && v["seq"] == seq)
    };
    assert_eq!(reply(1), json!({"reply": "activate", "ok": true, "seq": 1}));
    let no_window = reply(2);
    assert_eq!(no_window["ok"], false);
    assert!(no_window["error"].as_str().unwrap().contains("0xdead"));
    assert_eq!(reply(3)["ok"], true);
    assert_eq!(reply(4)["ok"], true);
    assert_eq!(reply(5)["ok"], false);
    assert_eq!(reply(6)["ok"], false);
    assert_eq!(reply(7)["error"], "unknown op \"fly\"");
    assert_eq!(reply(8)["ok"], false);
    assert_eq!(reply(9)["ok"], false);
    assert_eq!(
        run.out
            .count(|v| v.get("error").and_then(Value::as_str) == Some("not a JSON object")),
        2
    );
    assert_eq!(
        fake.dispatches(),
        vec![
            r#"hl.dsp.focus({window="address:0xa1"})"#,
            "hl.dsp.focus({workspace=3})",
            r#"hl.dsp.dpms({action="off", monitor="DSI-1"})"#,
        ]
    );
    run.finish();
}

#[test]
fn an_overlong_request_is_refused_and_the_link_goes_on() {
    let fake = Fake::start();
    let mut run = start(&fake, options(None));
    run.out.wait_for(has("windows"));
    let long = format!(
        r#"{{"op":"workspace","id":2,"pad":"{}"}}"#,
        "x".repeat(3 * shell::INPUT_LIMIT)
    );
    run.send(&long);
    run.send(r#"{"op":"workspace","id":5,"seq":1}"#);
    run.out.wait_for(|v| v["error"] == "request too long");
    assert_eq!(
        run.out.wait_for(|v| v["seq"] == 1)["ok"],
        true,
        "{:?}",
        run.out.lines()
    );
    assert_eq!(fake.dispatches(), vec!["hl.dsp.focus({workspace=5})"]);
    run.finish();
}

#[test]
fn lock_and_mode_changes_are_sent() {
    let fake = Fake::start();
    let mode_file = fake.dir.join("mode");
    let run = start(&fake, options(Some(mode_file.clone())));
    // No file yet: handset, as the Lua profile reads it.
    assert_eq!(run.out.wait_for(has("mode")), json!({"mode": "handset"}));
    run.out.wait_for(has("locked"));
    fake.with(|s| s.locked = true);
    run.out.wait_for(|v| v == &json!({"locked": true}));
    std::fs::write(&mode_file, r#"{"mode": "desk"}"#).unwrap();
    run.out.wait_for(|v| v == &json!({"mode": "desk"}));
    std::fs::write(&mode_file, "\u{0}garbage").unwrap();
    wait_until(WAIT, || {
        run.out.count(|v| v == &json!({"mode": "handset"})) == 2
    });
    assert_eq!(run.out.count(has("locked")), 2);
    run.finish();
}

#[test]
fn losing_hyprland_is_reported_and_survived() {
    let fake = Fake::start();
    let mut run = start(&fake, options(None));
    run.out.wait_for(|v| v == &json!({"connected": true}));
    fake.remove_request_socket();
    run.out.wait_for(|v| v == &json!({"connected": false}));
    run.send(r#"{"op":"workspace","id":2,"seq":1}"#);
    assert_eq!(run.out.wait_for(|v| v["seq"] == 1)["ok"], false);
    run.finish();
}

#[test]
fn malformed_answers_keep_the_last_list() {
    let fake = Fake::start();
    fake.with(|s| s.clients = vec![client("0xa1", "foot", "~", 1)]);
    let mut run = start(&fake, options(None));
    run.out.wait_for(has("windows"));
    fake.wait_for_listener();
    fake.with(|s| {
        s.raw.insert("j/clients".into(), "[{\"address\":".into());
        s.raw.insert("j/locked".into(), "{\"locked\": 3}".into());
    });
    fake.send_events(b"openwindow>>b2,1,x,y\n");
    run.send(r#"{"op":"workspace","id":2,"seq":1}"#);
    run.out.wait_for(|v| v["seq"] == 1);
    thread::sleep(Duration::from_millis(150));
    assert_eq!(run.out.count(has("windows")), 1);
    assert_eq!(run.out.count(has("connected")), 1);
    run.finish();
}

#[test]
fn ends_when_input_closes() {
    let fake = Fake::start();
    let run = start(&fake, options(None));
    run.out.wait_for(has("windows"));
    run.finish();
}
