// SPDX-License-Identifier: MPL-2.0
//! The side-effect boundary. The reconciler sees the world only through
//! these traits; the real implementations ([`crate::hypr::Hyprctl`],
//! [`crate::systemd::Systemctl`], [`crate::files::RealFiles`]) are thin, and
//! the tests use fakes.
use std::path::PathBuf;

use crate::error::Error;
use crate::mode::{Mode, Output};

/// One Hyprland workspace, as far as docking cares.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Workspace {
    /// Numbered workspaces are positive; special ones are negative.
    pub id: i64,
    pub name: String,
    pub monitor: String,
    pub windows: i64,
}

/// The compositor: Hyprland through `hyprctl`.
pub trait Compositor {
    /// The running instance's signature. An error when none is running.
    fn instance(&mut self) -> Result<String, Error>;
    /// All outputs, disabled ones included.
    fn monitors(&mut self) -> Result<Vec<Output>, Error>;
    fn workspaces(&mut self) -> Result<Vec<Workspace>, Error>;
    /// Re-reads the config (`hyprctl reload`).
    fn reload(&mut self) -> Result<(), Error>;
    /// Moves workspace `id` to monitor `monitor`.
    fn move_workspace(&mut self, id: i64, monitor: &str) -> Result<(), Error>;
}

/// The user's systemd manager.
pub trait Units {
    /// Active or on its way there.
    fn is_active(&mut self, unit: &str) -> Result<bool, Error>;
    fn start(&mut self, unit: &str) -> Result<(), Error>;
    fn stop(&mut self, unit: &str) -> Result<(), Error>;
}

/// The hardware keyboards connected now.
pub trait Keyboards {
    /// Labels of the qualifying keyboards.
    fn keyboards(&mut self) -> Result<Vec<String>, Error>;
}

/// What the `xx/active` profile link is now.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Link {
    Missing,
    Points(PathBuf),
    /// Something other than a symlink sits there (the owner's own config).
    /// xx-dock leaves it alone.
    NotALink,
}

/// The record of the last apply, kept in the runtime dir so a crash
/// mid-switch is noticed by the next start.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Journal {
    /// The Hyprland instance it was applied to.
    pub instance: String,
    /// The mode being applied (pending) or applied (done).
    pub mode: Mode,
    /// The mode applied before this one, if known.
    pub from: Option<Mode>,
    pub done: bool,
}

/// xx-dock's own files.
pub trait Files {
    fn link(&mut self) -> Result<Link, Error>;
    /// Points the link at `target`, atomically.
    fn set_link(&mut self, target: &std::path::Path) -> Result<(), Error>;
    /// Whether a profile directory exists (a missing one is only warned of).
    fn profile_exists(&mut self, target: &std::path::Path) -> bool;
    /// The mode file's raw text, `None` when there is none.
    fn mode_file(&mut self) -> Result<Option<String>, Error>;
    fn set_mode_file(&mut self, mode: Mode) -> Result<(), Error>;
    fn journal(&mut self) -> Result<Option<Journal>, Error>;
    fn set_journal(&mut self, journal: &Journal) -> Result<(), Error>;
    /// The status document (`state.json`).
    fn set_status(&mut self, json: &str) -> Result<(), Error>;
}
