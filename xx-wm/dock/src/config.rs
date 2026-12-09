// SPDX-License-Identifier: MPL-2.0
//! `config.toml`. Every key is optional; a missing file means the defaults,
//! and a bad value falls back to its default with a warning, so a typo never
//! stops the dock from working.
use std::fmt;
use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::mode::OutputRules;

/// What the phone's own screen does while docked (design §4.2). Stored and
/// shown in the status only; the trackpad surface and the second-screen
/// layout are other work.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PhoneScreen {
    Trackpad,
    SecondScreen,
    Off,
}

impl PhoneScreen {
    pub fn as_str(&self) -> &'static str {
        match self {
            PhoneScreen::Trackpad => "trackpad",
            PhoneScreen::SecondScreen => "second-screen",
            PhoneScreen::Off => "off",
        }
    }

    pub fn parse(s: &str) -> Option<Self> {
        match s {
            "trackpad" => Some(PhoneScreen::Trackpad),
            "second-screen" => Some(PhoneScreen::SecondScreen),
            "off" => Some(PhoneScreen::Off),
            _ => None,
        }
    }
}

impl fmt::Display for PhoneScreen {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Config {
    pub outputs: OutputRules,
    /// Keyboards that never count: `vvvv:pppp` ids or name substrings. Added
    /// to the built-in security-key list, not in place of it.
    pub ignored_keyboards: Vec<String>,
    /// Use the built-in security-key list ([`crate::keyboard::SECURITY_KEY_IDS`]
    /// and [`crate::keyboard::SECURITY_KEY_NAMES`]).
    pub ignore_security_keys: bool,
    pub debounce: Duration,
    /// How often to reconcile with no event, as a safety net. Zero: never.
    pub resync: Duration,
    pub phone_screen: PhoneScreen,
    /// Where the `handset` and `desk` profile directories live.
    pub profiles_root: PathBuf,
    pub desk_target: String,
    /// Listen for kernel/udev input hot-plug events.
    pub watch_udev: bool,
    pub hyprctl: String,
    pub systemctl: String,
    /// The time limit for one `hyprctl` or `systemctl` call.
    pub command_timeout: Duration,
    pub sysfs: PathBuf,
    pub udev_data: PathBuf,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            outputs: OutputRules::default(),
            ignored_keyboards: Vec::new(),
            ignore_security_keys: true,
            debounce: Duration::from_millis(1000),
            resync: Duration::from_secs(120),
            phone_screen: PhoneScreen::Trackpad,
            profiles_root: PathBuf::from("/usr/share/xx-os/hypr"),
            desk_target: "xx-desk.target".into(),
            watch_udev: true,
            hyprctl: "hyprctl".into(),
            systemctl: "systemctl".into(),
            command_timeout: Duration::from_secs(10),
            sysfs: PathBuf::from("/sys"),
            udev_data: PathBuf::from("/run/udev/data"),
        }
    }
}

const MAX_DEBOUNCE_MS: i64 = 60_000;
const MAX_RESYNC_S: i64 = 86_400;

/// A unit name `systemctl` will take as a name and not an option or a path.
pub fn valid_unit(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 255
        && !name.starts_with('-')
        && name.contains('.')
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b":-_.\\@".contains(&b))
}

fn valid_program(name: &str) -> bool {
    !name.is_empty() && !name.starts_with('-') && !name.contains('\0')
}

struct Reader {
    warnings: Vec<String>,
}

impl Reader {
    fn warn(&mut self, key: &str, what: &str) {
        self.warnings
            .push(format!("{key}: {what}; using the default"));
    }

    fn strings(&mut self, key: &str, v: &toml::Value) -> Option<Vec<String>> {
        let Some(arr) = v.as_array() else {
            self.warn(key, "not a list of strings");
            return None;
        };
        let mut out = Vec::with_capacity(arr.len());
        for item in arr {
            match item.as_str() {
                Some(s) if !s.is_empty() => out.push(s.to_owned()),
                _ => {
                    self.warn(key, "not a list of non-empty strings");
                    return None;
                }
            }
        }
        Some(out)
    }

    fn int(&mut self, key: &str, v: &toml::Value, max: i64) -> Option<u64> {
        match v.as_integer() {
            Some(n) if (0..=max).contains(&n) => u64::try_from(n).ok(),
            _ => {
                self.warn(key, &format!("not a whole number from 0 to {max}"));
                None
            }
        }
    }

    fn string(&mut self, key: &str, v: &toml::Value) -> Option<String> {
        match v.as_str() {
            Some(s) if !s.is_empty() => Some(s.to_owned()),
            _ => {
                self.warn(key, "not a non-empty string");
                None
            }
        }
    }

