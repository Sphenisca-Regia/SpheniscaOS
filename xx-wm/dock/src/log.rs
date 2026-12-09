// SPDX-License-Identifier: MPL-2.0
//! Logging to stderr. Under systemd the `<N>` prefix sets the journal
//! priority (`SyslogLevelPrefix=`, on by default).
use std::io::Write;
use std::sync::atomic::{AtomicBool, Ordering};

static DEBUG: AtomicBool = AtomicBool::new(false);
static PREFIX: AtomicBool = AtomicBool::new(true);

/// Turn debug lines on or off (`XX_DOCK_DEBUG=1`).
pub fn set_debug(on: bool) {
    DEBUG.store(on, Ordering::Relaxed);
}

/// Turn the `<N>` priority prefix on or off (off for interactive use).
pub fn set_prefix(on: bool) {
    PREFIX.store(on, Ordering::Relaxed);
}

pub fn debug_enabled() -> bool {
    DEBUG.load(Ordering::Relaxed)
}

#[derive(Debug, Clone, Copy)]
pub enum Level {
    Error,
    Warn,
    Info,
    Debug,
}

pub fn write(level: Level, msg: &str) {
    if matches!(level, Level::Debug) && !debug_enabled() {
        return;
    }
    let (prio, word) = match level {
        Level::Error => (3, "error"),
        Level::Warn => (4, "warning"),
        Level::Info => (6, "info"),
        Level::Debug => (7, "debug"),
    };
    let mut err = std::io::stderr().lock();
    // A failed write to stderr has nowhere else to go.
    let _ = if PREFIX.load(Ordering::Relaxed) {
        writeln!(err, "<{prio}>{msg}")
    } else {
        writeln!(err, "xx-dock: {word}: {msg}")
    };
}

#[macro_export]
macro_rules! error {
    ($($arg:tt)*) => { $crate::log::write($crate::log::Level::Error, &format!($($arg)*)) };
}
#[macro_export]
macro_rules! warn {
    ($($arg:tt)*) => { $crate::log::write($crate::log::Level::Warn, &format!($($arg)*)) };
}
#[macro_export]
macro_rules! info {
    ($($arg:tt)*) => { $crate::log::write($crate::log::Level::Info, &format!($($arg)*)) };
}
#[macro_export]
macro_rules! debug {
    ($($arg:tt)*) => { $crate::log::write($crate::log::Level::Debug, &format!($($arg)*)) };
}
