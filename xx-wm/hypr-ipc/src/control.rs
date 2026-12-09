// SPDX-License-Identifier: MPL-2.0
//! What the shell asks of Hyprland.
//!
//! Hyprland 0.57's config is Lua, so `dispatch X` runs `return
//! hl.dispatch(X)` and answers `ok` or an error (src/ipc/s1/Commands.cpp,
//! dispatchRequest). Two of its dispatchers are lenient in ways that matter
//! here, so this module checks first:
//!
//! * a window selector that matches nothing makes `hl.dsp.window.close`
//!   do nothing and still answer `ok`: the address is looked up first;
//! * `hl.dsp.dpms` with a monitor name that matches nothing applies to
//!   every monitor: the name is looked up first.
//!
//! Only values this module has checked go into the Lua text (an address
//! is hex, a monitor name is a plain token), so nothing sent can be read
//! as other Lua.
use crate::model::{self, Address, Monitor, Window};
use crate::request::{self, preview, TIMEOUT};
use crate::{Error, Instance};

/// The window list, with the focused window marked.
pub fn windows(inst: &Instance) -> Result<Vec<Window>, Error> {
    let clients = request::json(inst, "clients")?;
    let active = model::active(&request::json(inst, "activewindow")?);
    Ok(model::windows(&clients, active))
}

/// Run one Hyprland dispatcher call, e.g. `hl.dsp.exit()`.
pub fn dispatch(inst: &Instance, call: &str) -> Result<(), Error> {
    let reply = request::raw(inst, &format!("dispatch {call}"), TIMEOUT)?;
    if reply.trim_start().starts_with("ok") {
        Ok(())
    } else {
        Err(Error::Hyprland(preview(&reply)))
    }
}

fn require_window(inst: &Instance, address: Address) -> Result<(), Error> {
    let clients = request::json(inst, "clients")?;
    if model::windows(&clients, None)
        .iter()
        .any(|w| w.address == address)
    {
        Ok(())
    } else {
        Err(Error::NoSuchWindow(address.to_string()))
    }
}

/// The Lua call that focuses a window (switching to its workspace).
pub fn activate_call(address: Address) -> String {
    format!("hl.dsp.focus({{window=\"{}\"}})", address.selector())
}

/// The Lua call that asks a window to close.
pub fn close_call(address: Address) -> String {
    format!("hl.dsp.window.close({{window=\"{}\"}})", address.selector())
}

/// Focus a window: Hyprland switches to its workspace.
pub fn activate(inst: &Instance, address: Address) -> Result<(), Error> {
    require_window(inst, address)?;
    dispatch(inst, &activate_call(address))
}

/// Ask a window to close (the app may refuse or ask first).
pub fn close(inst: &Instance, address: Address) -> Result<(), Error> {
    require_window(inst, address)?;
    dispatch(inst, &close_call(address))
}

/// The Lua call that switches to a numbered workspace.
pub fn workspace_call(id: i64) -> Result<String, Error> {
    if !(1..=i64::from(i32::MAX)).contains(&id) {
        return Err(Error::BadArgument(format!("workspace {id}")));
    }
    Ok(format!("hl.dsp.focus({{workspace={id}}})"))
}

/// Switch to a numbered workspace (created if it does not exist).
pub fn workspace(inst: &Instance, id: i64) -> Result<(), Error> {
    dispatch(inst, &workspace_call(id)?)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Power {
    On,
    Off,
    Toggle,
}

impl Power {
    pub fn parse(text: &str) -> Option<Self> {
        match text {
            "on" => Some(Power::On),
            "off" => Some(Power::Off),
            "toggle" => Some(Power::Toggle),
            _ => None,
        }
    }

    pub fn as_str(&self) -> &'static str {
        match self {
            Power::On => "on",
            Power::Off => "off",
            Power::Toggle => "toggle",
        }
    }
}

/// Whether `name` can be a monitor name: what Hyprland calls outputs
/// (`DSI-1`, `HDMI-A-1`, `HWCOMPOSER-1`, `HEADLESS-2`).
pub fn plain_monitor_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 64
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.'))
}

/// The Lua call that sets screen power.
pub fn power_call(power: Power, monitor: Option<&str>) -> Result<String, Error> {
    match monitor {
        None => Ok(format!("hl.dsp.dpms({{action=\"{}\"}})", power.as_str())),
        Some(name) if plain_monitor_name(name) => Ok(format!(
            "hl.dsp.dpms({{action=\"{}\", monitor=\"{name}\"}})",
            power.as_str()
        )),
        Some(name) => Err(Error::BadArgument(format!("monitor name {name:?}"))),
    }
}

/// All monitors, enabled or not.
pub fn monitors(inst: &Instance) -> Result<Vec<Monitor>, Error> {
    Ok(model::monitors(&request::json(inst, "monitors all")?))
}

/// Screen power for one monitor, or for all of them with `None`.
pub fn set_power(inst: &Instance, power: Power, monitor: Option<&str>) -> Result<(), Error> {
    let call = power_call(power, monitor)?;
    if let Some(name) = monitor {
        if !monitors(inst)?.iter().any(|m| m.name == name) {
            return Err(Error::NoSuchMonitor(name.to_owned()));
        }
    }
    dispatch(inst, &call)
}

/// Whether the session is locked (there is no event for it).
pub fn locked(inst: &Instance) -> Result<bool, Error> {
    let reply = request::json(inst, "locked")?;
    model::locked(&reply).ok_or_else(|| Error::BadReply(format!("locked: {reply}")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn calls() {
        let a = Address::parse("55d1c0a0").unwrap();
        assert_eq!(
            activate_call(a),
            r#"hl.dsp.focus({window="address:0x55d1c0a0"})"#
        );
        assert_eq!(
            close_call(a),
            r#"hl.dsp.window.close({window="address:0x55d1c0a0"})"#
        );
        assert_eq!(workspace_call(3).unwrap(), "hl.dsp.focus({workspace=3})");
        assert!(workspace_call(0).is_err());
        assert!(workspace_call(-99).is_err());
        assert!(workspace_call(1 << 40).is_err());
        assert_eq!(
            power_call(Power::Off, Some("DSI-1")).unwrap(),
            r#"hl.dsp.dpms({action="off", monitor="DSI-1"})"#
        );
        assert_eq!(
            power_call(Power::On, None).unwrap(),
            r#"hl.dsp.dpms({action="on"})"#
        );
        for bad in ["", "a\"b", "x\")hl.dsp.exit(", "a b", "DSI-1\n"] {
            assert!(power_call(Power::On, Some(bad)).is_err(), "{bad:?}");
        }
        assert_eq!(Power::parse("toggle"), Some(Power::Toggle));
        assert_eq!(Power::parse("enable"), None);
    }
}
