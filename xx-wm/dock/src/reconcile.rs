// SPDX-License-Identifier: MPL-2.0
//! The reconciler: reads what is connected now, works out the mode, and
//! changes only what differs. It keeps no memory between runs, apart from
//! the journal on disk, so a new process after a crash carries on where the
//! old one stopped.
//!
//! Order of an apply:
//!
//! 1. journal `pending` (before the first change);
//! 2. leaving desk: stop `xx-desk.target`;
//! 3. point `xx/active` at the profile;
//! 4. write the mode file;
//! 5. `hyprctl reload`, when 3 or 4 changed anything Hyprland reads, or a
//!    previous apply to this Hyprland was cut off (pending journal);
//! 6. entering desk: start `xx-desk.target`;
//! 7. entering desk: move workspaces with windows from the phone panel to
//!    the monitor, the one the user is looking at last, so it keeps focus;
//! 8. journal `done`.
//!
//! A kill at any point leaves a usable session: until the reload, Hyprland
//! runs the old, complete config; the link is replaced atomically, and the
//! entry file falls back to the handset profile if it cannot load it. The
//! next run sees the pending journal and finishes the job.
use std::path::Path;

use crate::error::Error;
use crate::files::{mode_text, parse_mode_file};
use crate::mode::{decide, dock_target, Mode, Output, OutputRules};
use crate::system::{Compositor, Files, Journal, Keyboards, Link, Units};

/// What the reconciler needs from the config.
#[derive(Debug, Clone, Copy)]
pub struct Settings<'a> {
    pub rules: &'a OutputRules,
    pub profiles_root: &'a Path,
    pub desk_target: &'a str,
}

/// What one run saw and did.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Report {
    pub instance: String,
    pub mode: Mode,
    pub outputs: Vec<Output>,
    pub keyboards: Vec<String>,
    /// The changes made, in order. Empty when everything already matched.
    pub actions: Vec<String>,
    /// Problems that did not stop the run.
    pub warnings: Vec<String>,
}

/// The side effects the reconciler uses, as one bound.
pub trait System: Compositor + Units + Keyboards + Files {}
impl<T: Compositor + Units + Keyboards + Files> System for T {}

struct Run<'s, S: System> {
    sys: &'s mut S,
    journal: Journal,
    journal_written: bool,
    actions: Vec<String>,
    warnings: Vec<String>,
}

impl<S: System> Run<'_, S> {
    /// Marks the start of a change: the pending journal goes down first.
    fn begin(&mut self) -> Result<(), Error> {
        if !self.journal_written {
            self.sys.set_journal(&self.journal)?;
            self.journal_written = true;
        }
        Ok(())
    }

    fn warn(&mut self, text: String) {
        crate::warn!("{text}");
        self.warnings.push(text);
    }

    fn did(&mut self, text: String) {
        crate::info!("{text}");
        self.actions.push(text);
    }
}

/// Order of the workspace moves: others first, then the ones shown on the
/// phone panel, the focused one last.
fn move_rank(id: i64, internal: &[&Output]) -> (u8, i64) {
    let shown = internal.iter().find(|o| o.active_workspace == Some(id));
    match shown {
        Some(o) if o.focused => (2, id),
        Some(_) => (1, id),
        None => (0, id),
    }
}

fn move_workspaces<S: System>(
    run: &mut Run<'_, S>,
    outputs: &[Output],
    rules: &OutputRules,
) -> Result<(), Error> {
    let Some(target) = dock_target(outputs, rules) else {
        return Ok(());
    };
    let workspaces = match run.sys.workspaces() {
        Ok(w) => w,
        Err(e) => {
            run.warn(format!("cannot list workspaces, none moved: {e}"));
            return Ok(());
        }
    };
    let internal: Vec<&Output> = outputs
        .iter()
        .filter(|o| rules.is_internal(&o.name))
        .collect();
    let mut moves: Vec<i64> = workspaces
        .iter()
        .filter(|w| w.id > 0 && w.windows > 0)
        .filter(|w| internal.iter().any(|o| o.name == w.monitor))
        .map(|w| w.id)
        .collect();
    moves.sort_by_key(|&id| move_rank(id, &internal));
    for id in moves {
        run.begin()?;
        match run.sys.move_workspace(id, &target.name) {
            Ok(()) => run.did(format!("moved workspace {id} to {}", target.name)),
            Err(e) => run.warn(format!("moving workspace {id} to {}: {e}", target.name)),
        }
    }
    Ok(())
}

