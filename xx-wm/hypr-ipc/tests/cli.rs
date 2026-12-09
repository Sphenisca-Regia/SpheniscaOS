// SPDX-License-Identifier: MPL-2.0
//! The `xx-hypr-ipc` binary against a fake Hyprland. Every run has the
//! real session's variables removed, so it can only reach the fake.
mod common;

use std::io::Write;
use std::process::{Command, Output, Stdio};

use common::{client, Fake};
use serde_json::{json, Value};

fn helper(fake: Option<&Fake>) -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_xx-hypr-ipc"));
    cmd.env_remove("HYPRLAND_INSTANCE_SIGNATURE")
        .env_remove("WAYLAND_DISPLAY")
        .env_remove("XX_HYPR_SOCKET_DIR")
        .env("XDG_RUNTIME_DIR", "/tmp/xx-hypr-ipc-no-runtime-dir");
    if let Some(fake) = fake {
        cmd.env("XX_HYPR_SOCKET_DIR", &fake.dir);
    }
    cmd.stdin(Stdio::null());
    cmd
}

fn run(fake: Option<&Fake>, args: &[&str]) -> Output {
    helper(fake).args(args).output().unwrap()
}

fn stdout(out: &Output) -> String {
    String::from_utf8(out.stdout.clone()).unwrap()
}

#[test]
fn windows_as_json() {
    let fake = Fake::start();
    fake.with(|s| s.clients = vec![client("0xa1", "foot", "~", 1)]);
    let out = run(Some(&fake), &["windows"]);
    assert!(out.status.success(), "{out:?}");
    let list: Value = serde_json::from_str(&stdout(&out)).unwrap();
    assert_eq!(list[0]["id"], "0xa1");
    assert_eq!(list[0]["focused"], false);
}

#[test]
fn commands_and_their_exit_status() {
    let fake = Fake::start();
    fake.with(|s| {
        s.clients = vec![client("0xa1", "foot", "~", 1)];
        s.locked = true;
    });
    assert_eq!(
        run(Some(&fake), &["activate", "0xa1"]).status.code(),
        Some(0)
    );
    assert_eq!(run(Some(&fake), &["close", "a1"]).status.code(), Some(0));
    assert_eq!(run(Some(&fake), &["close", "0xb2"]).status.code(), Some(1));
    assert_eq!(run(Some(&fake), &["workspace", "2"]).status.code(), Some(0));
    assert_eq!(run(Some(&fake), &["dpms", "toggle"]).status.code(), Some(0));
    assert_eq!(
        run(Some(&fake), &["dpms", "off", "HDMI-A-1"]).status.code(),
        Some(1)
    );
    let locked = run(Some(&fake), &["locked"]);
    assert_eq!(stdout(&locked), "true\n");
    for usage in [
        &["activate"][..],
        &["activate", "window"],
        &["workspace", "two"],
        &["dpms", "dim"],
        &["fly"],
        &[],
    ] {
        let out = run(Some(&fake), usage);
        assert_eq!(out.status.code(), Some(2), "{usage:?}");
        assert!(String::from_utf8_lossy(&out.stderr).contains("usage:"));
    }
    assert_eq!(
        fake.dispatches(),
        vec![
            r#"hl.dsp.focus({window="address:0xa1"})"#,
            r#"hl.dsp.window.close({window="address:0xa1"})"#,
            "hl.dsp.focus({workspace=2})",
            r#"hl.dsp.dpms({action="toggle"})"#,
        ]
    );
}

#[test]
fn without_hyprland_it_fails_cleanly() {
    let out = run(None, &["windows"]);
    assert_eq!(out.status.code(), Some(1));
    assert!(String::from_utf8_lossy(&out.stderr).contains("HYPRLAND_INSTANCE_SIGNATURE"));
    // help and mode need no Hyprland.
    assert_eq!(run(None, &["help"]).status.code(), Some(0));
    let mode = run(None, &["mode"]);
    assert_eq!(stdout(&mode), "handset\n");
}

#[test]
fn shell_over_pipes() {
    let fake = Fake::start();
    fake.with(|s| s.clients = vec![client("0xa1", "foot", "~", 1)]);
    let mut child = helper(Some(&fake))
        .arg("shell")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    {
        let mut stdin = child.stdin.take().unwrap();
        // Wait for the first list so the request is answered after it.
        common::wait_until(std::time::Duration::from_secs(5), || {
            fake.requests().iter().any(|r| r == "j/activewindow")
        });
        writeln!(stdin, r#"{{"op":"workspace","id":7,"seq":"x"}}"#).unwrap();
        common::wait_until(std::time::Duration::from_secs(5), || {
            !fake.dispatches().is_empty()
        });
    }
    let out = child.wait_with_output().unwrap();
    assert!(out.status.success(), "{out:?}");
    let lines: Vec<Value> = stdout(&out)
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    assert!(lines.contains(&json!({"reply": "workspace", "ok": true, "seq": "x"})));
    assert!(lines.iter().any(|l| l.get("windows").is_some()));
    assert!(lines.contains(&json!({"locked": false})));
}