    fn path(&mut self, key: &str, v: &toml::Value) -> Option<PathBuf> {
        let s = self.string(key, v)?;
        if Path::new(&s).is_absolute() {
            Some(PathBuf::from(s))
        } else {
            self.warn(key, "not an absolute path");
            None
        }
    }
}

impl Config {
    /// Parses config text. Returns the config and the warnings to log.
    pub fn parse(text: &str) -> (Config, Vec<String>) {
        let mut cfg = Config::default();
        let mut r = Reader {
            warnings: Vec::new(),
        };
        let table: toml::Table = match text.parse() {
            Ok(t) => t,
            Err(e) => {
                r.warnings.push(format!(
                    "not valid TOML, using all defaults: {}",
                    crate::error::preview(&e.to_string())
                ));
                return (cfg, r.warnings);
            }
        };
        for (key, v) in &table {
            match key.as_str() {
                "internal_outputs" => {
                    if let Some(x) = r.strings(key, v) {
                        cfg.outputs.internal = x;
                    }
                }
                "ignored_outputs" => {
                    if let Some(x) = r.strings(key, v) {
                        cfg.outputs.ignored = x;
                    }
                }
                "ignored_keyboards" => {
                    if let Some(x) = r.strings(key, v) {
                        cfg.ignored_keyboards = x;
                    }
                }
                "ignore_security_keys" => match v.as_bool() {
                    Some(b) => cfg.ignore_security_keys = b,
                    None => r.warn(key, "not true or false"),
                },
                "debounce_ms" => {
                    if let Some(n) = r.int(key, v, MAX_DEBOUNCE_MS) {
                        cfg.debounce = Duration::from_millis(n);
                    }
                }
                "resync_s" => {
                    if let Some(n) = r.int(key, v, MAX_RESYNC_S) {
                        cfg.resync = Duration::from_secs(n);
                    }
                }
                "command_timeout_ms" => match r.int(key, v, 600_000) {
                    Some(n) if n >= 100 => cfg.command_timeout = Duration::from_millis(n),
                    Some(_) => r.warn(key, "below 100"),
                    None => {}
                },
                "docked_phone_screen" => match v.as_str().and_then(PhoneScreen::parse) {
                    Some(p) => cfg.phone_screen = p,
                    None => r.warn(key, "not \"trackpad\", \"second-screen\" or \"off\""),
                },
                "profiles_root" => {
                    if let Some(p) = r.path(key, v) {
                        cfg.profiles_root = p;
                    }
                }
                "desk_target" => {
                    if let Some(s) = r.string(key, v) {
                        if valid_unit(&s) {
                            cfg.desk_target = s;
                        } else {
                            r.warn(key, "not a unit name");
                        }
                    }
                }
                "watch_udev" => match v.as_bool() {
                    Some(b) => cfg.watch_udev = b,
                    None => r.warn(key, "not true or false"),
                },
                "hyprctl" | "systemctl" => {
                    if let Some(s) = r.string(key, v) {
                        if !valid_program(&s) {
                            r.warn(key, "not a program name");
                        } else if key == "hyprctl" {
                            cfg.hyprctl = s;
                        } else {
                            cfg.systemctl = s;
                        }
                    }
                }
                "paths" => {
                    let Some(paths) = v.as_table() else {
                        r.warn(key, "not a table");
                        continue;
                    };
                    for (pk, pv) in paths {
                        let full = format!("paths.{pk}");
                        match pk.as_str() {
                            "sysfs" => {
                                if let Some(p) = r.path(&full, pv) {
                                    cfg.sysfs = p;
                                }
                            }
                            "udev_data" => {
                                if let Some(p) = r.path(&full, pv) {
                                    cfg.udev_data = p;
                                }
                            }
                            _ => r.warnings.push(format!("{full}: unknown key, ignored")),
                        }
                    }
                }
                _ => r.warnings.push(format!("{key}: unknown key, ignored")),
            }
        }
        (cfg, r.warnings)
    }

