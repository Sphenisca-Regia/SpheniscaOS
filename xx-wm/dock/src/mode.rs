// SPDX-License-Identifier: MPL-2.0
//! The mode model (design §4.2): a pure function from what is connected to
//! the mode the session should be in.
use std::fmt;

/// The three modes. The words are the mode file's format, shared with the
/// handset profile's `mode.lua` and `xx-hypr-ipc`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Mode {
    /// The phone on its own: XX-WM shell, one app at a time.
    Handset,
    /// A hardware keyboard and no monitor: the handset layout plus the
    /// piercing-dots binds (C1).
    Keyboard,
    /// An external monitor, with or without a keyboard: piercing-dots.
    Desk,
}

impl Mode {
    pub const ALL: [Mode; 3] = [Mode::Handset, Mode::Keyboard, Mode::Desk];

    pub fn as_str(&self) -> &'static str {
        match self {
            Mode::Handset => "handset",
            Mode::Keyboard => "keyboard",
            Mode::Desk => "desk",
        }
    }

    pub fn parse(word: &str) -> Option<Self> {
        match word.trim() {
            "handset" => Some(Mode::Handset),
            "keyboard" => Some(Mode::Keyboard),
            "desk" => Some(Mode::Desk),
            _ => None,
        }
    }

    /// The Hyprland profile directory this mode loads. Keyboard mode keeps
    /// the handset profile; the profile reads the mode file and adds the
    /// desk binds itself.
    pub fn profile(&self) -> &'static str {
        match self {
            Mode::Handset | Mode::Keyboard => "handset",
            Mode::Desk => "desk",
        }
    }

    /// Whether the desk-only programs (`xx-desk.target`) run in this mode.
    pub fn desk_programs(&self) -> bool {
        matches!(self, Mode::Desk)
    }
}

impl fmt::Display for Mode {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// One Hyprland output, as far as the mode cares.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Output {
    pub id: i64,
    pub name: String,
    pub disabled: bool,
    /// The workspace shown on it, when Hyprland reports one.
    pub active_workspace: Option<i64>,
    /// Whether it has keyboard focus.
    pub focused: bool,
}

impl Output {
    pub fn new(id: i64, name: &str) -> Self {
        Self {
            id,
            name: name.to_owned(),
            disabled: false,
            active_workspace: None,
            focused: false,
        }
    }
}

/// Which output names are not external monitors.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OutputRules {
    /// The phone's own panel(s): `DSI-*` on a phone, `eDP-*` on a laptop.
    pub internal: Vec<String>,
    /// Outputs that are not screens at all (`HEADLESS-*`, `FALLBACK`).
    pub ignored: Vec<String>,
}

impl Default for OutputRules {
    fn default() -> Self {
        Self {
            internal: vec!["DSI-*".into(), "eDP-*".into(), "LVDS-*".into()],
            ignored: vec!["HEADLESS-*".into(), "FALLBACK".into()],
        }
    }
}

/// A name pattern: exact, or a prefix when it ends in `*`.
pub fn name_matches(pattern: &str, name: &str) -> bool {
    match pattern.strip_suffix('*') {
        Some(prefix) => name.starts_with(prefix),
        None => pattern == name,
    }
}

impl OutputRules {
    pub fn is_internal(&self, name: &str) -> bool {
        self.internal.iter().any(|p| name_matches(p, name))
    }

    /// Whether `output` is an external monitor: enabled, not the phone's
    /// panel and not a virtual output.
    pub fn is_external(&self, output: &Output) -> bool {
        !output.disabled
            && !output.name.is_empty()
            && !self.is_internal(&output.name)
            && !self.ignored.iter().any(|p| name_matches(p, &output.name))
    }
}

/// The mode for what is connected now (design §4.2).
///
/// * an external monitor: desk, keyboard or not;
/// * a qualifying keyboard and no monitor: keyboard;
/// * anything else: handset.
pub fn decide(outputs: &[Output], keyboards: usize, rules: &OutputRules) -> Mode {
    if outputs.iter().any(|o| rules.is_external(o)) {
        Mode::Desk
    } else if keyboards > 0 {
        Mode::Keyboard
    } else {
        Mode::Handset
    }
}

