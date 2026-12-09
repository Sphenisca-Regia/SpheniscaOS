// SPDX-License-Identifier: MPL-2.0
use std::fmt;
use std::io;

/// Everything that can stop one step of a reconcile. None of these is fatal
/// to the daemon: the reconcile is abandoned and tried again later.
#[derive(Debug)]
pub enum Error {
    /// A file or socket operation failed.
    Io(io::Error),
    /// No Hyprland instance to talk to.
    NoInstance(String),
    /// A helper program (`hyprctl`, `systemctl`) failed or could not run.
    Command(String),
    /// A helper answered with something that could not be read.
    BadReply(String),
    /// A value that cannot be passed on safely.
    BadArgument(String),
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::Io(err) => write!(f, "{err}"),
            Error::NoInstance(why) => write!(f, "no Hyprland instance: {why}"),
            Error::Command(text) => write!(f, "{text}"),
            Error::BadReply(text) => write!(f, "unreadable reply: {text}"),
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

/// The start of a text, on one line, for messages.
pub fn preview(text: &str) -> String {
    let flat: String = text
        .trim()
        .chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .collect();
    let mut out: String = flat.chars().take(160).collect();
    if flat.chars().nth(160).is_some() {
        out.push('…');
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preview_is_one_short_line() {
        assert_eq!(preview("  ok\n"), "ok");
        assert_eq!(preview("a\nb\tc"), "a b c");
        let long = "x".repeat(500);
        assert_eq!(preview(&long).chars().count(), 161);
    }
}
