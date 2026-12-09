// SPDX-License-Identifier: MPL-2.0
//! The daemon: one loop owns the [`System`] and runs every reconcile; the
//! listener threads (Hyprland events, uevents, the control socket) only
//! send it messages. So two reconciles never overlap.
//!
//! When it reconciles:
//!
//! - at start, at once;
//! - one debounce after the last hot-plug event of a burst (capped, see
//!   [`Debounce`]), and after connecting to a (re)started Hyprland;
//! - after a failed run, with a backoff of 1 s doubling to 30 s;
//! - every `resync_s` with no event, to catch anything missed;
//! - on a `reconcile` request from the control socket, at once.
use std::path::PathBuf;
use std::sync::mpsc::{Receiver, RecvTimeoutError, Sender};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde_json::json;

use crate::config::Config;
use crate::control::Request;
use crate::debounce::Debounce;
use crate::error::Error;
use crate::files::{parse_mode_file, RealFiles};
use crate::hypr::{Event, Hyprctl};
use crate::mode::{Mode, Output};
use crate::reconcile::{reconcile, Report, Settings, System};
use crate::system::{Compositor, Files, Journal, Keyboards, Link, Units, Workspace};
use crate::systemd::Systemctl;

/// What the listener threads send the loop.
#[derive(Debug)]
pub enum Msg {
    Hypr(Event),
    /// An input device came or went.
    Uevent,
    Control(Request, Sender<String>),
}

impl Msg {
    pub fn hypr(e: Event) -> Self {
        Msg::Hypr(e)
    }
    pub fn uevent() -> Self {
        Msg::Uevent
    }
    pub fn control(r: Request, reply: Sender<String>) -> Self {
        Msg::Control(r, reply)
    }
}

const RETRY_MIN: Duration = Duration::from_secs(1);
const RETRY_MAX: Duration = Duration::from_secs(30);

/// The loop's state. Generic over the [`System`] so the tests run it on
/// the fake world.
pub struct Daemon<S: System> {
    pub sys: S,
    cfg: Config,
    debounce: Debounce,
    retry_at: Option<Instant>,
    backoff: Duration,
    resync_at: Option<Instant>,
    last: Option<Report>,
    last_error: Option<String>,
    runs: u64,
}

impl<S: System> Daemon<S> {
    pub fn new(sys: S, cfg: Config) -> Self {
        Self {
            sys,
            debounce: Debounce::new(cfg.debounce),
            cfg,
            retry_at: None,
            backoff: RETRY_MIN,
            resync_at: None,
            last: None,
            last_error: None,
            runs: 0,
        }
    }

    /// The mode last applied, if a run has succeeded.
    pub fn mode(&self) -> Option<Mode> {
        self.last.as_ref().map(|r| r.mode)
    }

    pub fn last_error(&self) -> Option<&str> {
        self.last_error.as_deref()
    }

    /// Successful and failed runs so far.
    pub fn runs(&self) -> u64 {
        self.runs
    }

    /// Runs one reconcile now and does the bookkeeping.
    pub fn reconcile_now(&mut self, now: Instant) -> Result<Mode, String> {
        self.debounce.clear();
        self.runs += 1;
        let settings = Settings {
            rules: &self.cfg.outputs,
            profiles_root: &self.cfg.profiles_root,
            desk_target: &self.cfg.desk_target,
        };
        let result = reconcile(&mut self.sys, &settings);
        let outcome = match result {
            Ok(report) => {
                if self.last.as_ref().map(|r| r.mode) != Some(report.mode) {
                    crate::info!(
                        "mode {} ({} external monitor(s), {} keyboard(s))",
                        report.mode,
                        report
                            .outputs
                            .iter()
                            .filter(|o| self.cfg.outputs.is_external(o))
                            .count(),
                        report.keyboards.len()
                    );
                }
                self.retry_at = None;
                self.backoff = RETRY_MIN;
                self.last_error = None;
                let mode = report.mode;
                self.last = Some(report);
                Ok(mode)
            }
            Err(e) => {
                let text = e.to_string();
                // A missing Hyprland is normal at login and during a
                // restart; the event listener nudges us when it is back.
                if matches!(e, Error::NoInstance(_)) {
                    crate::debug!("reconcile: {text}");
                } else {
                    crate::warn!(
                        "reconcile failed, retrying in {}s: {text}",
                        self.backoff.as_secs()
                    );
                }
                self.retry_at = now.checked_add(self.backoff);
                self.backoff = (self.backoff * 2).min(RETRY_MAX);
                self.last_error = Some(text.clone());
                Err(text)
            }
        };
        self.resync_at = if self.cfg.resync.is_zero() {
            None
        } else {
            now.checked_add(self.cfg.resync)
        };
        let status = self.status_json();
        if let Err(e) = self.sys.set_status(&status) {
            crate::warn!("writing the status file: {e}");
        }
        outcome
    }

