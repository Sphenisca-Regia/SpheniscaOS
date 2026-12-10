<!-- SPDX-License-Identifier: MPL-2.0 -->
# XX-WM on Hyprland: the handset profile

From M1, Hyprland is the compositor and XX-WM stays the handset shell. This
directory holds the Hyprland side of that: the entry file, the handset
profile and the greeter session. The config is Lua, so it needs Hyprland
0.57 or later. It was written against v0.57.2 (commit 11cbc6c5) and checked
against that source. It has not run on a device yet.

## Layout

| Source | Installed to | What it is |
|---|---|---|
| `hyprland.lua` | `/usr/share/xx-os/hypr/hyprland.lua` | Entry file: `Hyprland --config` points here |
| `handset/*.lua` | `/usr/share/xx-os/hypr/handset/` | The handset profile (`require("handset")`) |
| `session/xx-wm-hyprland-session` | `$PREFIX/libexec/` | Session environment, link reset, Hyprland as its child, the clean-up when it exits |
| `session/xx-wm-hyprland-init` | `$PREFIX/libexec/` | Run once on the first frame: imports the environment, starts the session target, then `xx-wm`; ends the session when the shell exits |
| `session/xx-wm-hyprland-session.target` | `$PREFIX/lib/systemd/user/` | The session in the user manager: binds `graphical-session.target`, starts the session services |
| `session/xx-wm-hyprland.desktop` | `/usr/share/wayland-sessions/` | Greeter entry "XX-WM (Hyprland)" |
| `../hypr-ipc/` → `xx-hypr-ipc` | `$PREFIX/libexec/` | Helper the shell uses to talk to Hyprland |
| `../keyring/` → `xx-keyring` | `$PREFIX/libexec/` | Opens the oo7 login keyring at the first PIN unlock (`KEYRING_BIN`; skipped with a warning when not built) |
| `../keyring/data/org.freedesktop.secrets.service` | `$PREFIX/share/dbus-1/services/` | Secret Service activation through `oo7-daemon.service` only (`XX_WM_DBUS_SERVICES_DIR`) |
| `../keyring/data/oo7-daemon-xx-keyring.conf` | `$PREFIX/lib/systemd/user/oo7-daemon.service.d/xx-keyring.conf` | Re-opens a no-PIN phone's keyring whenever the daemon (re)starts; only with `xx-keyring` |

`sh install.sh` installs all of these. `DESTDIR=…` stages them without
root.

**One entry file.** The session starts Hyprland with
`--config /usr/share/xx-os/hypr/hyprland.lua` (or `$XX_OS_HYPR_DIR/hyprland.lua`).
Hyprland reads no `~/.config/hypr/hyprland.lua`, and the phone needs nothing in
`~/.config/hypr` but the profile link `hypr/xx/active`. The session script
creates that link's directory itself (`mkdir -p`, as the user), so it is always
the user's to write, and xx-dock moves the link there.

## The session and the user manager

Under systemd the session runs in three steps:

1. **Before Hyprland.** `xx-wm-hyprland-session` stops
   `xx-wm-hyprland-session.target` and removes `WAYLAND_DISPLAY`, `DISPLAY`
   and `HYPRLAND_INSTANCE_SIGNATURE` from the user manager. A session that
   died together with its launcher (a power cut, `kill -9`) leaves nothing
   behind for the next login. Then Hyprland starts as the script's child.
2. **First frame.** `xx-wm-hyprland-init` passes the session environment to
   the user manager and to D-Bus activation. That is `WAYLAND_DISPLAY`,
   `HYPRLAND_INSTANCE_SIGNATURE`, `XDG_CURRENT_DESKTOP`, `XDG_SESSION_TYPE`,
   `XX_OS_HYPR_DIR`, the theme variables, and `DISPLAY` when Xwayland is up.
   It uses `dbus-update-activation-environment --systemd`, or
   `systemctl --user import-environment` without it. Then it starts the target
   (without waiting) and runs the shell.
3. **Hyprland exits**, for any reason: the shell ended the session, Hyprland
   crashed, or the greeter sent `TERM` (passed on to Hyprland). The script
   stops the target and removes the display variables again.

`graphical-session.target` cannot be started by hand: systemd's own unit has
`RefuseManualStart=yes` and `StopWhenUnneeded=yes` (checked against systemd
262.2). So the session target has `BindsTo=graphical-session.target`.
Starting it pulls `graphical-session.target` in. Stopping it leaves that
target unneeded, so it stops too, and with it every unit that is `PartOf` it:
xx-dock, `xx-desk.target` and the desk units.

### Session services

The desk profile does not load piercing-dots' `execs.lua`. This is what the
phone session does about each service that file starts:

| Service | On the phone |
|---|---|
| Environment export | `xx-wm-hyprland-init` (above) |
| Polkit agent | The shell's own, in process (`launcher/src/polkit_agent.py`). None is started here. |
| Notifications | The shell's own daemon (C3). swaync, dunst and the others are not started. |
| Idle, blank, lock, suspend, inhibit | The shell's own (`display_manager.py`, `auto_suspend.py`, `screensaver_service.py`). Hyprland offers ext-idle-notify and idle-inhibit to it. hypridle is not started: it would blank and lock a second time. |
| Keyring | oo7's `oo7-daemon.service`, started by the session target by name (`Wants=`). The activation file `org.freedesktop.secrets.service` (from `../keyring/data/`) hands every on-demand start to that same unit, so a libsecret app never starts a second daemon. The first PIN unlock after boot opens the login keyring, and a phone with no PIN opens it without asking (`../keyring/README.md`). `install.sh` installs `xx-keyring`, the activation file and the unit's drop-in. |
| xx-dock | Started by the session target by name (`Wants=xx-dock.service`), so it needs no enabling. |
| Clipboard history | **Runs in every mode: handset, keyboard and desk** (owner, 2026-12-09). The distro's `cliphist.service` (ALARM `cliphist` 1:0.7.0-2: `wl-paste --watch cliphist store`, `PartOf=graphical-session.target`, `Restart=on-failure`), started once by the session target by name. It is not part of `xx-desk.target`, so a mode switch neither stops nor restarts it, and what was copied in handset mode is in the history at the desk. The desk binds' Super+Shift+Y menu reads it. cliphist comes with `xx-desk-piercing`; without it the target skips the unit. |
| User folders | The distro's `xdg-user-dirs.service` (a oneshot), started by the target by name |
| Waybar, wallpaper, nm-applet | `xx-desk.target` units, desk mode only (`../desk/units/`) |
| piercing-dots' battery, network, Bluetooth and workspace notify scripts | `xx-desk.target` units, desk mode only (owner, 2026-12-09); `update-notify.sh` is not started (`../desk/README.md`, Notify scripts) |
| hyprsunset, `hyprctl setcursor` | Not started. The cursor comes from piercing-dots' `env.lua` in the desk profile |

The services are started **by name**, with `Wants=` in the target, not
through `[Install]` sections. So each one is the same unit whether or not the
user has also enabled it elsewhere. systemd runs a unit once, so nothing can
start twice. A missing unit does not stop the target.

## Profile switching

The entry file `require`s `xx/active`, which resolves to
`${XDG_CONFIG_HOME:-~/.config}/hypr/xx/active/init.lua`. `active` is a
symlink to a profile directory, `/usr/share/xx-os/hypr/handset` or
`/usr/share/xx-os/hypr/desk`. xx-dock moves the link and then runs
`hyprctl reload`. Every reload starts a fresh Lua state, so the new profile
loads in full and the old profile's rules, binds and `hl.on` handlers are
gone.

- **Session start.** The session script points the link at `handset`. If a
  real directory sits where the link should be, the user made it, and the
  script leaves it alone.
- **Missing or broken link.** If the link is missing, or the profile it
  points at fails to load, the entry file logs the reason and loads the
  handset profile.
- **Module names.** Profiles load their own modules by name from the profile
  root: `handset.look`, `desk.binds` and so on. They do not go through the
  link.

## The mode file

`$XDG_RUNTIME_DIR/xx-dock/mode` is written by xx-dock. Both forms below are
accepted. Anything else counts as `handset`.

- one word: `handset`, `keyboard` or `desk`;
- a JSON object with `"mode": "<word>"`.

The handset profile reads the file on every load. In `keyboard` mode (C1)
it keeps the handset layout and feeds in the desk binds from
`/usr/share/xx-os/hypr/desk/keybinds.lua`. That file may only call
`hl.bind` and `hl.gesture`. If it is missing or fails, a minimal bind set
loads instead (close, fullscreen, workspaces 1-10).

## What the handset profile does (design §4.4)

- **Apps.** Every app opens maximised on an empty workspace, between the
  status bar and the keyboard. Hyprland's work area respects the shell's
  exclusive zones. Hyprland allows one maximised window per workspace, so
  one app per workspace gives each app the whole screen. Switching apps
  switches workspace, and that fades.
- **Dialogs.** Modal windows float, centred.
- **Picture-in-picture.** Windows titled "Picture in picture" float, pinned,
  at half the screen width.
- **Decision (owner, 2026-12-09):** half-width pinned picture-in-picture and
  one app per workspace stay as built (`handset/rules.lua`).
- **Shell layers.** `xx-wm-*` and the on-screen keyboard (`osk`) get no
  animation. Their exclusive zones are honoured as they are.
- **Gestures.** The shell keeps its own bottom-edge gesture surface.
  Hyprland's touchscreen edge swipe stays off: with no gaps its band is zero
  pixels wide. A three-finger touchpad swipe changes workspace.
- **Lock.** The lock is the shell's own (ext-session-lock).
  `misc:allow_session_lock_restore` is on, so a restarted shell can lock
  again after a crash. Without it Hyprland refuses the new lock client and
  shows its "lockscreen died" screen. On start the shell asks
  `xx-hypr-ipc locked` (off the main loop, 2 s timeout) and, when Hyprland
  reports the session locked, takes the lock back with or without a PIN:
  the PIN unlocks it, or the normal swipe when no PIN is set
  (`window._retake_hypr_lock`).
- **Screen power.** Screen power is the shell's job. Key presses and mouse
  movement do not wake the screen.
- **Scale.** Output scales come from the shell's `phoc.ini`, so river,
  phoc and Hyprland agree.

## Tests

`tests/test_hypr_profile.py` runs these files under Lua 5.5 with a
recording `hl` table (`tests/hypr_stub.lua`). It also runs the session
script against a fake `Hyprland` and the installer into a temp dir.
`tests/test_hypr_session_target.py` runs a whole session (start, crash,
`TERM`) with fake `systemctl`, `dbus-update-activation-environment`,
`Hyprland`, `xx-wm` and `hyprctl` that record their calls.
`tests/test_desk_keybinds.py` covers keyboard mode with the desk binds. None
of it talks to a compositor or the user manager.