/// One reconcile. An error means nothing more could be done safely now;
/// the caller tries again later.
pub fn reconcile<S: System>(sys: &mut S, set: &Settings<'_>) -> Result<Report, Error> {
    let instance = sys.instance()?;
    // No monitor list, no decision: never change mode on a failed query.
    let outputs = sys.monitors()?;
    let keyboards = sys.keyboards()?;
    let wanted = decide(&outputs, keyboards.len(), set.rules);

    let mut early_warnings = Vec::new();
    let journal = sys.journal().unwrap_or_else(|e| {
        early_warnings.push(format!("journal unreadable, treated as missing: {e}"));
        None
    });
    // Only a journal for this Hyprland says anything about its state; an
    // older one is from before a restart, which loaded the config afresh.
    let ours = journal.filter(|j| j.instance == instance);
    let cut_off = ours.as_ref().is_some_and(|j| !j.done);
    let from = ours
        .as_ref()
        .and_then(|j| if j.done { Some(j.mode) } else { j.from });
    let settled = ours.as_ref().is_some_and(|j| j.done && j.mode == wanted);

    let mut run = Run {
        sys,
        journal: Journal {
            instance: instance.clone(),
            mode: wanted,
            from,
            done: false,
        },
        journal_written: false,
        actions: Vec::new(),
        warnings: Vec::new(),
    };
    for w in early_warnings {
        run.warn(w);
    }

    // 2. Desk programs go before the desk layout.
    if !wanted.desk_programs() {
        match run.sys.is_active(set.desk_target) {
            Ok(true) => {
                run.begin()?;
                match run.sys.stop(set.desk_target) {
                    Ok(()) => run.did(format!("stopped {}", set.desk_target)),
                    Err(e) => run.warn(format!("stopping {}: {e}", set.desk_target)),
                }
            }
            Ok(false) => {}
            Err(e) => run.warn(format!("cannot tell if {} runs: {e}", set.desk_target)),
        }
    }

    // 3. The profile link.
    let profile = set.profiles_root.join(wanted.profile());
    let mut reload = cut_off;
    match run.sys.link()? {
        Link::Points(p) if p == profile => {}
        Link::NotALink => run.warn(format!(
            "the xx/active profile link is not a symlink; left alone, so the {} profile is not loaded",
            wanted.profile()
        )),
        _ => {
            if !run.sys.profile_exists(&profile) {
                run.warn(format!(
                    "{} has no init.lua; Hyprland will fall back to the handset profile",
                    profile.display()
                ));
            }
            run.begin()?;
            run.sys.set_link(&profile)?;
            run.did(format!("xx/active -> {}", profile.display()));
            reload = true;
        }
    }

    // 4. The mode file. A missing file reads as handset, so writing it the
    //    first time in handset mode changes nothing Hyprland sees.
    let current = run.sys.mode_file()?;
    if current.as_deref() != Some(mode_text(wanted).as_str()) {
        let seen = current.as_deref().map_or(Mode::Handset, parse_mode_file);
        run.begin()?;
        run.sys.set_mode_file(wanted)?;
        run.did(format!("mode file: {wanted}"));
        if seen != wanted {
            reload = true;
        }
    }

    // 5. Reload.
    if reload {
        run.begin()?;
        run.sys.reload()?;
        run.did("reloaded Hyprland".into());
    }

    // 6. Desk programs.
    if wanted.desk_programs() {
        match run.sys.is_active(set.desk_target) {
            Ok(true) => {}
            Ok(false) => {
                run.begin()?;
                match run.sys.start(set.desk_target) {
                    Ok(()) => run.did(format!("started {}", set.desk_target)),
                    Err(e) => run.warn(format!("starting {}: {e}", set.desk_target)),
                }
            }
            Err(e) => run.warn(format!("cannot tell if {} runs: {e}", set.desk_target)),
        }
    }

    // 7. Docking: bring the windows to the monitor.
    if wanted == Mode::Desk && from != Some(Mode::Desk) {
        move_workspaces(&mut run, &outputs, set.rules)?;
    }

    // 8. Done.
    if run.journal_written || !settled {
        run.journal.done = true;
        let j = run.journal.clone();
        run.sys.set_journal(&j)?;
    }

    Ok(Report {
        instance,
        mode: wanted,
        outputs,
        keyboards,
        actions: run.actions,
        warnings: run.warnings,
    })
}

