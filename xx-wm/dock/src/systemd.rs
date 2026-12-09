// SPDX-License-Identifier: MPL-2.0
//! [`Units`] through `systemctl --user`.
//!
//! Why `systemctl` and not D-Bus (zbus): the calls are three (`is-active`,
//! `start`, `stop`) a few times per dock, `systemctl` is always present
//! where a user manager runs, it is trivially faked on `PATH` in the tests,
//! and zbus would bring an async runtime and a few dozen crates into a
//! daemon that is otherwise four small dependencies.
use std::process::Command;
use std::time::Duration;

use crate::config::valid_unit;
use crate::error::{preview, Error};
use crate::process;
use crate::system::Units;

pub struct Systemctl {
    pub program: String,
    pub timeout: Duration,
}

/// `systemctl is-active` words that mean "up, or coming up". The exit
/// status is not used: it is non-zero for every inactive state.
pub fn active_word(word: &str) -> Option<bool> {
    match word.trim() {
        "active" | "activating" | "reloading" | "refreshing" => Some(true),
        "inactive" | "failed" | "deactivating" | "maintenance" => Some(false),
        _ => None,
    }
}

impl Systemctl {
    fn run(&self, args: &[&str], unit: &str) -> Result<process::Output, Error> {
        if !valid_unit(unit) {
            return Err(Error::BadArgument(format!("unit name {unit:?}")));
        }
        let mut cmd = Command::new(&self.program);
        cmd.arg("--user").args(args).arg(unit);
        process::run(cmd, self.timeout)
    }

    fn change(&self, verb: &str, unit: &str) -> Result<(), Error> {
        let out = self.run(&[verb], unit)?;
        if out.status.success() {
            Ok(())
        } else {
            Err(Error::Command(format!(
                "systemctl --user {verb} {unit}: {}",
                out.describe()
            )))
        }
    }
}

impl Units for Systemctl {
    fn is_active(&mut self, unit: &str) -> Result<bool, Error> {
        let out = self.run(&["is-active"], unit)?;
        active_word(&out.stdout).ok_or_else(|| {
            Error::BadReply(format!(
                "systemctl --user is-active {unit}: {}",
                preview(&format!("{} {}", out.stdout, out.stderr))
            ))
        })
    }

    fn start(&mut self, unit: &str) -> Result<(), Error> {
        self.change("start", unit)
    }

    fn stop(&mut self, unit: &str) -> Result<(), Error> {
        self.change("stop", unit)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn words() {
        assert_eq!(active_word("active\n"), Some(true));
        assert_eq!(active_word("activating"), Some(true));
        assert_eq!(active_word("inactive\n"), Some(false));
        assert_eq!(active_word("failed"), Some(false));
        assert_eq!(active_word(""), None);
        assert_eq!(active_word("Failed to connect to bus"), None);
    }

    #[test]
    fn refuses_odd_unit_names() {
        let mut s = Systemctl {
            program: "/nonexistent".into(),
            timeout: Duration::from_secs(1),
        };
        assert!(matches!(s.start("--now"), Err(Error::BadArgument(_))));
    }
}
