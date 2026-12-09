// SPDX-License-Identifier: MPL-2.0
//! The request side against a fake Hyprland.
mod common;

use std::time::{Duration, Instant};

use common::{client, Fake};
use hypr_ipc::control::{self, Power};
use hypr_ipc::model::Address;
use hypr_ipc::{request, Error, Instance};

fn addr(s: &str) -> Address {
    Address::parse(s).unwrap()
}

#[test]
fn window_list_marks_the_focused_window() {
    let fake = Fake::start();
    fake.with(|s| {
        s.clients = vec![
            client("0xa1", "org.gnome.Calls", "Calls", 1),
            client("0xb2", "foot", "~", 2),
        ];
        s.active = Some("0xb2".into());
    });
    let list = control::windows(&fake.instance()).unwrap();
    assert_eq!(list.len(), 2);
    assert_eq!(list[0].app_id, "org.gnome.Calls");
    assert!(!list[0].focused);
    assert!(list[1].focused);
    assert_eq!(list[1].workspace, Some(2));
    assert_eq!(fake.requests(), vec!["j/clients", "j/activewindow"]);
}

#[test]
fn activate_and_close_send_lua_dispatchers() {
    let fake = Fake::start();
    fake.with(|s| s.clients = vec![client("0x55d1c0a0", "foot", "~", 1)]);
    let inst = fake.instance();
    control::activate(&inst, addr("55d1c0a0")).unwrap();
    control::close(&inst, addr("0x55d1c0a0")).unwrap();
    assert_eq!(
        fake.dispatches(),
        vec![
            r#"hl.dsp.focus({window="address:0x55d1c0a0"})"#,
            r#"hl.dsp.window.close({window="address:0x55d1c0a0"})"#,
        ]
    );
}

#[test]
fn unknown_window_is_refused_before_dispatch() {
    let fake = Fake::start();
    fake.with(|s| s.clients = vec![client("0xa1", "foot", "~", 1)]);
    let err = control::close(&fake.instance(), addr("0xdead")).unwrap_err();
    assert!(
        matches!(err, Error::NoSuchWindow(ref a) if a == "0xdead"),
        "{err}"
    );
    assert!(fake.dispatches().is_empty());
}

#[test]
fn workspace_and_power() {
    let fake = Fake::start();
    let inst = fake.instance();
    control::workspace(&inst, 4).unwrap();
    control::set_power(&inst, Power::Off, Some("DSI-1")).unwrap();
    control::set_power(&inst, Power::On, None).unwrap();
    assert_eq!(
        fake.dispatches(),
        vec![
            "hl.dsp.focus({workspace=4})",
            r#"hl.dsp.dpms({action="off", monitor="DSI-1"})"#,
            r#"hl.dsp.dpms({action="on"})"#,
        ]
    );
}

#[test]
fn unknown_monitor_is_refused_before_dispatch() {
    // Hyprland would power off every monitor for a name it cannot find.
    let fake = Fake::start();
    let err = control::set_power(&fake.instance(), Power::Off, Some("HDMI-A-1")).unwrap_err();
    assert!(matches!(err, Error::NoSuchMonitor(_)), "{err}");
    let err = control::set_power(&fake.instance(), Power::Off, Some("a\"b")).unwrap_err();
    assert!(matches!(err, Error::BadArgument(_)), "{err}");
    assert!(fake.dispatches().is_empty());
}

#[test]
fn dispatch_errors_are_reported() {
    let fake = Fake::start();
    fake.with(|s| s.dispatch_reply = Some("error: [string]:1: no such window".into()));
    let err = control::workspace(&fake.instance(), 2).unwrap_err();
    assert!(
        matches!(err, Error::Hyprland(ref t) if t.contains("no such window")),
        "{err}"
    );
}

#[test]
fn locked_state() {
    let fake = Fake::start();
    assert!(!control::locked(&fake.instance()).unwrap());
    fake.with(|s| s.locked = true);
    assert!(control::locked(&fake.instance()).unwrap());
}

#[test]
fn malformed_replies_are_errors_not_panics() {
    let fake = Fake::start();
    let inst = fake.instance();
    for junk in [
        "",
        "unknown request",
        "[{\"address\": ",
        "\u{0}\u{1}",
        "{\"locked\": \"maybe\"}",
        "[1, 2, {\"address\": 7}]",
    ] {
        fake.with(|s| {
            s.raw.insert("j/clients".into(), junk.into());
            s.raw.insert("j/locked".into(), junk.into());
            s.raw.insert("j/activewindow".into(), junk.into());
        });
        if let Ok(list) = control::windows(&inst) {
            assert!(list.is_empty(), "{junk:?}");
        }
        assert!(control::locked(&inst).is_err(), "{junk:?}");
    }
    let mut bytes = vec![b'['];
    bytes.extend(std::iter::repeat_n(0xffu8, 3000));
    fake.with(|s| {
        s.raw.insert(
            "j/clients".into(),
            String::from_utf8_lossy(&bytes).into_owned(),
        )
    });
    assert!(control::windows(&inst).is_err());
}

#[test]
fn no_hyprland_is_an_io_error() {
    let inst = Instance::at("/tmp/xx-hypr-ipc-nowhere");
    assert!(matches!(control::windows(&inst), Err(Error::Io(_))));
    assert!(matches!(control::locked(&inst), Err(Error::Io(_))));
}

#[test]
fn a_silent_hyprland_times_out() {
    let fake = Fake::start();
    fake.with(|s| s.silent.push("j/clients".into()));
    let start = Instant::now();
    let err = request::raw(&fake.instance(), "j/clients", Duration::from_millis(200)).unwrap_err();
    assert!(matches!(err, Error::Io(_)), "{err}");
    assert!(start.elapsed() < Duration::from_secs(2));
}

#[test]
fn requests_that_cannot_be_sent() {
    let fake = Fake::start();
    let inst = fake.instance();
    assert!(matches!(
        request::raw(&inst, "", request::TIMEOUT),
        Err(Error::BadArgument(_))
    ));
    assert!(matches!(
        request::raw(&inst, "a\0b", request::TIMEOUT),
        Err(Error::BadArgument(_))
    ));
    let long = "x".repeat(request::REQUEST_LIMIT + 1);
    assert!(matches!(
        request::raw(&inst, &long, request::TIMEOUT),
        Err(Error::BadArgument(_))
    ));
    assert!(fake.requests().is_empty());
}