#[cfg(test)]
pub mod tests {
    use super::*;
    use crate::system::Workspace;
    use std::collections::BTreeSet;
    use std::path::PathBuf;

    pub const ROOT: &str = "/usr/share/xx-os/hypr";
    pub const TARGET: &str = "xx-desk.target";

    /// A whole fake session: Hyprland, the user manager, input devices and
    /// xx-dock's files, with a switch to make the n-th change fail (which
    /// is what a kill just before it looks like).
    #[derive(Debug, Clone)]
    pub struct World {
        pub instance: Option<String>,
        pub monitors: Vec<Output>,
        pub workspaces: Vec<Workspace>,
        pub keyboards: Vec<String>,
        pub active_units: BTreeSet<String>,
        pub link: Link,
        pub mode_file: Option<String>,
        pub journal: Option<Journal>,
        pub profiles: BTreeSet<PathBuf>,
        /// What Hyprland loaded at its last (re)load: profile and mode.
        pub loaded: (Option<PathBuf>, Mode),
        /// Every change, in order.
        pub changes: Vec<String>,
        /// Kill the process just before the change with this index: that
        /// change and every later one fail.
        pub fail_at: Option<usize>,
        pub dead: bool,
        pub fail_monitors: bool,
        pub fail_start: bool,
        pub fail_moves: bool,
    }

    impl Default for World {
        fn default() -> Self {
            Self::new()
        }
    }

    impl World {
        pub fn new() -> Self {
            let mut panel = Output::new(0, "DSI-1");
            panel.active_workspace = Some(1);
            panel.focused = true;
            let profiles = ["handset", "desk"]
                .iter()
                .map(|p| Path::new(ROOT).join(p))
                .collect();
            World {
                instance: Some("hash_1000_1".into()),
                monitors: vec![panel],
                workspaces: vec![Workspace {
                    id: 1,
                    name: "1".into(),
                    monitor: "DSI-1".into(),
                    windows: 0,
                }],
                keyboards: vec![],
                active_units: BTreeSet::new(),
                link: Link::Points(Path::new(ROOT).join("handset")),
                mode_file: None,
                journal: None,
                profiles,
                loaded: (Some(Path::new(ROOT).join("handset")), Mode::Handset),
                changes: vec![],
                fail_at: None,
                dead: false,
                fail_monitors: false,
                fail_start: false,
                fail_moves: false,
            }
        }

        fn change(&mut self, what: String) -> Result<(), Error> {
            if self.fail_at == Some(self.changes.len()) {
                self.dead = true;
            }
            if self.dead {
                return Err(Error::Command(format!("killed before {what}")));
            }
            self.changes.push(what);
            Ok(())
        }

        pub fn plug(&mut self, name: &str) {
            let id = self.monitors.iter().map(|m| m.id).max().unwrap_or(-1) + 1;
            let ws = 100 + id;
            let mut m = Output::new(id, name);
            m.active_workspace = Some(ws);
            self.monitors.push(m);
            self.workspaces.push(Workspace {
                id: ws,
                name: ws.to_string(),
                monitor: name.into(),
                windows: 0,
            });
        }

        pub fn unplug(&mut self, name: &str) {
            self.monitors.retain(|m| m.name != name);
            // Hyprland moves the workspaces to a remaining monitor.
            for w in &mut self.workspaces {
                if w.monitor == name {
                    w.monitor = "DSI-1".into();
                }
            }
        }

        pub fn add_window(&mut self, ws: i64) {
            if let Some(w) = self.workspaces.iter_mut().find(|w| w.id == ws) {
                w.windows += 1;
            } else {
                self.workspaces.push(Workspace {
                    id: ws,
                    name: ws.to_string(),
                    monitor: "DSI-1".into(),
                    windows: 1,
                });
            }
        }

