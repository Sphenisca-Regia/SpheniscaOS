# Desk profile (piercing-dots)

The Hyprland profile for the docked desk mode: the owner's piercing-dots desktop
from a pinned commit, plus a small phone overlay and SpheniscaOS' own top bar and
wallpaper. The `xx-desk-piercing` package
(`packaging/xx-desk-piercing/`) installs it. The design is in
`docs/pixel-9-pro-design.md` §4.2 and §4.3.

## Layout contract

| What | Where | Owner |
|---|---|---|
| Entry file | `/usr/share/xx-os/hypr/hyprland.lua`, which the session starts Hyprland on (`--config`); it does `require("xx/active")`. Nothing in `~/.config/hypr` is needed besides the link below | hypr-handset lane |
| Mode link | `$XDG_CONFIG_HOME/hypr/xx/active` → `/usr/share/xx-os/hypr/handset` or `/usr/share/xx-os/hypr/desk` | xx-dock (sets it, then `hyprctl reload`) |
| Desk profile | `/usr/share/xx-os/hypr/desk/init.lua` (Lua finds it as `xx/active/init.lua`) | this package |
| Desk binds | `/usr/share/xx-os/hypr/desk/keybinds.lua`: only `hl.bind` and `hl.gesture`. The desk profile runs it, and the handset profile feeds it in keyboard mode (C1) | this package |
| Desk programs | `xx-desk.target` (user) | xx-dock defines, starts and stops it |
| Device hook | `/usr/share/xx-os/hypr/device.lua` (optional) | the device package |

Installed tree:

```
/usr/share/xx-os/hypr/desk/
  init.lua          entry: piercing-dots files, then overlay.lua
  keybinds.lua      the binds: piercing-dots' keybinds.lua plus the phone's changes
  overlay.lua       what differs on the phone
  piercing-dots/    dots/hypr/hyprland/ from the pinned commit (hyprland/*.lua, hosts/, scripts/)
  scripts/          resources/.scripts/ from the pinned commit, minus the package and update scripts
  waybar/           the desk bar, from this directory: config.jsonc, style.css, power-menu.sh
  hyprpaper.conf    from this directory; points at wallpaper.png
  wallpaper.png     SpheniscaOS' own plain wallpaper (solid #121212, 1920x1080)
/usr/lib/systemd/user/
  xx-desk-waybar.service, xx-desk-wallpaper.service, xx-desk-nm-applet.service
  xx-desk-battery-notify.service, xx-desk-network-notify.service,
  xx-desk-bluetooth-notify.service, xx-desk-workspace-notify.service
  xx-desk.target.wants/   links to the seven units
```

The package rewrites `~/.scripts/` and `~/.config/waybar/` in the copied files to the
paths above, so nothing is read from the user's home that a workstation install would
have put there.

## What the profile may assume

- Hyprland 0.57 or later with the Lua config (`hl`). The profile is loaded at
  compositor start and on every `hyprctl reload`, and Hyprland clears `package.loaded`
  before each reload.
