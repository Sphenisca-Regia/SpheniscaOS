// SPDX-License-Identifier: MPL-2.0
use std::fmt;
use std::io;

/// Everything that can go wrong talking to Hyprland.
#[derive(Debug)]
pub enum Error {
    /// No Hyprland instance to talk to (environment not set).
    NoInstance(&'static str),
    /// The socket could not be reached, or broke.
    Io(io::Error),
    /// Hyprland answered, with an error.
    Hyprland(String),
    /// Hyprland's answer could not be read.
    BadReply(String),
    /// The window is not (or no longer) in Hyprland's list.
    NoSuchWindow(String),
    /// No monitor by that name.
    NoSuchMonitor(String),
    /// The caller passed something that cannot be sent.
    BadArgument(String),
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::NoInstance(why) => write!(f, "no Hyprland instance: {why}"),
            Error::Io(err) => write!(f, "Hyprland socket: {err}"),
            Error::Hyprland(text) => write!(f, "Hyprland: {text}"),
            Error::BadReply(text) => write!(f, "unreadable Hyprland reply: {text}"),
            Error::NoSuchWindow(addr) => write!(f, "no window {addr}"),
            Error::NoSuchMonitor(name) => write!(f, "no monitor {name}"),
            Error::BadArgument(text) => write!(f, "bad argument: {text}"),
        }
    }
}

impl std::error::Error for Error {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Error::Io(err) => Some(err),
            _ => None,
        }
    }
}

impl From<io::Error> for Error {
    fn from(err: io::Error) -> Self {
        Error::Io(err)
    }
}