        fn link_target(&self) -> Option<PathBuf> {
            match &self.link {
                Link::Points(p) => Some(p.clone()),
                _ => None,
            }
        }

        /// What the session shows now, given what it loaded.
        pub fn assert_usable(&self) {
            let (profile, _) = &self.loaded;
            if let Some(p) = profile {
                assert!(self.profiles.contains(p), "loaded a missing profile {p:?}");
            }
            if let Link::Points(p) = &self.link {
                assert!(self.profiles.contains(p), "link to nowhere: {p:?}");
            }
        }

        /// The session fully matches `mode`.
        pub fn assert_converged(&self, mode: Mode) {
            let profile = Path::new(ROOT).join(mode.profile());
            assert_eq!(self.link, Link::Points(profile.clone()), "link");
            assert_eq!(
                self.mode_file.as_deref(),
                Some(mode_text(mode).as_str()),
                "mode file"
            );
            assert_eq!(self.loaded, (Some(profile), mode), "loaded config");
            assert_eq!(
                self.active_units.contains(TARGET),
                mode == Mode::Desk,
                "desk target"
            );
            let j = self.journal.as_ref().expect("journal");
            assert!(j.done && j.mode == mode, "journal {j:?}");
            if mode == Mode::Desk {
                let stuck: Vec<_> = self
                    .workspaces
                    .iter()
                    .filter(|w| w.id > 0 && w.windows > 0 && w.monitor == "DSI-1")
                    .collect();
                assert!(stuck.is_empty(), "windows left on the panel: {stuck:?}");
            }
        }
    }

    impl Compositor for World {
        fn instance(&mut self) -> Result<String, Error> {
            self.instance
                .clone()
                .ok_or_else(|| Error::NoInstance("fake".into()))
        }
        fn monitors(&mut self) -> Result<Vec<Output>, Error> {
            if self.fail_monitors {
                return Err(Error::Command("fake monitors failed".into()));
            }
            Ok(self.monitors.clone())
        }
        fn workspaces(&mut self) -> Result<Vec<Workspace>, Error> {
            Ok(self.workspaces.clone())
        }
        fn reload(&mut self) -> Result<(), Error> {
            self.change("reload".into())?;
            let mode = self
                .mode_file
                .as_deref()
                .map_or(Mode::Handset, parse_mode_file);
            let profile = self.link_target().filter(|p| self.profiles.contains(p));
            let profile = profile.or_else(|| Some(Path::new(ROOT).join("handset")));
            self.loaded = (profile, mode);
            Ok(())
        }
        fn move_workspace(&mut self, id: i64, monitor: &str) -> Result<(), Error> {
            self.change(format!("move {id} {monitor}"))?;
            if self.fail_moves {
                return Err(Error::Command("fake move failed".into()));
            }
            if let Some(w) = self.workspaces.iter_mut().find(|w| w.id == id) {
                w.monitor = monitor.into();
            }
            Ok(())
        }
    }

    impl Units for World {
        fn is_active(&mut self, unit: &str) -> Result<bool, Error> {
            Ok(self.active_units.contains(unit))
        }
        fn start(&mut self, unit: &str) -> Result<(), Error> {
            self.change(format!("start {unit}"))?;
            if self.fail_start {
                return Err(Error::Command("fake start failed".into()));
            }
            self.active_units.insert(unit.into());
            Ok(())
        }
        fn stop(&mut self, unit: &str) -> Result<(), Error> {
            self.change(format!("stop {unit}"))?;
            self.active_units.remove(unit);
            Ok(())
        }
    }

    impl Keyboards for World {
        fn keyboards(&mut self) -> Result<Vec<String>, Error> {
            Ok(self.keyboards.clone())
        }
    }