- Session-wide programs are already running and do not restart on a mode change:
  keyring, polkit agent, clipboard history (cliphist runs in every mode, not only
  at the desk), idle, and the export of `WAYLAND_DISPLAY`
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
  piercing-dots' `execs.lua` is not loaded; the programs it would start that the
  desk keeps are units under `xx-desk.target` (see [Notify scripts](#notify-scripts)).
- It does not load piercing-dots' `hyprland.lua`, only the modules under
  `hyprland/` (`init.lua` lists them), so the optional per-machine
  `~/.config/hypr/local.lua` that `hyprland.lua` loads last is never read on the
  phone. The phone's own per-machine lines are the overlay and the device hook.
- It restores `package.path` after loading the piercing-dots files.
- It writes no files, and never runs piercing-dots' `install.sh`.
- Each key is bound once: `keybinds.lua` records piercing-dots' binds, replaces the
  ones the phone changes, then binds them. Nothing is unbound.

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
  present; the chains are in `keybinds.lua`, and the table in the design doc §4.3
  lists them.
- **Power.** Power off and suspend go to logind over D-Bus, and the lock bind is
  `loginctl lock-session`.
- **Top bar.** Super+R toggles the `xx-desk-waybar` unit (desk mode only).
- **Touch keys.** piercing-dots binds `XF86RotationLockToggle` and `XF86ScreenSaver`
  to `touch-gestures.sh rotation-lock` and `keyboard`. The phone binds neither, in
  either mode: the script is not started (see [Notify scripts](#notify-scripts)), so
  rotation lock would only flip a flag nothing reads, and the keyboard key would
  open wvkbd as a second on-screen keyboard beside the shell's.
- **Lock.** `misc:allow_session_lock_restore` is on, as in the handset profile: a
  reload re-reads it from the active profile, and a shell restarted while the session
  is locked must be able to take the lock back.

Everything else is piercing-dots as it is.

## Keyboard mode

With a hardware keyboard and no monitor (C1), the handset profile stays and feeds
`keybinds.lua` in (`hypr/handset/keyboard.lua`). It gets the same binds as the
desk, with two differences: no Super+R (there is no desk bar to toggle), and no
second three-finger workspace swipe (the handset profile has one). The file calls
nothing in `hl` but `hl.bind` and `hl.gesture`; anything else piercing-dots'
keybinds.lua calls is logged and skipped. If piercing-dots' file fails to load, no
desk bind is made and keyboard mode uses its own minimal set.

## Top bar

`waybar/` is the desk's own bar; piercing-dots' waybar is not shipped. It keeps
piercing-dots' look and layout: monochrome, transparent, white text, the active
workspace on a grey pill, workspaces and the window title on the left, the clock in
the middle, status on the right. Only modules for what the phone has:

| Module | Click |
|---|---|
| `hyprland/workspaces`, `hyprland/window` | switch workspace; scroll steps through them |
| `clock` (calendar tooltip) | right click: month or year |
| `tray` (nm-applet) | the applet's own menu |
| `custom/xx-bar-status` | slot, see below |
| `pulseaudio` | pavucontrol |
| `bluetooth` | GNOME Settings, Bluetooth panel |
| `battery` | — (orange at 20%, as on the shell's bars; red and blinking at 10%) |
| `custom/power` | the XX-WM shell's power menu, on this bar's output; `power-menu.sh` (logind through fuzzel) when the shell does not take it |

The power button runs `xx-wm-ipc --wait "power.menu:$WAYBAR_OUTPUT_NAME"`. The
shell opens its power menu on the monitor named there, else on the focused
one. `--wait` succeeds only once the shell has read the command, and gives up
after 1 s; when the socket is missing or nobody takes it, `power-menu.sh` asks
logind for lock, suspend, restart or power off, so the button always does
something.

Left out on purpose: wlogout (the shell's power menu instead), swaync (the shell owns
notifications, C3), hyprlock (the XX-WM lock, C2), mpd, bluetuith (not in ALARM)
and the Skippy desk module.

Fonts: Fira Sans (`ttf-fira-sans`), which replaces Rubik, piercing-dots' lock
font, everywhere on the phone (owner, 2026-12-09); JetBrainsMono Nerd Font for
the clock; and Font Awesome 7 (`otf-font-awesome` 7.3.1 in ALARM). Every glyph's codepoint was checked against that package's fonts; the
list is at the top of `config.jsonc`.

### Bar status slot

`custom/xx-bar-status` is the place for the modem and call state (design doc §4.3).
Its helper, `xx-bar-status` (Rust), is planned and not built. Until
`/usr/libexec/xx-bar-status` exists, waybar's `exec-if` fails and the module is left
out. The helper must:

- run as `xx-bar-status --waybar` and stay running, printing one JSON line per change:
  `{"text": ..., "tooltip": ..., "class": ...}` (waybar's `return-type: json`);
- use the class `call` while a call is active (the style gives it the grey pill), and
  `no-signal`, `searching` or `registered` for the modem;
- exit only on error (waybar restarts it after 30 s).

## Notify scripts

piercing-dots' `execs.lua` starts its notify daemons with the desktop. On the
phone they are desk units instead (owner, 2026-12-09), so they run in desk mode
only and stop when xx-dock stops `xx-desk.target`. Each runs the packaged copy,
`scripts/Control-Scripts/<name>.sh`, with bash:

| Unit | Script | Notifies | Needs |
|---|---|---|---|
| `xx-desk-battery-notify` | `battery-notify.sh` | 40, 30, 20 and 10% while discharging; plug and unplug | upower or udevadm (else it polls sysfs); a battery at `/sys/class/power_supply/` `BAT0`, `BAT1`, `BATT` or `battery`, else it exits 0 and stays stopped |
| `xx-desk-network-notify` | `network-notify.sh` | connection state, Wi-Fi network, wired link | `nmcli` (NetworkManager); exits 1 without it |
| `xx-desk-bluetooth-notify` | `bluetooth-notify.sh` | adapter on or off, devices connected | `bluetoothctl` (bluez-utils), `dbus-monitor` (else it polls every 5 s); exits 1 without bluetoothctl |
| `xx-desk-workspace-notify` | `workspace-notify.sh` | the workspace you switch to, with the occupied ones | `hyprctl`, `jq`, `HYPRLAND_INSTANCE_SIGNATURE` in the user manager; reads Hyprland's event socket with socat, nc or python3; exits 0 when the socket closes |

All four loop until stopped, so they are `Type=simple` with `Restart=on-failure`
(at most 5 starts a minute). Each takes a lock in `$XDG_RUNTIME_DIR` and exits 0 if
another copy already runs. The notifications go to the shell (C3) through
`notify-send`.

`update-notify.sh` is not started, for two reasons. The shell already posts the
system update notice, in every mode, so the desk would show the same news
twice. And the script's only ways to act on it are pacman or piercing-dots'
`update-system.sh`; the shell's "Update now" runs SpheniscaOS' own update
instead. The script stays in `scripts/` unused.

`touch-gestures.sh` (lisgd gestures, the wvkbd keyboard and auto-rotation) is
not started either. piercing-dots starts it from `execs.lua`, which the desk
does not load, and the shell owns touch gestures and the on-screen keyboard on
the phone. The script is in `scripts/` unused, and its two keys are not bound
(see [Overlay](#overlay)).

## Packages

Programs the desk starts (binds, the bar, the units) are this package's `depends`,
all from ALARM aarch64. They are not in `scripts/alarm/packages.tsv`, which is the
handset image's list.
