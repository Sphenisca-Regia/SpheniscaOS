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
| `session/xx-wm-hyprland-session` | `$PREFIX/libexec/` | Session environment, link reset, `exec Hyprland` |
| `session/xx-wm-hyprland-init` | `$PREFIX/libexec/` | Run once on the first frame: starts `xx-wm` and ends the session when it exits |
| `session/xx-wm-hyprland.desktop` | `/usr/share/wayland-sessions/` | Greeter entry "XX-WM (Hyprland)" |
| `../hypr-ipc/` → `xx-hypr-ipc` | `$PREFIX/libexec/` | Helper the shell uses to talk to Hyprland |

`sh install.sh` installs all of these. `DESTDIR=…` stages them without
root.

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
script against a fake `Hyprland` and the installer into a temp dir. None
of it talks to a compositor.