    /// The status document: `state.json`, and the `status` reply.
    pub fn status_json(&mut self) -> String {
        let rules = &self.cfg.outputs;
        let output = |o: &Output| {
            json!({
                "id": o.id,
                "name": o.name,
                "disabled": o.disabled,
                "internal": rules.is_internal(&o.name),
                "external": rules.is_external(o),
            })
        };
        let unix = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        let mode = match &self.last {
            Some(r) => Some(r.mode),
            None => self
                .sys
                .mode_file()
                .ok()
                .flatten()
                .map(|t| parse_mode_file(&t)),
        };
        let doc = json!({
            "version": 1,
            "mode": mode.map(|m| m.as_str()),
            "docked_phone_screen": self.cfg.phone_screen.as_str(),
            "instance": self.last.as_ref().map(|r| r.instance.as_str()),
            "outputs": self.last.as_ref().map(|r| r.outputs.iter().map(output).collect::<Vec<_>>()).unwrap_or_default(),
            "keyboards": self.last.as_ref().map(|r| r.keyboards.clone()).unwrap_or_default(),
            "last_actions": self.last.as_ref().map(|r| r.actions.clone()).unwrap_or_default(),
            "warnings": self.last.as_ref().map(|r| r.warnings.clone()).unwrap_or_default(),
            "error": self.last_error,
            "updated_unix": unix,
            "pid": std::process::id(),
        });
        format!("{doc:#}\n")
    }

    /// Handles one message.
    pub fn handle(&mut self, msg: Msg, now: Instant) {
        match msg {
            Msg::Hypr(Event::Connected(sig)) => {
                crate::debug!("connected to {sig}");
                self.debounce.event(now);
            }
            Msg::Hypr(Event::Monitor(_)) | Msg::Uevent => self.debounce.event(now),
            Msg::Hypr(Event::Disconnected) => {}
            Msg::Control(req, reply) => {
                let answer = self.answer(req, now);
                // The client may have given up; nothing to do about it.
                let _ = reply.send(answer);
            }
        }
    }

    fn answer(&mut self, req: Request, now: Instant) -> String {
        match req {
            Request::Mode => match self.mode() {
                Some(m) => m.as_str().to_owned(),
                None => self
                    .sys
                    .mode_file()
                    .ok()
                    .flatten()
                    .map_or(Mode::Handset, |t| parse_mode_file(&t))
                    .as_str()
                    .to_owned(),
            },
            Request::Status => self.status_json(),
            Request::Reconcile => match self.reconcile_now(now) {
                Ok(m) => format!("ok {m}"),
                Err(e) => format!("error {}", crate::error::preview(&e)),
            },
            Request::Nudge => {
                self.debounce.event(now);
                "ok".into()
            }
        }
    }

    /// When the loop must wake up next with no message.
    pub fn next_wake(&self) -> Option<Instant> {
        [self.debounce.deadline(), self.retry_at, self.resync_at]
            .into_iter()
            .flatten()
            .min()
    }

    /// Runs a reconcile if one is due at `now`.
    pub fn tick(&mut self, now: Instant) {
        let retry = self.retry_at.is_some_and(|t| t <= now);
        let resync = self.resync_at.is_some_and(|t| t <= now);
        if self.debounce.due(now) || retry || resync {
            let _ = self.reconcile_now(now);
        }
    }

    /// The loop. Returns when every sender is gone.
    pub fn run(&mut self, rx: &Receiver<Msg>) -> Result<(), Error> {
        let _ = self.reconcile_now(Instant::now());
        loop {
            let now = Instant::now();
            let msg = match self.next_wake() {
                Some(t) => rx.recv_timeout(t.saturating_duration_since(now)),
                None => rx.recv().map_err(|_| RecvTimeoutError::Disconnected),
            };
            match msg {
                Ok(m) => self.handle(m, Instant::now()),
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => {
                    return Err(Error::Command("every listener stopped".into()));
                }
            }
            self.tick(Instant::now());
        }
    }
}