/// The external monitor workspaces go to on dock: the lowest id, so the
/// choice is stable while several are connected.
pub fn dock_target<'a>(outputs: &'a [Output], rules: &OutputRules) -> Option<&'a Output> {
    outputs
        .iter()
        .filter(|o| rules.is_external(o))
        .min_by(|a, b| a.id.cmp(&b.id).then_with(|| a.name.cmp(&b.name)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn out(id: i64, name: &str) -> Output {
        Output::new(id, name)
    }

    #[test]
    fn words_round_trip() {
        for m in Mode::ALL {
            assert_eq!(Mode::parse(m.as_str()), Some(m));
            assert_eq!(Mode::parse(&format!(" {m}\n")), Some(m));
        }
        assert_eq!(Mode::parse("Desk"), None);
        assert_eq!(Mode::parse(""), None);
    }

    #[test]
    fn profiles() {
        assert_eq!(Mode::Handset.profile(), "handset");
        assert_eq!(Mode::Keyboard.profile(), "handset");
        assert_eq!(Mode::Desk.profile(), "desk");
        assert!(Mode::Desk.desk_programs());
        assert!(!Mode::Keyboard.desk_programs());
    }

    #[test]
    fn mode_table() {
        let rules = OutputRules::default();
        let phone = out(0, "DSI-1");
        let hdmi = out(1, "HDMI-A-1");
        let dp = out(2, "DP-1");
        let headless = out(3, "HEADLESS-2");
        let laptop = out(0, "eDP-1");
        let mut off = out(4, "DP-2");
        off.disabled = true;
        // (outputs, keyboards, expected)
        let table: Vec<(Vec<Output>, usize, Mode)> = vec![
            (vec![], 0, Mode::Handset),
            (vec![phone.clone()], 0, Mode::Handset),
            (vec![phone.clone()], 1, Mode::Keyboard),
            (vec![phone.clone()], 3, Mode::Keyboard),
            (vec![phone.clone(), hdmi.clone()], 0, Mode::Desk),
            (vec![phone.clone(), hdmi.clone()], 1, Mode::Desk),
            (vec![hdmi.clone()], 0, Mode::Desk),
            (vec![phone.clone(), hdmi.clone(), dp.clone()], 2, Mode::Desk),
            (vec![phone.clone(), headless.clone()], 0, Mode::Handset),
            (vec![phone.clone(), headless.clone()], 1, Mode::Keyboard),
            (vec![phone.clone(), off.clone()], 0, Mode::Handset),
            (vec![laptop.clone()], 0, Mode::Handset),
            (vec![laptop.clone(), dp.clone()], 0, Mode::Desk),
            (vec![out(0, "FALLBACK")], 1, Mode::Keyboard),
        ];
        for (outputs, kb, want) in table {
            assert_eq!(decide(&outputs, kb, &rules), want, "{outputs:?} kb={kb}");
        }
    }

    #[test]
    fn internal_names_are_configurable() {
        // A device whose panel is not DSI: say the dev board names it HDMI-A-1.
        let rules = OutputRules {
            internal: vec!["HDMI-A-1".into()],
            ignored: vec![],
        };
        assert_eq!(decide(&[out(0, "HDMI-A-1")], 0, &rules), Mode::Handset);
        assert_eq!(decide(&[out(0, "DSI-1")], 0, &rules), Mode::Desk);
        assert_eq!(
            decide(&[out(0, "HDMI-A-1"), out(1, "DP-3")], 0, &rules),
            Mode::Desk
        );
    }

    #[test]
    fn patterns() {
        assert!(name_matches("DSI-*", "DSI-1"));
        assert!(name_matches("DSI-*", "DSI-"));
        assert!(!name_matches("DSI-*", "xDSI-1"));
        assert!(name_matches("FALLBACK", "FALLBACK"));
        assert!(!name_matches("FALLBACK", "FALLBACK-1"));
        assert!(name_matches("*", "anything"));
    }

    #[test]
    fn dock_target_is_lowest_external() {
        let rules = OutputRules::default();
        let outs = vec![out(0, "DSI-1"), out(5, "DP-1"), out(2, "HDMI-A-1")];
        assert_eq!(
            dock_target(&outs, &rules).map(|o| o.name.as_str()),
            Some("HDMI-A-1")
        );
        assert_eq!(dock_target(&[out(0, "DSI-1")], &rules), None);
    }
}
