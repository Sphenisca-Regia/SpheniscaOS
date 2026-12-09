// SPDX-License-Identifier: MPL-2.0
//! Hyprland's JSON answers, read leniently: a field that is missing or of
//! the wrong type becomes a default, and an entry without a usable address
//! is skipped. Shapes from src/ipc/s1/Commands.cpp, v0.57.2.
use std::fmt;

use serde_json::{json, Value};

/// A window address. Hyprland prints it as `0x<hex>` in JSON and as bare
/// hex in events; both parse to the same value.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct Address(u64);

impl Address {
    pub fn parse(text: &str) -> Option<Self> {
        let text = text.trim();
        let hex = text
            .strip_prefix("0x")
            .or_else(|| text.strip_prefix("0X"))
            .unwrap_or(text);
        if hex.is_empty() || hex.len() > 16 || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
            return None;
        }
        u64::from_str_radix(hex, 16).ok().map(Address)
    }

    /// The window selector Hyprland's dispatchers take.
    pub fn selector(&self) -> String {
        format!("address:{self}")
    }
}

impl fmt::Display for Address {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "0x{:x}", self.0)
    }
}

/// One window, as the shell needs it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Window {
    pub address: Address,
    /// Hyprland's `class`: the Wayland app id.
    pub app_id: String,
    pub title: String,
    /// The numbered workspace, if the window is on one (special and named
    /// workspaces have no number).
    pub workspace: Option<i64>,
    pub workspace_name: String,
    pub monitor: i64,
    pub floating: bool,
    pub pinned: bool,
    pub focused: bool,
}

impl Window {
    /// The window as the shell's JSON line carries it.
    pub fn to_json(&self) -> Value {
        json!({
            "id": self.address.to_string(),
            "app_id": self.app_id,
            "title": self.title,
            "workspace": self.workspace,
            "workspace_name": self.workspace_name,
            "monitor": self.monitor,
            "floating": self.floating,
            "pinned": self.pinned,
            "focused": self.focused,
        })
    }
}

fn str_of(v: &Value, key: &str) -> String {
    v.get(key)
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned()
}

fn bool_of(v: &Value, key: &str) -> bool {
    v.get(key).and_then(Value::as_bool).unwrap_or(false)
}

/// The address of an object's `address` field.
pub fn address_of(v: &Value) -> Option<Address> {
    v.get("address")
        .and_then(Value::as_str)
        .and_then(Address::parse)
}

/// `j/clients` (an array). Unmapped and hidden windows are left out;
/// `focused` marks the window whose address is `active`.
pub fn windows(clients: &Value, active: Option<Address>) -> Vec<Window> {
    let Some(list) = clients.as_array() else {
        return Vec::new();
    };
    let mut out: Vec<Window> = Vec::with_capacity(list.len());
    for item in list {
        let Some(address) = address_of(item) else {
            continue;
        };
        if item.get("mapped").and_then(Value::as_bool) == Some(false) || bool_of(item, "hidden") {
            continue;
        }
        if out.iter().any(|w| w.address == address) {
            continue;
        }
        let workspace = item.get("workspace").cloned().unwrap_or(Value::Null);
        out.push(Window {
            address,
            app_id: str_of(item, "class"),
            title: str_of(item, "title"),
            workspace: workspace.get("id").and_then(Value::as_i64),
            workspace_name: str_of(&workspace, "name"),
            monitor: item.get("monitor").and_then(Value::as_i64).unwrap_or(-1),
            floating: bool_of(item, "floating"),
            pinned: bool_of(item, "pinned"),
            focused: Some(address) == active,
        });
    }
    out
}

/// `j/activewindow`: `{}` when nothing has focus.
pub fn active(v: &Value) -> Option<Address> {
    address_of(v)
}

/// `j/locked`: `{"locked": bool}`.
pub fn locked(v: &Value) -> Option<bool> {
    v.get("locked").and_then(Value::as_bool)
}

/// One monitor of `j/monitors all`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Monitor {
    pub name: String,
    pub powered: bool,
    pub disabled: bool,
}

pub fn monitors(v: &Value) -> Vec<Monitor> {
    let Some(list) = v.as_array() else {
        return Vec::new();
    };
    list.iter()
        .filter_map(|m| {
            let name = m.get("name").and_then(Value::as_str)?;
            if name.is_empty() {
                return None;
            }
            Some(Monitor {
                name: name.to_owned(),
                powered: bool_of(m, "dpmsStatus"),
                disabled: bool_of(m, "disabled"),
            })
        })
        .collect()
}

/// `j/activeworkspace`: the numbered id, if any.
pub fn workspace_id(v: &Value) -> Option<i64> {
    v.get("id").and_then(Value::as_i64)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn addresses() {
        let a = Address::parse("0x55d1c0a0b2f0").unwrap();
        assert_eq!(Address::parse("55d1c0a0b2f0"), Some(a));
        assert_eq!(Address::parse(" 0X55D1C0A0B2F0\n"), Some(a));
        assert_eq!(a.to_string(), "0x55d1c0a0b2f0");
        assert_eq!(a.selector(), "address:0x55d1c0a0b2f0");
        for bad in [
            "",
            "0x",
            "xyz",
            "0x12345678901234567",
            "0x12 34",
            "-1",
            "0x\"",
            "+1",
        ] {
            assert_eq!(Address::parse(bad), None, "{bad:?}");
        }
    }

    #[test]
    fn client_list() {
        let clients = json!([
            {"address": "0xa1", "mapped": true, "hidden": false, "class": "org.gnome.Calls",
             "title": "Calls", "workspace": {"id": 2, "name": "2"}, "monitor": 0,
             "floating": false, "pinned": false},
            {"address": "0xb2", "class": 7, "workspace": {"name": "special:magic"}},
            {"address": "0xc3", "mapped": false},
            {"address": "0xd4", "hidden": true},
            {"address": "nope"},
            {"title": "no address"},
            "junk",
            {"address": "0xa1", "title": "duplicate"}
        ]);
        let list = windows(&clients, Address::parse("b2"));
        assert_eq!(list.len(), 2);
        assert_eq!(list[0].app_id, "org.gnome.Calls");
        assert_eq!(list[0].workspace, Some(2));
        assert!(!list[0].focused);
        assert_eq!(list[1].app_id, "");
        assert_eq!(list[1].workspace, None);
        assert_eq!(list[1].workspace_name, "special:magic");
        assert_eq!(list[1].monitor, -1);
        assert!(list[1].focused);
        assert!(windows(&json!({"not": "a list"}), None).is_empty());
    }

    #[test]
    fn active_locked_monitors() {
        assert_eq!(active(&json!({})), None);
        assert_eq!(active(&json!({"address": "0x10"})), Address::parse("10"));
        assert_eq!(locked(&json!({"locked": true})), Some(true));
        assert_eq!(locked(&json!({"locked": "yes"})), None);
        let mons = monitors(&json!([{"name": "DSI-1", "dpmsStatus": true}, {"name": ""}, 3]));
        assert_eq!(
            mons,
            vec![Monitor {
                name: "DSI-1".into(),
                powered: true,
                disabled: false
            }]
        );
        assert_eq!(workspace_id(&json!({"id": 4, "name": "4"})), Some(4));
    }
}