/// The real [`System`]: `hyprctl`, `systemctl --user`, sysfs, and the files.
pub struct RealSystem {
    pub hypr: Hyprctl,
    pub units: Systemctl,
    pub files: RealFiles,
    pub sysfs: PathBuf,
    pub udev_data: PathBuf,
    /// [`Config::keyboard_ignore_list`]: built-in security keys plus
    /// `ignored_keyboards`.
    pub ignored_keyboards: Vec<String>,
}

impl RealSystem {
    pub fn new(
        cfg: &Config,
        runtime: PathBuf,
        config_home: &std::path::Path,
        preferred: Option<String>,
    ) -> Self {
        Self {
            hypr: Hyprctl::new(
                cfg.hyprctl.clone(),
                runtime.clone(),
                preferred,
                cfg.command_timeout,
            ),
            units: Systemctl {
                program: cfg.systemctl.clone(),
                timeout: cfg.command_timeout,
            },
            files: RealFiles::new(config_home, &runtime),
            sysfs: cfg.sysfs.clone(),
            udev_data: cfg.udev_data.clone(),
            ignored_keyboards: cfg.keyboard_ignore_list(),
        }
    }
}

impl Compositor for RealSystem {
    fn instance(&mut self) -> Result<String, Error> {
        self.hypr.instance()
    }
    fn monitors(&mut self) -> Result<Vec<Output>, Error> {
        self.hypr.monitors()
    }
    fn workspaces(&mut self) -> Result<Vec<Workspace>, Error> {
        self.hypr.workspaces()
    }
    fn reload(&mut self) -> Result<(), Error> {
        self.hypr.reload()
    }
    fn move_workspace(&mut self, id: i64, monitor: &str) -> Result<(), Error> {
        self.hypr.move_workspace(id, monitor)
    }
}

impl Units for RealSystem {
    fn is_active(&mut self, unit: &str) -> Result<bool, Error> {
        self.units.is_active(unit)
    }
    fn start(&mut self, unit: &str) -> Result<(), Error> {
        self.units.start(unit)
    }
    fn stop(&mut self, unit: &str) -> Result<(), Error> {
        self.units.stop(unit)
    }
}

impl Keyboards for RealSystem {
    fn keyboards(&mut self) -> Result<Vec<String>, Error> {
        Ok(crate::inputs::keyboards(
            &self.sysfs,
            &self.udev_data,
            &self.ignored_keyboards,
        )?)
    }
}