    impl Files for World {
        fn link(&mut self) -> Result<Link, Error> {
            Ok(self.link.clone())
        }
        fn set_link(&mut self, target: &Path) -> Result<(), Error> {
            self.change(format!("link {}", target.display()))?;
            self.link = Link::Points(target.into());
            Ok(())
        }
        fn profile_exists(&mut self, target: &Path) -> bool {
            self.profiles.contains(target)
        }
        fn mode_file(&mut self) -> Result<Option<String>, Error> {
            Ok(self.mode_file.clone())
        }
        fn set_mode_file(&mut self, mode: Mode) -> Result<(), Error> {
            self.change(format!("mode {mode}"))?;
            self.mode_file = Some(mode_text(mode));
            Ok(())
        }
        fn journal(&mut self) -> Result<Option<Journal>, Error> {
            Ok(self.journal.clone())
        }
        fn set_journal(&mut self, journal: &Journal) -> Result<(), Error> {
            let state = if journal.done { "done" } else { "pending" };
            self.change(format!("journal {state} {}", journal.mode))?;
            self.journal = Some(journal.clone());
            Ok(())
        }
        fn set_status(&mut self, _json: &str) -> Result<(), Error> {
            Ok(())
        }
    }

    pub fn settings(rules: &OutputRules) -> Settings<'_> {
        Settings {
            rules,
            profiles_root: Path::new(ROOT),
            desk_target: TARGET,
        }
    }

    fn run(w: &mut World) -> Result<Report, Error> {
        let rules = OutputRules::default();
        reconcile(w, &settings(&rules))
    }

    /// Changes made by a run that are not journal writes.
    fn effects(w: &World, since: usize) -> Vec<String> {
        w.changes
            .get(since..)
            .unwrap_or(&[])
            .iter()
            .filter(|c| !c.starts_with("journal"))
            .cloned()
            .collect()
    }

    #[test]
    fn first_start_in_handset_does_not_reload() {
        let mut w = World::new();
        let r = run(&mut w).unwrap();
        assert_eq!(r.mode, Mode::Handset);
        assert_eq!(effects(&w, 0), ["mode handset"]);
        w.assert_converged(Mode::Handset);
    }

    #[test]
    fn dock_and_undock() {
        let mut w = World::new();
        run(&mut w).unwrap();
        w.add_window(1);
        w.add_window(2);
        w.plug("HDMI-A-1");
        let n = w.changes.len();
        let r = run(&mut w).unwrap();
        assert_eq!(r.mode, Mode::Desk);
        assert_eq!(
            effects(&w, n),
            [
                "link /usr/share/xx-os/hypr/desk",
                "mode desk",
                "reload",
                "start xx-desk.target",
                "move 2 HDMI-A-1",
                "move 1 HDMI-A-1", // the focused one last
            ]
        );
        w.assert_converged(Mode::Desk);

        w.unplug("HDMI-A-1");
        let n = w.changes.len();
        run(&mut w).unwrap();
        assert_eq!(
            effects(&w, n),
            [
                "stop xx-desk.target",
                "link /usr/share/xx-os/hypr/handset",
                "mode handset",
                "reload"
            ]
        );
        w.assert_converged(Mode::Handset);
    }

    #[test]
    fn keyboard_mode_keeps_the_handset_link() {
        let mut w = World::new();
        run(&mut w).unwrap();
        w.keyboards = vec!["kb".into()];
        let n = w.changes.len();
        run(&mut w).unwrap();
        assert_eq!(effects(&w, n), ["mode keyboard", "reload"]);
        w.assert_converged(Mode::Keyboard);
        // Monitor on top of the keyboard: desk.
        w.plug("DP-1");
        run(&mut w).unwrap();
        w.assert_converged(Mode::Desk);
        // Monitor off, keyboard still there: back to keyboard.
        w.unplug("DP-1");
        run(&mut w).unwrap();
        w.assert_converged(Mode::Keyboard);
    }

    #[test]
    fn idempotent() {
        for setup in 0..3 {
            let mut w = World::new();
            match setup {
                1 => w.keyboards = vec!["kb".into()],
                2 => {
                    w.add_window(1);
                    w.plug("HDMI-A-1");
                }
                _ => {}
            }
            let first = run(&mut w).unwrap();
            let n = w.changes.len();
            for _ in 0..5 {
                let again = run(&mut w).unwrap();
                assert!(again.actions.is_empty(), "{:?}", again.actions);
                assert_eq!(again.mode, first.mode);
            }
            assert_eq!(
                w.changes.len(),
                n,
                "no writes at all once settled: {:?}",
                w.changes.get(n..)
            );
        }
    }

    #[test]
    fn only_the_difference_is_applied() {
        let mut w = World::new();
        w.plug("HDMI-A-1");
        run(&mut w).unwrap();
        // Someone stopped the target: only that is fixed, no reload.
        w.active_units.clear();
        let n = w.changes.len();
        run(&mut w).unwrap();
        assert_eq!(effects(&w, n), ["start xx-desk.target"]);
        // Someone pointed the link elsewhere: link and reload, nothing else.
        w.link = Link::Points(Path::new(ROOT).join("handset"));
        let n = w.changes.len();
        run(&mut w).unwrap();
        assert_eq!(
            effects(&w, n),
            ["link /usr/share/xx-os/hypr/desk", "reload"]
        );
        // Same mode written as JSON: rewritten to the canonical form, no
        // reload (Hyprland already reads it as desk).
        w.mode_file = Some("{\"mode\":\"desk\"}".into());
        let n = w.changes.len();
        run(&mut w).unwrap();
        assert_eq!(effects(&w, n), ["mode desk"]);
        w.assert_converged(Mode::Desk);
    }

    /// Every transition, cut off before each of its changes in turn, then
    /// run again from scratch: the session stays usable throughout and
    /// always converges.
    #[test]
    fn crash_recovery_at_every_step() {
        type Setup = fn(&mut World);
        let handset: Setup = |_| {};
        let keyboard: Setup = |w| w.keyboards = vec!["kb".into()];
        let desk: Setup = |w| {
            w.plug("HDMI-A-1");
        };
        let desk_kb: Setup = |w| {
            w.plug("HDMI-A-1");
            w.keyboards = vec!["kb".into()];
        };
        let states: [(Setup, Mode); 4] = [
            (handset, Mode::Handset),
            (keyboard, Mode::Keyboard),
            (desk, Mode::Desk),
            (desk_kb, Mode::Desk),
        ];
        let mut cases = 0;
        for (from_setup, from_mode) in states {
            for (to_setup, to_mode) in states {
                for k in 0.. {
                    // A settled session in the first state.
                    let mut w = World::new();
                    from_setup(&mut w);
                    w.add_window(1);
                    w.add_window(3);
                    run(&mut w).unwrap();
                    w.assert_converged(from_mode);
                    // The hardware changes to the second state.
                    let mut next = World::new();
                    to_setup(&mut next);
                    w.monitors = next.monitors.clone();
                    for nw in next.workspaces.iter().filter(|nw| nw.id >= 100) {
                        if !w.workspaces.iter().any(|x| x.id == nw.id) {
                            w.workspaces.push(nw.clone());
                        }
                    }
                    for x in &mut w.workspaces {
                        if !w.monitors.iter().any(|m| m.name == x.monitor) {
                            x.monitor = "DSI-1".into();
                        }
                    }
                    w.keyboards = next.keyboards.clone();
                    // Killed before change k.
                    let n = w.changes.len();
                    w.fail_at = Some(n + k);
                    let cut = run(&mut w);
                    w.assert_usable();
                    let finished = !w.dead;
                    w.fail_at = None;
                    w.dead = false;
                    // A new process.
                    let r = run(&mut w).unwrap();
                    assert_eq!(r.mode, to_mode);
                    w.assert_usable();
                    w.assert_converged(to_mode);
                    // And then it is quiet.
                    let m = w.changes.len();
                    run(&mut w).unwrap();
                    assert_eq!(w.changes.len(), m, "{from_mode}->{to_mode} k={k}");
                    cases += 1;
                    if finished {
                        assert!(cut.is_ok());
                        break;
                    }
                }
            }
        }
        assert!(cases > 40, "{cases}");
    }

    #[test]
    fn failed_monitor_query_changes_nothing() {
        let mut w = World::new();
        w.plug("HDMI-A-1");
        run(&mut w).unwrap();
        w.fail_monitors = true;
        let n = w.changes.len();
        assert!(run(&mut w).is_err());
        assert_eq!(w.changes.len(), n);
        w.assert_converged(Mode::Desk);
    }

    #[test]
    fn no_instance_changes_nothing() {
        let mut w = World::new();
        w.instance = None;
        assert!(matches!(run(&mut w), Err(Error::NoInstance(_))));
        assert!(w.changes.is_empty());
    }

    #[test]
    fn hyprland_restart_reapplies() {
        let mut w = World::new();
        w.add_window(2);
        w.plug("HDMI-A-1");
        run(&mut w).unwrap();
        // Hyprland restarts: new signature; the session script put the link
        // back to handset and Hyprland loaded that.
        w.instance = Some("hash_2000_1".into());
        w.link = Link::Points(Path::new(ROOT).join("handset"));
        w.loaded = (Some(Path::new(ROOT).join("handset")), Mode::Desk);
        w.active_units.clear();
        for x in &mut w.workspaces {
            x.monitor = "DSI-1".into();
        }
        run(&mut w).unwrap();
        w.assert_converged(Mode::Desk);
        assert_eq!(
            w.journal.as_ref().map(|j| j.instance.as_str()),
            Some("hash_2000_1")
        );
    }

    #[test]
    fn restarted_daemon_does_not_move_again() {
        let mut w = World::new();
        w.plug("HDMI-A-1");
        run(&mut w).unwrap();
        // The user puts a window back on the panel while docked.
        w.add_window(1);
        let n = w.changes.len();
        run(&mut w).unwrap();
        assert_eq!(effects(&w, n), Vec::<String>::new());
    }

    #[test]
    fn a_real_directory_is_left_alone() {
        let mut w = World::new();
        w.link = Link::NotALink;
        w.plug("HDMI-A-1");
        let r = run(&mut w).unwrap();
        assert_eq!(w.link, Link::NotALink);
        assert!(!r.warnings.is_empty());
        assert!(w.active_units.contains(TARGET));
        // Quiet afterwards, apart from the warning.
        let n = w.changes.len();
        run(&mut w).unwrap();
        assert_eq!(w.changes.len(), n);
    }

    #[test]
    fn missing_profile_is_a_warning() {
        let mut w = World::new();
        w.profiles.remove(&Path::new(ROOT).join("desk"));
        w.plug("HDMI-A-1");
        let r = run(&mut w).unwrap();
        assert!(
            r.warnings.iter().any(|x| x.contains("init.lua")),
            "{:?}",
            r.warnings
        );
        assert_eq!(w.link, Link::Points(Path::new(ROOT).join("desk")));
        assert_eq!(w.loaded.0, Some(Path::new(ROOT).join("handset")));
    }

    #[test]
    fn target_failure_is_retried_later() {
        let mut w = World::new();
        w.plug("HDMI-A-1");
        w.fail_start = true;
        let r = run(&mut w).unwrap();
        assert!(!r.warnings.is_empty());
        assert!(w.journal.as_ref().is_some_and(|j| j.done));
        w.fail_start = false;
        let n = w.changes.len();
        run(&mut w).unwrap();
        assert_eq!(effects(&w, n), ["start xx-desk.target"]);
        w.assert_converged(Mode::Desk);
    }

    #[test]
    fn failed_moves_are_not_retried_forever() {
        let mut w = World::new();
        w.add_window(1);
        w.plug("HDMI-A-1");
        w.fail_moves = true;
        let r = run(&mut w).unwrap();
        assert_eq!(r.warnings.len(), 1);
        let n = w.changes.len();
        run(&mut w).unwrap();
        assert_eq!(w.changes.len(), n);
    }

    #[test]
    fn special_and_empty_workspaces_stay() {
        let mut w = World::new();
        w.workspaces.push(Workspace {
            id: -98,
            name: "special:magic".into(),
            monitor: "DSI-1".into(),
            windows: 2,
        });
        w.workspaces.push(Workspace {
            id: 4,
            name: "4".into(),
            monitor: "DSI-1".into(),
            windows: 0,
        });
        w.plug("HDMI-A-1");
        let n = w.changes.len();
        run(&mut w).unwrap();
        assert!(!effects(&w, n).iter().any(|c| c.starts_with("move")));
    }

    #[test]
    fn several_monitors_lowest_id_wins() {
        let mut w = World::new();
        w.add_window(5);
        w.plug("DP-1");
        w.plug("HDMI-A-1");
        run(&mut w).unwrap();
        assert!(
            w.changes.iter().any(|c| c == "move 5 DP-1"),
            "{:?}",
            w.changes
        );
    }
}
