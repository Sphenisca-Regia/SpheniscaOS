# Desk profile (piercing-dots)

The Hyprland profile for the docked desk mode: the owner's piercing-dots desktop
from a pinned commit, plus a small phone overlay. The `xx-desk-piercing` package
(`packaging/xx-desk-piercing/`) installs it. The design is in
`docs/pixel-9-pro-design.md` §4.2 and §4.3.

## Layout contract

| What | Where | Owner |
|---|---|---|
| Entry file | `$XDG_CONFIG_HOME/hypr/hyprland.lua`; it does `require("xx/active")` | hypr-handset lane |
| Mode link | `$XDG_CONFIG_HOME/hypr/xx/active` → `/usr/share/xx-os/hypr/handset` or `/usr/share/xx-os/hypr/desk` | xx-dock (sets it, then `hyprctl reload`) |
| Desk profile | `/usr/share/xx-os/hypr/desk/init.lua` (Lua finds it as `xx/active/init.lua`) | this package |
| Desk programs | `xx-desk.target` (user) | xx-dock defines, starts and stops it |
| Device hook | `/usr/share/xx-os/hypr/device.lua` (optional) | the device package |

Installed tree:

```
/usr/share/xx-os/hypr/desk/
  init.lua          entry: piercing-dots files, then overlay.lua
  overlay.lua       what differs on the phone
  piercing-dots/    dots/hypr/hyprland/ from the pinned commit (hyprland/*.lua, hosts/, scripts/)
  scripts/          resources/.scripts/ from the pinned commit, minus the package and update scripts
  waybar/           dots/waybar/ from the pinned commit
  hyprpaper.conf    dots/hypr/hyprpaper.conf from the pinned commit
/usr/lib/systemd/user/
  xx-desk-waybar.service, xx-desk-wallpaper.service, xx-desk-nm-applet.service
  xx-desk.target.wants/   links to the three units
```

The package rewrites `~/.scripts/` and `~/.config/waybar/` in the copied files to the
paths above, so nothing is read from the user's home that a workstation install would
have put there.

## What the profile may assume

- Hyprland 0.57 or later with the Lua config (`hl`). The profile is loaded at
  compositor start and on every `hyprctl reload`, and Hyprland clears `package.loaded`
  before each reload.
- Session-wide programs are already running and do not restart on a mode change:
  keyring, polkit agent, clipboard daemon, idle, and the export of `WAYLAND_DISPLAY`
  and `HYPRLAND_INSTANCE_SIGNATURE` to the systemd user manager (the desk units need
  both). The profile starts none of them.
- xx-dock starts `xx-desk.target` after it points the link at the desk profile and
  reloads, and stops it when it leaves desk mode.
- The XX-WM lock shows on a logind `lock-session` request (C2). The shell owns
  `org.freedesktop.Notifications` (C3); `notify-send` reaches it.
- `/etc/os-release` need not say anything: the profile pins piercing-dots' host profile
  to `sphenisca` itself (the SpheniscaOS os-release ID).

## What the profile guarantees

- It starts no programs when it loads and registers no `hyprland.start` handler.
  piercing-dots' `execs.lua` is not loaded.
- It restores `package.path` after loading the piercing-dots files.
- It writes no files, and never runs piercing-dots' `install.sh`.
- Binds it changes are unbound first, so each key has one action.

## Device hook

The device package may install `/usr/share/xx-os/hypr/device.lua`:

```lua
return {
    panel = { output = "DSI-1", mode = "preferred", position = "0x0", scale = 3, transform = 0 },
    devices = { { name = "<touchscreen name>", output = "DSI-1" } },
}
```

`panel` is an `hl.monitor` table and `devices` a list of `hl.device` tables; both are
optional. A missing file is normal. If the file fails, the rest of the profile still
loads and Hyprland lists the error among its config errors.

## Overlay

On the phone, compared with piercing-dots:

- **Monitors.** Any monitor gets its preferred mode, with automatic position and
  scale. The panel rule comes from the device hook.
- **Rendering.** Blur and inactive opacity are off until Panthor (M6).
- **Apps.** Binds for apps with no aarch64 package in ALARM start the first one
  present; the chains are in `overlay.lua`, and the table in the design doc §4.3
  lists them.
- **Power.** Power off and suspend go to logind over D-Bus, and the lock bind is
  `loginctl lock-session`.
- **Top bar.** Super+R toggles the `xx-desk-waybar` unit.

Everything else is piercing-dots as it is.