    /// Reads `path`. A missing file is the defaults with no warning.
    pub fn load(path: &Path) -> (Config, Vec<String>) {
        match std::fs::read_to_string(path) {
            Ok(text) => {
                let (cfg, warnings) = Config::parse(&text);
                let warnings = warnings
                    .into_iter()
                    .map(|w| format!("{}: {w}", path.display()))
                    .collect();
                (cfg, warnings)
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => (Config::default(), Vec::new()),
            Err(e) => (
                Config::default(),
                vec![format!("{}: {e}; using all defaults", path.display())],
            ),
        }
    }

    /// Every pattern that keeps a device from counting as a keyboard: the
    /// built-in security keys (unless turned off), then `ignored_keyboards`.
    pub fn keyboard_ignore_list(&self) -> Vec<String> {
        let mut out = if self.ignore_security_keys {
            crate::keyboard::security_key_patterns()
        } else {
            Vec::new()
        };
        out.extend(self.ignored_keyboards.iter().cloned());
        out
    }

    /// The effective config as TOML, for `xx-dock config`.
    pub fn to_toml(&self) -> String {
        let list = |v: &[String]| {
            let items: Vec<String> = v.iter().map(|s| toml_string(s)).collect();
            format!("[{}]", items.join(", "))
        };
        let s = toml_string;
        let p = |v: &Path| toml_string(&v.to_string_lossy());
        format!(
            "internal_outputs = {}\nignored_outputs = {}\nignored_keyboards = {}\n\
             ignore_security_keys = {}\ndebounce_ms = {}\nresync_s = {}\ncommand_timeout_ms = {}\n\
             docked_phone_screen = {}\nprofiles_root = {}\ndesk_target = {}\n\
             watch_udev = {}\nhyprctl = {}\nsystemctl = {}\n\n[paths]\nsysfs = {}\nudev_data = {}\n",
            list(&self.outputs.internal),
            list(&self.outputs.ignored),
            list(&self.ignored_keyboards),
            self.ignore_security_keys,
            self.debounce.as_millis(),
            self.resync.as_secs(),
            self.command_timeout.as_millis(),
            s(self.phone_screen.as_str()),
            p(&self.profiles_root),
            s(&self.desk_target),
            self.watch_udev,
            s(&self.hyprctl),
            s(&self.systemctl),
            p(&self.sysfs),
            p(&self.udev_data),
        )
    }
}

/// A TOML basic string.
pub fn toml_string(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            c if c.is_control() => out.push_str(&format!("\\u{:04X}", u32::from(c))),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

/// Where the config lives: `--config`, else `$XX_DOCK_CONFIG`, else
/// `$XDG_CONFIG_HOME/xx-dock/config.toml` (`~/.config` when unset).
pub fn config_path(arg: Option<&Path>, env: &dyn Fn(&str) -> Option<String>) -> Option<PathBuf> {
    if let Some(p) = arg {
        return Some(p.to_owned());
    }
    if let Some(p) = env("XX_DOCK_CONFIG").filter(|p| !p.is_empty()) {
        return Some(PathBuf::from(p));
    }
    config_home(env).map(|h| h.join("xx-dock/config.toml"))
}

/// `$XDG_CONFIG_HOME`, or `$HOME/.config`. Relative values are ignored, as
/// the XDG spec says.
pub fn config_home(env: &dyn Fn(&str) -> Option<String>) -> Option<PathBuf> {
    if let Some(p) = env("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
    {
        return Some(p);
    }
    env("HOME")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .map(|h| h.join(".config"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn empty_is_default() {
        let (cfg, w) = Config::parse("");
        assert_eq!(cfg, Config::default());
        assert!(w.is_empty());
    }

    #[test]
    fn full_config() {
        let text = r#"
            internal_outputs = ["DSI-1", "DSI-2"]
            ignored_outputs = []
            ignored_keyboards = ["1050:0407", "Yubico"]
            ignore_security_keys = false
            debounce_ms = 250
            resync_s = 0
            command_timeout_ms = 2000
            docked_phone_screen = "second-screen"
            profiles_root = "/tmp/profiles"
            desk_target = "my-desk.target"
            watch_udev = false
            hyprctl = "/opt/bin/hyprctl"
            [paths]
            sysfs = "/tmp/sys"
            udev_data = "/tmp/udev"
        "#;
        let (cfg, w) = Config::parse(text);
        assert!(w.is_empty(), "{w:?}");
        assert_eq!(cfg.outputs.internal, ["DSI-1", "DSI-2"]);
        assert!(cfg.outputs.ignored.is_empty());
        assert_eq!(cfg.ignored_keyboards.len(), 2);
        assert!(!cfg.ignore_security_keys);
        assert_eq!(cfg.keyboard_ignore_list(), ["1050:0407", "Yubico"]);
        assert_eq!(cfg.debounce, Duration::from_millis(250));
        assert_eq!(cfg.resync, Duration::ZERO);
        assert_eq!(cfg.command_timeout, Duration::from_secs(2));
        assert_eq!(cfg.phone_screen, PhoneScreen::SecondScreen);
        assert_eq!(cfg.profiles_root, Path::new("/tmp/profiles"));
        assert_eq!(cfg.desk_target, "my-desk.target");
        assert!(!cfg.watch_udev);
        assert_eq!(cfg.hyprctl, "/opt/bin/hyprctl");
        assert_eq!(cfg.sysfs, Path::new("/tmp/sys"));
        assert_eq!(cfg.udev_data, Path::new("/tmp/udev"));
        // The printed config reads back the same.
        let (again, w) = Config::parse(&cfg.to_toml());
        assert!(w.is_empty(), "{w:?}");
        assert_eq!(again, cfg);
    }

    #[test]
    fn bad_values_fall_back_one_by_one() {
        let text = r#"
            internal_outputs = "DSI-1"
            debounce_ms = -5
            resync_s = 1.5
            command_timeout_ms = 5
            docked_phone_screen = "projector"
            profiles_root = "relative/path"
            desk_target = "--now"
            watch_udev = "yes"
            hyprctl = "-x"
            colour = "blue"
            ignored_keyboards = ["ok", 3]
            ignore_security_keys = "no"
            [paths]
            sysfs = 7
            other = "/x"
        "#;
        let (cfg, w) = Config::parse(text);
        assert_eq!(cfg, Config::default());
        assert_eq!(w.len(), 14, "{w:#?}");
    }

    #[test]
    fn shipped_example_is_the_defaults() {
        let (cfg, w) = Config::parse(include_str!("../config/xx-dock.toml"));
        assert_eq!(w, Vec::<String>::new());
        assert_eq!(cfg, Config::default());
        let (again, w) = Config::parse(&Config::default().to_toml());
        assert!(w.is_empty());
        assert_eq!(again, Config::default());
    }

    #[test]
    fn resync_default_and_off() {
        assert_eq!(Config::default().resync, Duration::from_secs(120));
        let (cfg, w) = Config::parse("resync_s = 0");
        assert!(w.is_empty());
        assert_eq!(cfg.resync, Duration::ZERO);
    }

    #[test]
    fn security_keys_on_by_default_and_added_to() {
        let builtin = crate::keyboard::security_key_patterns();
        assert!(Config::default().ignore_security_keys);
        assert_eq!(Config::default().keyboard_ignore_list(), builtin);
        // ignored_keyboards adds to the built-in list.
        let (cfg, w) = Config::parse(r#"ignored_keyboards = ["046d:c31c", "Macro Pad"]"#);
        assert!(w.is_empty());
        let list = cfg.keyboard_ignore_list();
        assert_eq!(list.len(), builtin.len() + 2);
        assert!(list.starts_with(&builtin));
        assert!(list.ends_with(&["046d:c31c".to_owned(), "Macro Pad".to_owned()]));
        // One key turns the built-in list off; ignored_keyboards still holds.
        let (cfg, w) =
            Config::parse("ignore_security_keys = false\nignored_keyboards = [\"Macro Pad\"]");
        assert!(w.is_empty());
        assert_eq!(cfg.keyboard_ignore_list(), ["Macro Pad"]);
        let (cfg, _) = Config::parse("ignore_security_keys = false");
        assert!(cfg.keyboard_ignore_list().is_empty());
    }

    #[test]
    fn not_toml() {
        let (cfg, w) = Config::parse("this is = = not toml [");
        assert_eq!(cfg, Config::default());
        assert_eq!(w.len(), 1);
    }

    #[test]
    fn toml_strings_round_trip() {
        for s in ["plain", "a\"b", "back\\slash", "tab\there", "ünï"] {
            let t: toml::Table = format!("k = {}", toml_string(s)).parse().unwrap();
            assert_eq!(t["k"].as_str(), Some(s));
        }
    }

    #[test]
    fn units() {
        assert!(valid_unit("xx-desk.target"));
        assert!(valid_unit("foo@bar.service"));
        assert!(!valid_unit("--now"));
        assert!(!valid_unit("xx desk.target"));
        assert!(!valid_unit("../x.target"));
        assert!(!valid_unit("target"));
    }

    #[test]
    fn paths() {
        let env = |k: &str| match k {
            "HOME" => Some("/home/u".to_owned()),
            "XDG_CONFIG_HOME" => Some("relative".to_owned()),
            _ => None,
        };
        assert_eq!(
            config_path(None, &env),
            Some(PathBuf::from("/home/u/.config/xx-dock/config.toml"))
        );
        assert_eq!(
            config_path(Some(Path::new("/c.toml")), &env),
            Some(PathBuf::from("/c.toml"))
        );
        let env2 = |k: &str| match k {
            "XX_DOCK_CONFIG" => Some("/etc/x.toml".to_owned()),
            _ => None,
        };
        assert_eq!(config_path(None, &env2), Some(PathBuf::from("/etc/x.toml")));
        let none = |_: &str| None;
        assert_eq!(config_path(None, &none), None);
    }
}
