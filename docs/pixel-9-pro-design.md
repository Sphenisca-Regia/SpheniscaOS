# XX phone OS — design for a Pixel 9 Pro build

Written 2026-11-12. Target: Google Pixel 9 Pro (`caiman`, Tensor G4, Mali-G715,
Exynos 5400 modem, 16 GB RAM, USB-C 3.2 with DisplayPort). Base: XX-WM and its apps.

**Status of this document.** It is a design, not a record of work. Nothing has been
tried on a Pixel. Claims are marked *sourced* (a primary page was read), *reported*
(search summary or self-report), *assumed* (background knowledge) or *decision* (a
choice made here). The research notes behind it are kept outside this repository.

---

## 0. Decision record

### Revision 2026-12-08: Hyprland, with piercing-dots as the docked desktop

Owner, 2026-12-08: switch the compositor to Hyprland ("switch it over"), then "pull
my piercing-dots in and use that for our convergence theme and interface when a
monitor/keyboard is plugged in". On 2026-11-12 the owner had ruled Hyprland out.
It was reopened because the port now stands on Omamobile, and Omamobile is
Omarchy (Hyprland) on Arch Linux ARM.

**Decided (replaces items 2, 3, 4 and 7 of the 2026-11-12 record below):**

1. **Compositor: Hyprland.** We build from Omamobile's recipe
   (`packages/hyprland`: Hyprland 0.57 with Omarchy's patches plus three phone
   fixes: a refused screen-off is retried, the last frame is held across a
   rotation, the lock surface follows a rotation; *sourced*). We rebuild it in our
   own signed repository, under the same one-week hold as everything else. Fixes go
   back to Omamobile's recipe and to Hyprland, not into a long-lived fork of our own.