impl Files for RealSystem {
    fn link(&mut self) -> Result<Link, Error> {
        self.files.link()
    }
    fn set_link(&mut self, target: &std::path::Path) -> Result<(), Error> {
        self.files.set_link(target)
    }
    fn profile_exists(&mut self, target: &std::path::Path) -> bool {
        self.files.profile_exists(target)
    }
    fn mode_file(&mut self) -> Result<Option<String>, Error> {
        self.files.mode_file()
    }
    fn set_mode_file(&mut self, mode: Mode) -> Result<(), Error> {
        self.files.set_mode_file(mode)
    }
    fn journal(&mut self) -> Result<Option<Journal>, Error> {
        self.files.journal()
    }
    fn set_journal(&mut self, journal: &Journal) -> Result<(), Error> {
        self.files.set_journal(journal)
    }
    fn set_status(&mut self, json: &str) -> Result<(), Error> {
        self.files.set_status(json)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::reconcile::tests::World;
    use std::sync::mpsc;

    fn cfg() -> Config {
        Config {
            profiles_root: crate::reconcile::tests::ROOT.into(),
            resync: Duration::ZERO,
            ..Config::default()
        }
    }

    fn reloads(w: &World) -> usize {
        w.changes.iter().filter(|c| *c == "reload").count()
    }

    #[test]
    fn burst_gives_one_reconcile_after_the_debounce() {
        let t0 = Instant::now();
        let mut d = Daemon::new(World::new(), cfg());
        d.reconcile_now(t0).unwrap();
        assert_eq!(d.runs(), 1);
        // A flapping cable: plug, unplug, plug, within the debounce.
        for (ms, plugged) in [(0, true), (300, false), (600, true)] {
            if plugged {
                d.sys.plug("HDMI-A-1");
            } else {
                d.sys.unplug("HDMI-A-1");
            }
            d.handle(
                Msg::Hypr(Event::Monitor("monitoradded>>HDMI-A-1".into())),
                t0 + Duration::from_millis(ms),
            );
            d.tick(t0 + Duration::from_millis(ms));
        }
        assert_eq!(d.runs(), 1, "nothing runs inside the debounce");
        assert_eq!(d.next_wake(), Some(t0 + Duration::from_millis(1600)));
        d.tick(t0 + Duration::from_millis(1599));
        assert_eq!(d.runs(), 1);
        d.tick(t0 + Duration::from_millis(1600));
        assert_eq!(d.runs(), 2);
        assert_eq!(d.mode(), Some(Mode::Desk));
        assert_eq!(d.next_wake(), None);
        d.sys.assert_converged(Mode::Desk);
    }

    #[test]
    fn flap_with_no_net_change_does_nothing() {
        let t0 = Instant::now();
        let mut d = Daemon::new(World::new(), cfg());
        d.reconcile_now(t0).unwrap();
        let before = d.sys.changes.len();
        d.sys.plug("DP-1");
        d.handle(Msg::Uevent, t0);
        d.sys.unplug("DP-1");
        d.handle(Msg::Uevent, t0 + Duration::from_millis(500));
        d.tick(t0 + Duration::from_secs(2));
        assert_eq!(d.runs(), 2);
        assert_eq!(d.sys.changes.len(), before, "{:?}", d.sys.changes);
        assert_eq!(reloads(&d.sys), 0);
    }

    #[test]
    fn failure_retries_with_backoff() {
        let t0 = Instant::now();
        let mut d = Daemon::new(World::new(), cfg());
        d.sys.fail_monitors = true;
        assert!(d.reconcile_now(t0).is_err());
        assert_eq!(d.next_wake(), Some(t0 + Duration::from_secs(1)));
        d.tick(t0 + Duration::from_secs(1));
        assert_eq!(d.runs(), 2);
        assert_eq!(d.next_wake(), Some(t0 + Duration::from_secs(3)));
        d.sys.fail_monitors = false;
        d.tick(t0 + Duration::from_secs(3));
        assert_eq!(d.runs(), 3);
        assert_eq!(d.last_error(), None);
        assert_eq!(d.next_wake(), None);
    }

    #[test]
    fn resync_runs_periodically() {
        let t0 = Instant::now();
        let mut c = cfg();
        c.resync = Duration::from_secs(30);
        let mut d = Daemon::new(World::new(), c);
        d.reconcile_now(t0).unwrap();
        assert_eq!(d.next_wake(), Some(t0 + Duration::from_secs(30)));
        d.tick(t0 + Duration::from_secs(30));
        assert_eq!(d.runs(), 2);
    }

    #[test]
    fn control_requests() {
        let t0 = Instant::now();
        let mut d = Daemon::new(World::new(), cfg());
        let ask = |d: &mut Daemon<World>, r| {
            let (tx, rx) = mpsc::channel();
            d.handle(Msg::Control(r, tx), t0);
            rx.recv().unwrap()
        };
        assert_eq!(ask(&mut d, Request::Mode), "handset");
        d.sys.keyboards.push("K (input9)".into());
        assert_eq!(ask(&mut d, Request::Reconcile), "ok keyboard");
        assert_eq!(ask(&mut d, Request::Mode), "keyboard");
        assert_eq!(ask(&mut d, Request::Nudge), "ok");
        assert!(d.next_wake().is_some());
        let status: serde_json::Value =
            serde_json::from_str(&ask(&mut d, Request::Status)).unwrap();
        assert_eq!(status["mode"], "keyboard");
        assert_eq!(status["docked_phone_screen"], "trackpad");
        assert_eq!(status["keyboards"][0], "K (input9)");
        assert_eq!(status["outputs"][0]["internal"], true);
        d.sys.instance = None;
        assert!(ask(&mut d, Request::Reconcile).starts_with("error "));
    }

    #[test]
    fn hyprland_restart_reapplies() {
        let t0 = Instant::now();
        let mut d = Daemon::new(World::new(), cfg());
        d.sys.plug("HDMI-A-1");
        d.reconcile_now(t0).unwrap();
        d.sys.assert_converged(Mode::Desk);
        // Hyprland restarts: no instance for a moment, then a new one that
        // loaded the config afresh.
        d.sys.instance = None;
        d.handle(Msg::Hypr(Event::Disconnected), t0);
        d.sys.instance = Some("hash_2000_1".into());
        let handset = std::path::Path::new(crate::reconcile::tests::ROOT).join("handset");
        d.sys.link = Link::Points(handset.clone());
        d.sys.loaded = (Some(handset), Mode::Desk);
        d.sys.active_units.clear();
        d.handle(Msg::Hypr(Event::Connected("hash_2000_1".into())), t0);
        d.tick(t0 + Duration::from_secs(1));
        assert_eq!(d.runs(), 2);
        d.sys.assert_converged(Mode::Desk);
    }
}