2. **The docked desktop is piercing-dots.** It is the owner's own Hyprland desktop
   (`PiercingXX/piercing-dots`, MIT, the owner's): dwindle layout, keybinds, rules,
   animations, borders, waybar, launcher, lock look, cursor, fonts and Colemak.
   piercing-dots stays the source of truth. The OS carries only a small overlay for
   phone-specific changes (section 4.3).
3. **One Hyprland session with two profiles,** handset and desk. A Rust daemon,
   `xx-dock`, switches between them when a monitor or keyboard comes or goes. It
   talks to Hyprland over its IPC sockets. **No C++ Hyprland plugins:** the plugin
   interface is not stable between releases.
4. **Contingency: sway,** driven by the same `xx-dock` through a second adapter.
   piercing-dots already carries a sway config.
5. **Own compositor on Smithay: still deferred.** The triggers are now Hyprland's:
   it breaks the phone faster than Omamobile and we can repair it, or it refuses
   behaviour the handset needs.
6. **Base: Arch Linux ARM** (owner, 2026-12-05), its own distribution with an
   image-based verified root (see `verified-boot-plan.md`). Target: Pixel 9 Pro
   (`caiman`).
7. **Retired once Hyprland passes M1:** river, our patched river build
   (`xx-wm/wm/river`), the river window-manager client (`xx-wm/wm`, about 3,100
   lines of Rust) and the Zig toolchain. Nothing is deleted before M1 passes. The
   dwindle code has no successor because Hyprland tiles natively. The handset policy
   becomes Hyprland window rules. The dock logic moves into `xx-dock`.

Decisions 1, 5 and 6 below still stand. Decision 1's "layer we own" is now
`xx-dock`, the handset rules and the XX-WM shell, not a river client.

### Original record (2026-11-12)

The owner delegated the engineering decision: "I design, you engineer." Owner's
constraints: stand on others' work where possible; the best phone experience and true
convergence; a device that is actually usable; a wrong decision now is expensive later.

**Decided:**

1. **Our investment goes into the layer we own.** A window-management core written in
   Rust: handset policy, dwindle tiling, keybinds, dock behaviour. It is written
   against a narrow interface so the compositor underneath can be replaced.
2. ~~**Compositor now: river, unmodified, from upstream.**~~ *Superseded 2026-12-08
   by Hyprland.* Its stable window-manager protocol is that interface. No fork.
3. ~~**Contingency: sway.**~~ *Superseded 2026-12-08: sway is still the
   contingency, now behind Hyprland.* If river fails the prototype checklist (touch is
   the open question), the same Rust core drives sway through a second adapter.
4. **Own compositor: deferred, with triggers.** *Triggers restated 2026-12-08.*
   Built on Smithay from the pieces in
   the table in section 4, with ideas from Jay, speaking river's protocol so the Rust
   core runs on it unchanged. Triggers: river's touch handling falls short and
   upstream won't take fixes; the handset needs compositor-side behaviour river will
   not carry (finger-tracked transitions, suspending background apps); river's
   one-maintainer risk becomes real.
5. **Everything we write is Rust; the goal is 100% Rust.** (Owner, 2026-12-05,
   replacing the earlier "the shell stays Python/GTK".) Every new piece is Rust:
   window manager, dock controller, trackpad bridge, hardware daemons, CLIs, setup
   and boot helpers, tools. What exists in other languages is a migration target:
   the Python/GTK shell, the C keyboard (a Stevia fork with AOSP's C++ glide
   decoder), and the shell scripts in the initramfs and the build. The kernel stays
   C because rewriting it is not practical. **The main goal over everything else:
   fully functional, 100% reliable and stable.**
6. **Graphics on the Pixel: the kernel's display driver as normal Linux graphics**,
   software-rendered first, accelerated second. The Android-display fallback is not
   pursued for the docked desktop.
7. ~~**Base: Debian.**~~ *Superseded 2026-12-05 by Arch Linux ARM.* Target: Pixel 9
   Pro only.

**Why this is the low-regret choice:** the two things that are expensive to change
later are the user-facing behaviour and the hardware port. Neither depends on which
compositor is underneath once the Rust core has its interface. The compositor becomes
a part that can be swapped in weeks, not a foundation.

---

## 1. The claim

A Linux phone on current flagship hardware that is also the owner's workstation when a
monitor is plugged in. When this was written no Linux port of any Pixel 9 had been
found. That is out of date: postmarketOS (now Nura) reports the Pixel 9 (`tokay`)
booting a mainline 7.1 kernel with a picture and USB networking, on a community tree
with display, GPU, modem and audio drivers for Tensor G4 (*reported*; sources and
detail in [`pixel-9-bringup.md`](pixel-9-bringup.md)). Nobody has shown an external
monitor or a voice call on a Pixel 9 under Linux yet. If this boots, calls, and docks
as a workstation, it is the first to do all three.

Three things have to be true for that claim, and the design is ordered around proving
them early:

1. The phone's display and GPU can be driven as ordinary Linux graphics, including the
   external monitor.
2. Voice calls work on the Exynos modem.
3. One shell covers both the handset and the docked desktop.

## 2. What it is, in use

**Handset.** XX-WM as it is today: text home, search drawer, shade, lock, calls, the
first-party apps. One app at a time, gestures, on-screen keyboard.

**Docked** (owner's spec, 2026-11-12; the interface was named on 2026-12-08): the
monitor shows the owner's piercing-dots desktop as it runs on their workstations:
- dwindle tiling with 8/10 px gaps, 10 px rounding, the white-black gradient
  border and dimmed inactive windows;
- the transparent waybar with workspaces, window title, clock and the right-hand
  modules;
- the overshoot animations, the Black-Minimalistic cursor and Colemak with
  Caps as Backspace.

Tapping Super opens the launcher. Everything else is the piercing-dots binds:
- Super+HJKL and the arrows focus; +Shift moves, +Alt resizes.
- Super+1..0 switch workspaces, +Shift moves the window and follows it, +Alt sends
  it without following.
- Super+Q closes, Super+F floats, Super+Shift+F goes fullscreen, Super+X toggles
  the split.
- Super+W opens the terminal, Super+S the settings menu, Super+/ the keybind sheet,
  Super+\` locks.

The phone screen goes black and becomes the trackpad, with a setting to change that.
The keyboard is Bluetooth or on the dock.

**Keyboard, no monitor** (C1, accepted 2026-12-09): the handset with the
piercing-dots binds added on top.

**One session.** Apps opened on the handset are still running when the monitor is
plugged in, and the other way round. Docking does not start a second desktop: it is
the same Hyprland instance with a different profile loaded.

## 3. Architecture

```
  first-party apps (GTK4)        Android apps (container, later)
  ───────────────────────────────────────────────────────────────
  handset profile  XX-WM shell · handset window rules · lock · xx-keyboard
  desk profile     piercing-dots: Hyprland config · waybar · launcher
  xx-dock (Rust)   mode switch · trackpad surface · workspace moves
  ───────────────────────────────────────────────────────────────
  compositor       Hyprland 0.57, Omamobile's recipe  (fallback: sway)
  graphics         kernel DRM/KMS (gs-decon) + Panthor/Mesa  (llvmpipe until then)
  hardware         mainline drivers via Omamobile / Trijal08 trees;
                   userspace daemons where no driver exists
  ───────────────────────────────────────────────────────────────
  userspace        Arch Linux ARM, own signed repo, image-based verified root
  kernel           mainline-based Tensor G4 tree, own build (pixel-9-bringup.md)
  boot             Pixel bootloader · A/B slots · own verified-boot key
```

(Revised 2026-12-08. Sections 6 and 7 still describe the 2026-11-12 Halium and Debian
plan. For the current hardware and system plan read `pixel-9-bringup.md`,
`alarm-base.md` and `verified-boot-plan.md`.)

## 4. Compositor: Hyprland, two profiles, one session

*Rewritten 2026-12-08. The 2026-11-12 comparison that chose river is kept at the end
of this section for its record of the alternatives.*

**Decision: Wayland, not X11.** On a touch phone X11 has no good answer for the
on-screen keyboard, per-screen scaling, rotation or a secure lock (*assumed*), and the
desktop world is leaving it.

### 4.1 Why Hyprland now

| | Hyprland 0.57 (Omamobile build) | river 0.5 + our client (the 2026-11-12 choice) |
|---|---|---|
| Phone work already done | Omamobile runs it daily on Pixels: maximise rules, autorotate through its sensors proxy, screen-off retry, rotation hold, lock surface follows a rotation (*sourced*, `packages/hyprland`, `omamobile-shell`) | Ours to build. Some of it is already ported into XX-WM (`xx-wm/docs/omamobile-review.md`) |
| Desktop | Native dwindle, workspaces tied to monitors, per-monitor rules, monitor hot-plug | Every behaviour is code we write |
| The owner's desktop | **piercing-dots already is a Hyprland 0.56+ Lua config** (*sourced*). It loads unchanged | Its binds would have to be re-expressed |
| Packaging | In ALARM `extra`; Omamobile tracks ALARM's rebuilds | River, Zig 0.16 and wlroots 0.20 built and kept in step by us |
| Rendering | GLES only: no CPU renderer, so llvmpipe until Panthor works (*assumed*; check in M3) | pixman software renderer available |
| Licence / language | BSD-3-Clause (*assumed*) / C++ | GPL-3.0 / Zig |
| Risk | Fast releases that break the ABI (Omamobile's #1098: a hyprgraphics soname bump made their build uninstallable, *sourced*); an unstable plugin interface | One maintainer, Zig churn |

What tips it: Omamobile has already done the phone-specific compositor work, and
piercing-dots is already Hyprland. With river, both would be ours to build and
maintain.

What it costs, and the mitigations:
- **C++, not Rust.** The compositor was never ours (river is Zig). Our code is still
  Rust: `xx-dock`, the trackpad surface and the status helpers. We write no Hyprland
  plugins and no Hyprland patches of our own unless they go upstream.
- **Release churn.** We pin the version, hold it one week behind like the rest of
  the repository, and only promote it after the hardware gate on `test-pixel`
  (snapshot promotion policy). `xx-dock` keeps to the `hyprctl` commands and event
  socket that piercing-dots and Omamobile both already use.
- **Upstreaming.** Before planning to upstream anything, read Hyprland's
  contribution rules on LLM-written code (niri forbids it). Until then, fixes go
  to Omamobile's recipe (MIT).
- **Contingency: sway,** driven by `xx-dock` over sway IPC. Triggers: Hyprland fails
  M1 on the phone, or a release breaks the handset and we cannot hold it back.

### 4.2 Modes

| Mode | When | Profile | Phone screen |
|---|---|---|---|
| **handset** | No external monitor, no hardware keyboard | Handset: XX-WM shell, one app fills the screen, gestures, xx-keyboard | The UI |
| **keyboard** | A hardware keyboard, no monitor | Handset layout plus the piercing-dots binds (C1, accepted 2026-12-09) | The UI |
| **desk** | An external monitor, with or without a keyboard | Desk: piercing-dots | Black trackpad (setting: trackpad / second screen / off) |

`xx-dock` (Rust, a systemd user service). **Code since 2026-12-09:** `xx-wm/dock/`;
its README documents the mode file, the status file and the control socket. Inputs,
reconcile, profile link, `xx-desk.target` and the workspace move are code, tested
against a fake Hyprland and a fake systemd only; nothing has run on a device yet.
- **Inputs.** Hyprland's event socket (`monitoradded`, `monitorremoved` and their
  `v2` forms) and kernel uevents.
  A keyboard counts when it has `ID_INPUT_KEYBOARD=1`, carries letter keys, sits on
  the USB or Bluetooth bus, and is not a virtual device. This leaves out gpio-keys,
  the touchscreen, xx-keyboard and squeekboard. Security keys (YubiKeys, FIDO/U2F
  tokens, whose one-time-password interface looks like a full keyboard) never count
  by default: a built-in list of USB ids from the USB ID database, and the names
  "YubiKey", "Security Key", "FIDO" and "U2F" (owner, 2026-12-09).
  `ignore_security_keys = false` turns that list off; `ignored_keyboards` adds to it.
- **Reconciles; does not toggle.** One debounce after an event, and at its own start, it works
  out the mode from what is connected now and makes the session match. If it
  crashes, the session stays as it was, and systemd restarts it. Hot-plug is
  debounced (1 s) so a flaky dock cannot flap the session. With no event it still
  re-checks every 120 s (`resync_s`; 0 turns it off) to catch a missed one.
- **Switching profile.** The session starts Hyprland on one entry file,
  `/usr/share/xx-os/hypr/hyprland.lua` (`--config`), and it `require`s `xx/active`.
  That is a link (`~/.config/hypr/xx/active`, the only file the phone needs in
  `~/.config/hypr`) that the daemon points at the handset or desk profile before it runs
  `hyprctl reload`. Windows survive a reload (*assumed*; M1 checks it, along with
  the lock and the shell's layer surfaces). The profile files live read-only under
  `/usr/share/xx-os/hypr/`, and only the link is in the user's config.
- **Desk-only programs** (waybar, the launcher, the desk wallpaper) are user units
  under `xx-desk.target`, which `xx-dock` starts and stops. Programs that live for
  the whole session (keyring, polkit agent, clipboard, idle) start once and do not
  restart on a mode change. As built: the session's own target,
  `xx-wm-hyprland-session.target`, binds `graphical-session.target` and starts
  xx-dock, cliphist and xdg-user-dirs by name. The polkit agent, notifications and
  idle are the XX-WM shell's own. **The login keyring opens at login** (owner,
  2026-12-09): the target also starts oo7's `oo7-daemon.service`, and its D-Bus
  activation file hands on-demand starts to that same unit. The first PIN unlock
  after boot opens the keyring; a phone with no PIN opens it without asking; a PIN
  change re-wraps the keyring's key so the user is never locked out of it
  (`xx-wm/keyring/README.md`). On-device behaviour is *unverified* (no phone yet).
  **Clipboard history runs in every mode** (handset, keyboard and desk; owner,
  2026-12-09): cliphist is a session service, not part of `xx-desk.target`, so a
  mode switch leaves it running and the history carries across.
  `xx-wm/hypr/README.md` has the table.
- **Workspaces.** On dock, the workspaces with windows move to the monitor
  (`hl.dsp.workspace.move` under the Lua config), and the phone screen gets the trackpad. On undock,
  Hyprland returns them to the phone screen, and the handset rules maximise
  everything again.
- **Trackpad.** A full-screen layer surface on the phone screen. It takes touch
  through Wayland and emits pointer events through the virtual-pointer protocol, so
  it needs no `/dev/input` access and no uinput:
  - one finger moves; a tap clicks; tap-and-drag drags;
  - two fingers scroll; a two-finger tap right-clicks;
  - a three-finger swipe changes workspace, as on the owner's touchpads;
  - a keyboard button opens xx-keyboard on the phone screen when no keyboard is
    connected.
  
  The surface is black on OLED, at minimum brightness. Autorotate is held to
  portrait while docked. Turning the panel off is not the default, because the
  touch controller may sleep with the panel (*assumed*; M-C2 checks it).
- **One lock, one notification daemon.** The mode can change while the phone is
  locked, so the lock program cannot depend on the mode. The same holds for
  notifications: two daemons cannot both own `org.freedesktop.Notifications`.
  Settled by C2 and C3 (section 11): the XX-WM lock and the shell's notifications
  in both modes.

### 4.3 Bringing piercing-dots in

piercing-dots is modular already: `hyprland.lua` requires `env`, `general`, `execs`,
`keybinds`, `rules` and `hypr-dynamic-cursor`. The desk profile loads them from a
pinned piercing-dots commit, then an xx-os overlay that overrides only what has to
differ on the phone:

| piercing-dots file | Taken as-is | Overridden on the phone, and why |
|---|---|---|
| `keybinds.lua` | All binds, gestures, workspaces | Commands for apps with no aarch64 build (list below). The shutdown binds go through logind. As built: `xx-wm/desk/keybinds.lua` records piercing-dots' binds, swaps in the phone's, and binds each key once. The desk profile and keyboard mode (C1) both load it. |
| `general.lua` | Input, gaps, borders, dwindle, misc, curves, animations | **Monitor and device lines.** The `DSI-1 transform = 3` and goodix touchscreen rules would rotate the Pixel's DSI panel, and the LG monitor lines name the owner's desk. Replaced by a generic rule for external monitors and the phone panel's rule from the device package. **Blur (3 passes, xray) and inactive opacity are off until Panthor works (M6)**, because llvmpipe can't afford them. |
| `rules.lua` | Window rules | Workspaces 1-5 are pinned to the LG monitors. Replaced: `xx-dock` puts workspaces on whatever monitor is connected. |
| `execs.lua` | Session-wide services: keyring, polkit, clipboard, hypridle, environment export | Dropped on the phone: SynoDrive, the SteelSeries sink, docker-desktop, easyeffects and `hyprpm reload` (no plugins). Waybar and the launcher move to `xx-desk.target`. As built: not loaded at all; waybar, hyprpaper, nm-applet and the battery, network, Bluetooth and workspace notify scripts are `xx-desk.target` units (update-notify.sh is not started), and fuzzel needs none |
| `env.lua`, cursor | Everything | — |
| waybar `config`, `modules.json`, `style.css` | The look and layout idea | **Not shipped (owner, 2026-12-09).** The desk has its own bar in `xx-wm/desk/waybar/`: the same monochrome look and layout, only modules for what the phone has, no wlogout, swaync, hyprlock, mpd or Skippy desk module; power goes to logind through a fuzzel picker; Font Awesome 7 glyphs checked against ALARM's package. A slot waits for the modem and call-state helper `xx-bar-status` (Rust, JSON lines, not built yet) |
| `hyprlock.conf` | The look (black, light-weight text, centred field) | Becomes the XX-WM lock's desk skin, in Fira Sans (`ttf-fira-sans`, ALARM aarch64 1:4.301) instead of hyprlock's Rubik (owner, 2026-12-09); hyprlock itself is not used (C2). Spec only: the skin has no code yet |
| `fuzzel.ini` | Launcher look | ulauncher (Python, heavy) is not installed on the phone. `wm-app-launcher.sh` already falls back to fuzzel |
| kitty, nvim, yazi, tmux, starship, fastfetch | As-is | kitty needs desktop OpenGL; if llvmpipe or Panthor fall short, foot is the fallback (*assumed*; check in M-C1) |

**Packaging.** One package, `xx-desk-piercing`, built from a pinned piercing-dots
commit plus the overlay. It installs to `/usr/share/xx-os/hypr/desk/`, and the user
config only links to it. Updating the pin is an ordinary package update, held one
week like everything else.

**Never run `install.sh` on the phone.** On the phone it would do harm:
- it writes greetd config to `/etc`;
- `set_boot_beep.sh` zeroes the boot menu timeout;
- it installs packages, which cannot work on an image-based verified root.

The settings menu (Super+S) and `lib/common.sh` need one change in piercing-dots: if
`/etc/os-release` says `ID=sphenisca` (SpheniscaOS), the package-install and update items are hidden,
or hand off to the OS updater. (Done on the C5 branch: the items are hidden and
`pkg_install` refuses. The package also leaves those five menu scripts out.)

**Change to piercing-dots itself** (C5, approved 2026-12-09): a
host-profile hook, so machine-specific lines load only on the machine they belong
to. That covers the LG monitors, DSI-1, SynoDrive and the SteelSeries sink. It is
what lets the same files run on the workstations and the phone with no overlay
beyond the phone's own.

**Status (2026-12-09, lane desk-piercing).** Done, unverified on aarch64 hardware:
- C5 hook: on branch `agent/host-profile` in piercing-dots, not yet merged.
- Overlay and profile in `xx-wm/desk/`. The contract is in `xx-wm/desk/README.md`.
- Package `packaging/xx-desk-piercing/`. Its piercing-dots pin is the C5 branch head
  and moves to a main commit once C5 is merged.

With C5, the monitor, DSI, goodix, workspace-pin and workstation-app lines never load
on SpheniscaOS. The overlay keeps only what is the phone's own:
- the generic monitor rule and the device hook;
- blur and inactive opacity off;
- logind power binds;
- app fallbacks;
- the waybar toggle.

The binds are not in the overlay: they are in `xx-wm/desk/keybinds.lua`, which calls
nothing in `hl` but `hl.bind` and `hl.gesture`. It runs piercing-dots' file against a
recorder (any other `hl` call is logged and skipped), replaces the 11 keys the phone
changes (six app fallbacks, four power and lock keys, the bar toggle), and then binds
every key once. Nothing is unbound. Keyboard mode (C1) loads the same file
into the handset profile. There it leaves out Super+R (no desk bar) and the
three-finger swipe (the handset profile already has it).

`execs.lua` is not loaded by the desk profile at all. Session-wide services belong to
the session, and waybar, hyprpaper, nm-applet and piercing-dots' battery, network,
Bluetooth and workspace notify scripts are `xx-desk.target` user units (owner,
2026-12-09; `update-notify.sh` is not started, see `xx-wm/desk/README.md`).
fuzzel starts per keypress, so it has no unit.

**Apps on aarch64** (checked 2026-12-09 against the ALARM aarch64 repos and upstream
download pages; not run on hardware):

| App (bind) | ALARM | Upstream arm64 Linux | Overlay chain |
|---|---|---|---|
| Waterfox (Super+C) | no | yes: tarball, deb, rpm (6.7.10) | waterfox → Flatpak → chromium → firefox |
| Discord (Super+D) | no | no; Flathub is x86_64 only | discord → Chromium web app → Firefox web app |
| VS Code (Super+Alt+V) | no | yes: deb, rpm, tar.gz (1.149.1) | code → Flatpak → kitty nvim |
| Obsidian (Super+B) | no | yes: AppImage (1.15.1) | obsidian → Flatpak |
| opencode desktop (Super+Shift+V) | no (`opencode` CLI is) | yes per its site: deb, rpm, AppImage | opencode-desktop → kitty opencode |
| Mission Center (Ctrl+Alt+Del) | yes (`mission-center`) | yes, Flathub aarch64 (1.2.0) | missioncenter → Flatpak → kitty htop |
| kitty, yazi, neovim, nautilus, gimp, fuzzel, waybar, hyprpaper, nm-applet | yes | — | as-is (package dependencies) |
| wlogout, bluetuith, ulauncher | no | — | not installed and not needed: the desk bar has no wlogout or bluetuith click |

If no command in a chain is present, the bind shows a notification saying the app is
not installed. Nothing on the phone installs apps at runtime.

**Wallpaper.** SpheniscaOS' own plain file (`xx-wm/desk/wallpaper.png`, solid
#121212), set by the package's `hyprpaper.conf`. Nothing third-party.

**Theme continuity.** piercing-dots is monochrome: black, white and greys, with
Fira Sans on the phone: it replaces Rubik everywhere, in the desk bar and the
lock's desk skin (owner, 2026-12-09; Rubik is not in ALARM aarch64,
`ttf-fira-sans` 1:4.301 is). The handset keeps XX-WM's text-first themes. A matching XX-WM
"piercing" theme, so that undocking does not flip the look, is a small follow-up.

**Rust rule.** The piercing-dots shell scripts ship as they are: they are the owner's
existing, working tools. Like the Python shell, they are migration targets. Everything
new in this section is Rust.

### 4.4 What changes in XX-WM

| Piece | Change |
|---|---|
| Compositor backend layer | **Code (2026-12-09):** `xx-wm/hypr-ipc/`, a Rust crate whose `xx-hypr-ipc` helper uses Hyprland's two sockets. It lists, activates and closes windows, switches workspaces, sets output power, and reads the lock state and the `xx-dock` mode file. `launcher/src/hypr_backend.py` feeds the window list from it when `HYPRLAND_INSTANCE_SIGNATURE` is set. `river` is frozen and removed once M1 passes. `phoc` stays for the FLX1s and Librem 5 while that is open (section 11) |
| Handset rules | **Code (2026-12-09):** `xx-wm/hypr/handset/` (Hyprland 0.57 Lua), entry file `xx-wm/hypr/hyprland.lua`, session `xx-wm/hypr/session/`. Modelled on Omamobile's `hypr/phone.lua`: maximise between the bar and the keyboard, dialogs float centred, picture-in-picture pinned, workspace switches fade. Keyboard mode (C1) loads the desk profile's binds |
| Lock | Standard session-lock on Hyprland. No shell change: `session_lock.choose_backend()` already picks ext-session-lock there. Checked in Hyprland v0.57.2's source: a reload leaves the lock alone. If the shell dies, the session stays locked, and the handset profile (and the desk profile, on its own branch) turns on `allow_session_lock_restore` so a restarted shell can take the lock over. **Code (2026-12-09):** a restarted shell asks `xx-hypr-ipc locked` (Hyprland's `j/locked`, polled because Hyprland has no lock event) on a worker thread, and when the session is locked shows the lock again, with or without a PIN (`window._retake_hypr_lock`). With a PIN the PIN unlocks it; without one the normal swipe does. Tested against a fake Hyprland socket. Hardware check in M1 |
| Dock controller | Moves out of the shell into `xx-dock` (Rust). The shell only reacts to mode changes, for example by handing calls and notifications to the bar |
| Settings | Docked behaviour (trackpad / second screen / off), keyboard-mode behaviour (C1), keybind sheet (piercing-dots' `keybinds.html`) |

What the shell takes from river or wlroots today, and what it uses on Hyprland
(protocols checked against the list Hyprland v0.57.2 registers):

| Today | On Hyprland |
|---|---|
| Window list, activate and close through the xxwm socket | `xx-hypr-ipc` (code). Without the helper, the shell's foreign-toplevel client also works |
| ext-session-lock, wlr output power, layer shell, virtual pointer (trackpad, gesture strip), screencopy, gamma control, idle inhibit and idle notify | All offered, so these clients run unchanged |
| Screenshot and screencast portal (wlr) | `xdg-desktop-portal-hyprland` first, wlr second (code). **Decided 2026-12-09 (owner): keep the Hyprland portal** for its window picker, at 12 more packages and about 94 MiB installed (`qt6-base` 73 MiB, `qt6-translations` 16 MiB; ALARM aarch64 databases, 2026-12-09). The wlr portal is 0.4 MiB but shares only whole outputs. `wlr` stays second in `xx-wm-portals.conf` for phoc (`docs/alarm-base.md`) |
| Output scale through `wlr-randr` | Monitor rules in the handset profile, from `phoc.ini` (code) |
| Dock controller, desk bar, launcher and keybind verbs (xxwm state stream) | Stay gated on xxwm, so they are off on Hyprland. They move to `xx-dock` and the desk profile |
| Edge gestures | Stay in the shell's own layer surfaces (Hyprland 0.57's gestures are for touchpads) |

### 4.5 The 2026-11-12 comparison (record)

River was chosen over sway, mango and phoc because its window-manager protocol let
our own program set the handset and tiling policy, per screen, without a fork. Sway
was the fallback. Hyprland was out because the owner had ruled it out. niri was out
because it only does scrolling columns, has limited touch and forbids LLM-written
contributions. qtile's Wayland backend was too young.

### Rust options, evaluated 2026-11-12

Still the reference if the project ever builds its own compositor.

| Option | Verdict | Deciding facts |
|---|---|---|
| cosmic-comp | Fork only, heavy | GPL-3.0, tree tiling per screen, has lock / input-method / output-power. Depends on five COSMIC libraries; keybinds live in COSMIC's settings; its control protocol cannot place or tile windows; no virtual pointer (needed for phone-as-trackpad); 950 open issues; nobody found running another shell on it (*sourced*) |
| Jay | Not for a phone yet | Has almost every protocol and an in-process Rust config library. **Touch input is not mentioned anywhere in its feature list** (*re-checked*); needs OpenGL or Vulkan, no software rendering mentioned; no dwindle; one main developer on a from-scratch stack |
| Pinnacle | Too young | Pre-1.0 (v0.2.4), 649 stars. Does let an outside program supply the layout per screen. Phone protocols and touch could not be established |
| Catacomb | Learn from, do not fork | A real phone compositor in Rust (PinePhone, Librem 5), GPL-3.0, with lock, input method and both capture protocols wired up. **Single output, no hot-plug** (*re-checked in its main source file*), touch-only focus model, archived on GitHub in May 2026. Docked mode would be a rewrite of its core |
| Fork niri | Not recommended | 29k stars, per-screen layout overrides. Scrolling columns only; an open bug moves focus when the on-screen keyboard is tapped on multi-screen setups; **its contribution rules forbid LLM-written code and text** (*re-checked*), so nothing built the way this project is built could go upstream |
| Own compositor on Smithay | The serious alternative, later | Smithay supplies layer-shell, lock, input method, virtual keyboard, idle, fractional scale and a software renderer. It does not supply screen capture, virtual pointer, output management or the window-list protocol XX-WM uses. Still 0.x with breaking changes every release. Scale: niri took one developer from 2023 to v0.1 in early 2025 |

If the project later owns its compositor, the path is Smithay with Catacomb and niri
as references. `xx-dock` and the profiles carry over, because they speak IPC, not
compositor internals.

## 5. Graphics: the gate that decides the rest

| Route | What it is | Compositor it allows | Docked monitor |
|---|---|---|---|
| **A. Kernel display driver + open GPU driver** (target) | The Pixel kernel's own display driver used as normal Linux graphics; Mesa's driver for the Mali-G715 | Any current one: Hyprland 0.57, sway 1.12 | A normal second screen, if DisplayPort shows up as a connector |
| **B. Same, software-rendered** (first milestone) | As A, CPU rendering | Hyprland through Mesa's llvmpipe (it has no CPU renderer of its own); sway with pixman. For the first picture, `weston --renderer=pixman` separates driver faults from compositor faults | Same; fine for text and terminals, poor for a browser |
| **C. Android's display service through libhybris** (fallback) | What FuriOS does | **Only old ones.** The hwcomposer backend exists only in wlroots forks at 0.17–0.18; river, sway and mango are on 0.20 (*sourced*) | Nobody was found doing it |

So route C would mean staying on phoc for the handset and leaving the monitor
unsolved, or forward-porting the hwcomposer backend ourselves. **The product in
section 2 needs route A or B.**

Update 2026-12-08: Omamobile reports display (gs-decon, 120 Hz) and GPU working on the
Pixel 9a (`tegu`), the same Tensor G4 (*reported*, in the zumapro survey kept outside this repository). So route A
on caiman is a port, not research. DisplayPort alt mode has not been run on any
Tensor phone under Linux (their husky roadmap lists it as not run, *sourced*). The
docked half of the product rests on it: milestone M-C4.

What is known: Mesa lists the Mali-G715 at GLES 3.1 / Vulkan 1.4 (*sourced*). The
kernel half of that driver is in mainline Linux but not in the Pixel's 6.1 kernel
(*assumed*), so it needs a backport or a kernel bump. Whether the Pixel's display
driver works with a normal compositor, and whether the monitor appears as a connector
without Android's USB service, are both *assumed* and are the first things to test
(milestone M3).

## 6. Hardware bridges

For parts with no open driver, Android's vendor services run in a container and are
bridged to Linux. FuriOS on the FLX1s is a working example of every row except the
modem model.

| Part | Bridge | Risk |
|---|---|---|
| **Modem: data, SMS** | Vendor radio service + oFono's binder plugin, presented as ModemManager | Medium |
| **Modem: voice (VoLTE)** | Same, plus the IMS stack | **High.** No success report found for any Samsung modem this way. US carriers have no calls without it |
| Audio | PipeWire with the Android audio bridge | Medium; the Pixel's audio DSP is a known blocker |
| Camera | Android camera service bridge | High for quality, medium for "works" |
| Fingerprint | fprintd shim over the Android service (as FuriOS does) | Medium |
| Sensors, GPS, haptics | Existing bridges (sensorfw, geoclue provider, feedbackd) | Low |
| Wi-Fi, Bluetooth | Kernel drivers + firmware already on the phone | Low |
| Suspend | Android-style wakelocks, not normal Linux suspend | Medium; battery life depends on it |

**The bridge layer itself is thin for this phone.** The 9 Pro shipped on Android 14,
so it needs the Android 14 or 16 edition of Halium. The 16 branch is one developer's
work, last touched August 2026; existing distros ship the Android 13 edition
(*sourced/reported*). Expect to contribute to it, not just consume it.

## 7. System

- **Base: Debian stable** with the project's own package archive, kept
  package-compatible with Droidian and FuriOS (*decision*). It is glibc, the bridge
  packages already exist there, and XX-WM already runs on it. postmarketOS (renamed
  Nura in September 2026) classes Android-kernel ports as a stepping stone that can be
  archived at any time (*sourced*), so it is a second target for the shell and apps,
  not the base.
- **Kernel (amended 2026-11-12, owner's decision):** the mainline-based community
  tree first, because it is the shortest path to normal Linux graphics and DisplayPort;
  Google's 6.1 Pixel kernel built from source (GrapheneOS's tree, which is current;
  Google's manifest `android-gs-caimito-6.1-android16` is *sourced* but stopped in June
  2025) only as the fallback, kept compatible with the vendor modules. The plan and
  tooling are in [`pixel-9-bringup.md`](pixel-9-bringup.md) and `scripts/pixel/`. No
  Pixel boots until the serial adapter is here. Note the trend: Google's driver page lists the 9 Pro for Android 14 and 15
  only, and device trees reportedly stopped at 16 (*reported*).
- **Images:** built in public CI: a root filesystem plus Android-format boot images.
- **Install:** flash the project's slot and leave working Android on the other slot
  during development (the method the Pixel 6 port uses, *sourced*). A browser-based
  installer later.
- **Updates:** A/B, reusing the Pixel bootloader's retry-and-rollback (*assumed*
  feasible, unverified on this phone).
- **Verified boot:** the project's own key in the Pixel's secure element, bootloader
  re-locked (*sourced* that Pixels support this). Two channels: locked and verified,
  or unlocked and hackable. Almost no Linux phone has verified boot; this is a
  headline feature.
- **Encryption:** LUKS with an on-screen unlock at boot first. Tying the key to the
  security chip is a later research item.
- **Android apps:** a container (Waydroid-style) after the phone works as a phone. The
  Android kernel already has what containers need. Do not promise banking apps.
- **Vendor files:** Google's factory-image and driver pages say the files "may not be
  … redistributed" (*sourced*). So: the user installs a named stock build first; the
  project ships only its own kernel and userspace and uses the vendor partition
  already on the phone. A lawyer reads the licence text before any public release.

## 8. Project

Rules drawn from Asahi, GrapheneOS and postmarketOS (*sourced* where quoted in the
notes):

1. **One device family, stated.** Pixel 9 Pro first. Others only when someone owns
   them. GrapheneOS: "Broad device support is counter to the aims."
2. **An honest status table**, per feature, with objective tiers. It is the front page.
3. **Never promise** dates, camera parity or banking apps.
4. **Calls proven before any public launch.**
5. **Upstream first.** Fixes go to Omamobile, Hyprland, Mesa and the kernel trees (2026-12-08; originally Halium, libhybris, river, Mesa). Fund the Halium 16
   work; do not fork it.
6. **Shared governance written down early**, several equal voices. Asahi's lesson
   after its lead left in 2025.
7. **Money only into a project account** with a fiscal host.
8. **A name that can be trademarked** and contains no "Pixel", "Android" or
   "GrapheneOS". The owner picks; "XX-WM" stays the shell's name.
9. **Hardware in CI** as soon as there is a second phone to spare.
10. **No vendor files in the repos or images.**

Repositories: the existing monorepo keeps the shell and apps. New, separate: device
port (kernel config, boot images, bridge configuration), image builder, package
archive, installer, website with the status table.

## 9. Milestones

Each has an exit test. M3 and M5 are gates: failing one changes the product.

| | Milestone | Exit test | Where |
|---|---|---|---|
| M0 | Fix list | P0 and P1 items in `../xx-wm/docs/review-2026-11-11.md` closed | Any |
| M1 | Compositor prototype | Checklist passes on Hyprland (else sway): handset rules, keyboard resizes the app, lock survives a shell kill **and a profile reload**, windows survive a profile reload, monitor hot-plug, piercing-dots desk profile loads with the owner's binds | aarch64 laptop or Librem 5, then the Pixel |
| M2 | Docked session | Section 2 "Docked" works end to end through `xx-dock`, phone screen as trackpad (milestones M-C1 to M-C3 below) | Librem 5 or laptop |
| M3 | **Gate: Linux graphics on the Pixel** | Stock kernel boots to a shell; panel shows a picture through normal Linux graphics; touch works; the monitor appears. Software rendering is enough | Pixel 9 Pro (bring-up phone) |
| M4 | XX-WM on the Pixel | Handset profile and desk profile running on Hyprland, llvmpipe | Pixel |
| M5 | **Gate: calls** | SIM, data, SMS, then a voice call on the owner's carrier | Pixel |
| M6 | Acceleration | Open GPU driver working; browser usable on the monitor | Pixel |
| M7 | Daily-driver hardware | Audio, camera, fingerprint, GPS, suspend with acceptable standby | Pixel |
| M8 | Public alpha | Own key, re-locked bootloader, A/B updates, installer, status table, contributor guide | — |

**Convergence milestones (added 2026-12-08).** They run inside M1, M2, M4 and M6.

| | Milestone | Exit test | Where |
|---|---|---|---|
| M-C1 | piercing-dots desk profile | `xx-desk-piercing` builds from a pinned commit plus the overlay. The desk profile loads on Hyprland on aarch64 with every bind working. The app list in 4.3 is checked, with fallbacks set. `install.sh` is never run | aarch64 laptop |
| M-C2 | `xx-dock` | Mode is reconciled from what is connected, under 1 s after the debounce. 50 plug/unplug cycles of a monitor and a keyboard: no lost window, no lost lock, no stuck mode. Killing `xx-dock` mid-switch leaves a usable session. Panel-off with touch alive is checked. *2026-12-09:* daemon and fake-session tests in `xx-wm/dock/` (50-cycle soak, kill mid-switch); the device half is open | aarch64 laptop, then the Pixel |
| M-C3 | Trackpad | Move, tap, drag, two-finger scroll and right-click, three-finger workspace swipe. The keyboard button brings up xx-keyboard. No `/dev/input` access | Pixel (any second screen) |
| M-C4 | **Gate: DisplayPort out on caiman** | A USB-C monitor or dock shows up as a DRM connector, Hyprland puts an output on it, and hot-plug works. Needs the MAX77779 TCPC (`linux-omamobile` #97, merged), DP alt mode and the DP controller | Pixel + USB-C dock |
| M-C5 | Full desk | M-C1 to M-C4 on the Pixel with Panthor (M6): blur and inactive opacity back on, browser usable, a day's work done docked | Pixel |

**M-C1 status (2026-12-09).** Done without hardware:
- The package builds with makepkg in an x86_64 Arch container. It is `arch=any`.
- `Hyprland --verify-config` (0.57.2) reports `config ok` for the installed profile,
  loaded through `require("xx/active")`.
- The loaded binds match piercing-dots' key for key (111 keys). Only the 12 overlay
  keys change.
- The 4.3 app table is filled in.

Still open, on an aarch64 laptop:
- a real session with `xx-desk.target`;
- each bind pressed;
- the C5 merge and the pin moving to a piercing-dots main commit.

**If M-C4 fails:** the handset still ships. The docked desktop then needs one of two
things: a USB display adapter (DisplayLink-class, which needs a proprietary
userspace, so it is not a default), or carrying the DP driver from Google's 6.1 tree
forward to mainline ourselves.

**M1 status (2026-12-09):** the handset half is code and is tested against
fakes: the profile, the session, `xx-hypr-ipc` and the shell adapter (4.4). The
checklist itself has not run on hardware yet.

M0–M2 need no Pixel and start now. M3 needs the bring-up phone, a serial debug adapter
and a DisplayPort dock. M3 and M5 can run in parallel once there is a shell.

**If M3 fails** (no usable Linux graphics): the handset can still be built on route C
with phoc, but the docked desktop is not solved on this phone. Decide then whether to
forward-port the hwcomposer backend or wait for mainline.

**If M5 fails** (no voice): the device is a pocket Linux computer with data, and voice
is SIP. That is still new, but it is a different pitch, and rule 4 says not to launch
it as a phone.

## 10. Risks, ranked

1. Voice over LTE on the Exynos modem.
2. The Pixel display driver not behaving as normal Linux graphics, or the monitor not
   appearing.
3. The open GPU driver against a 6.1 kernel.
4. The Halium base for Android 14/16 being immature.
5. Google publishing less device code over time, for a phone supported to 2031.
6. Battery life under Android-style power management.
7. Hyprland release churn and ABI breaks (mitigated by pinning, the one-week hold,
   the hardware gate before promotion, IPC only and no plugins, and the sway
   fallback). *Replaced river's bus factor, 2026-12-08.*
8. DisplayPort alt mode on Tensor G4 under mainline: nobody has run it (M-C4).
9. Maintainer burnout: one person cannot carry a phone OS. Governance and scope rules
   in section 8 exist for this.

## 11. Decisions the owner still has to make

Settled since this was written:

- The OS name is **xx-os**. Apps drop the `xx-` from visible names and keep it in
  commands, ids and data directories.
- The bring-up phone is a **Pixel 9 Pro (`caiman`)** (owner, 2026-12-05), the
  target itself. It replaces the Pixel 9 (`tokay`) named on 2026-11-12: same Tensor G4
  and modem, so the bring-up scripts keep tokay selectable (`XXOS_DEVICE=tokay`). Its
  other slot keeps stock Android as the fallback. Plan: `pixel-9-bringup.md`.
- The carrier is **Verizon**. A 1.8 V USB serial adapter is on order for M3.

- **Compositor: Hyprland**, with piercing-dots as the docked desktop (owner,
  2026-12-08). Section 0, revision 2026-12-08.
- **C1-C5 accepted as recommended** (owner, 2026-12-09):
  - **C1.** A keyboard with no monitor keeps the handset layout and adds the
    piercing-dots binds.
  - **C2.** One lock program in both modes: the XX-WM lock (PIN pad, fingerprint),
    with a desk skin that copies the piercing-dots hyprlock look, in Fira Sans
    instead of Rubik (owner, 2026-12-09).
  - **C3.** One notification daemon in both modes: the shell's, shown on the
    monitor in desk mode. swaync is not started on the phone.
  - **C4.** The handset shell stays XX-WM, on Hyprland. From Omamobile we take the
    compositor-side pieces: their Hyprland build, the `phone.lua`-style rules, and
    the sensors and autorotate work.
  - **C5.** The host-profile hook goes into piercing-dots itself, so machine-specific
    lines load only on their own machine.
- **Clipboard history in every mode** (owner, 2026-12-09). Section 4.2.
- **A login keyring, unlocked at login** (owner, 2026-12-09): oo7, opened by the
  first PIN unlock after boot, or at once on a phone with no PIN. Section 4.2.
- **`xx-wm.service` retired** (owner, 2026-12-09): every session starts the shell
  directly.
- **Hyprland's high-risk hold stays** (owner, 2026-12-09): earliest promotion
  2026-12-20, after the test-pixel gate (`alarm-base.md` §2.1.1).

Still open:


- Whether phoc support continues for the FLX1s and Librem 5 (the design keeps it; it
  costs a backend).
- Verified-boot key custody: who holds the signing key and where.
- The key that signs app updates (review item P0.6): until it exists, "Update now"
  keeps building `main` unverified.
