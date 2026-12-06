# XX-WM — Design Spec

This document is the UI contract for XX-WM: every surface, theme, and gesture the shell provides. Anything the shell draws must conform to it.

## Design language — PiercingXX

Text-first. No icon grids, no app icons on home. Low visual noise, local-only customization, monochrome surfaces, large type, everything reachable by search or gesture.

## Home screen

- Up to **8 home slots**; each slot holds an app, a pinned shortcut, or a **folder**.
- Default layout (seeded on first boot, never overwrites user config):
  - **Notes** → daily note (`piercing-note` via piercing-dots, else first notes app)
  - **Audio** (folder) → Audiobook, Music
  - **Comms** (folder) → Phone, Text, Email, Chat, SoftPhone. Phone and Text bind to the device's telephony apps: xx-dialer and TxxT, else GNOME Calls / Chatty (the stack FuriOS and postmarketOS ship). The shell has no dialer or SMS window of its own; a Phone slot with no app bound opens whichever Phone app is installed.
  - **Calendar**
  - **Tools** (folder) → browser (labeled with its own name), Calculator, Camera, Photos
  - Members that don't resolve to an installed app are skipped; empty folders are not created; slots compact (no gaps).
  - **Every seeded name is a real rename**: seeding writes each label into `app_labels`, so drawer, search, and folders show the same names as home.
  - Seeding also hides stock clutter (shell-redundant apps like GNOME Settings, Software, Calls, phosh-mobile-settings) — hidden apps stay reachable via search.
- **Screen-fraction anchoring**: the widget block is centered on the **1/4 line** of the screen; the slot list is centered on the **2/3 line**.
- Widgets above the slots, in default order: **time, date, weather, battery** — individually toggleable, manually orderable, each with a configurable tap action (open default app / refresh weather / open chosen app). Weather is **on** by default. Date renders `Mon, Jul 20`.
- Alignment configurable (left/center/right); default **centered**.
- Long-press on home → **edit mode** (slot editing), not a wallpaper picker: per-slot ✕ / ↑ / ↓ / rename, "Add app" (drawer pick mode) and "New folder" while under 8 slots, plus Settings and Done entries. Widgets stay visible.

## App drawer

- **Bottom sheet, ~85% of screen height** — the top ~15% stays free so the drawer reads as a sheet, not a full-screen takeover. **Search lives at the bottom** where the thumb is. The keyboard opens only when the search field is tapped — never automatically.
- **Search results anchor at the bottom**, directly above the search field (and above the on-screen keyboard when open), within thumb reach: a short result set sits at the bottom of the list; a set that overflows the view reads from the top. The drawer rises above the keyboard, never behind it.
- Drawer rows use a **smaller type size** than home slots.
- Search can **auto-launch the single result**; `!query` falls back to web search.
- Sort: a single toggle cycling **A–Z ↔ install date**, plus a default sort setting (pinned-first, plain A–Z, or install date) in Settings → Launcher. No size or usage sorts.
- A–Z character jump strip on the right edge.
- Row order: folders first, then pinned apps (in pin order), then the rest per the active sort, then a synthetic **Launcher Settings** entry always last.
- **Folder rows expand inline**: tapping a folder drops its members open directly under the row as an indented drop-down; tapping it again (or a swipe right) collapses it. On expand, the folder row plus its members scroll to sit vertically centered. The expansion survives list refreshes and collapses automatically if the folder disappears.
- **Search-only items**: hidden apps, apps occupying home slots, and folder members are absent from the browse list but all surface in search results.
- Other launchers/shells never appear in the drawer at all, not even in search.
- Per-app rename labels (`app_labels`); the renamed label shows everywhere and search matches both the original and renamed name.
- Long-press a row → one plain action list: App info, Rename, Add to folder, Hide/Show, **Disable for…**, Pin/Unpin, Move up/down. (No uninstall — package ops are distro-specific.)
- Long-press an **expanded folder member** → the shared folder-member menu (see Folders) — identical on home and in the drawer.

### Disable for… (notification muting)

Mute an app's notifications for **1, 2, 4, or 8 hours**. While muted, the app's notifications are discarded by the notification daemon — no banner, no sound, not in the shade. The mute expires silently; no unmute action needed. Stored as `muted_apps: {app_id: until_epoch}`.

## Folders

Create, rename, delete, manage membership, manual reorder. **Folders expand as inline drop-downs** everywhere they appear:

- **On home**: tapping a folder slot drops its members open directly under that slot — same typography as home slots, wrap-width rows following the home alignment, no title, no close chrome. The slot list stays vertically centered and grows/shrinks around the expansion; **the widget block stays visible**. Tapping the folder again or launching a member collapses it; a home re-render (config change, app list refresh) collapses it too. Other gestures act normally — they don't force-dismiss the folder.
- **In the drawer**: members drop open indented under the folder row (see App drawer).
- **Long-press a member** (home or drawer) → one shared action menu: App info, Rename, **Disable for…** (apps only), Move up, Move down, **Remove from folder** (the Linux analog of Android's uninstall row — package ops are distro-specific).
- Expand/collapse uses a quick functional reveal (~120 ms); rows give pressed-state touch feedback. No nested folders.

## Dialogs & menus

Every dialog and action menu the shell draws (long-press menus, rename entries, confirm steps) follows the active theme's colors and the launcher font — no stock-toolkit styling. Text entries in dialogs commit on the keyboard's Enter/Done key, same as the confirm button.

## Gestures

| Gesture | Action |
|---|---|
| Swipe left on home | Launch the Swipe Left App (seeded: **Skippy**, resolved by app name — it installs as a PWA so its id varies; no app → Camera). Enable Swipe Left turns it off. |
| Swipe right on home | Launch the Swipe Right App (seeded: Camera; no app → the Phone app). Enable Swipe Right turns it off. |
| Swipe down on home | Swipe Down Action: Expand notifications, Web search, or Disabled |
| Double-tap home | Lock the screen when Double Tap to Lock is on (off by default; kept on Linux, where Android dropped it only because it needed the accessibility service) |
| Short swipe up from bottom | Home (system-level, via lisgd). Works over any screen, including recents. |
| Long swipe up from bottom | App switcher / recents, full-screen (system-level, via lisgd). Swipe down, tap the dim, or back resumes the current app — home is the short swipe. |
| Swipe up on home (mid-display) | App drawer (in-shell). The bottom bezel belongs to lisgd. |
| Edge swipe left/right | Back (system-level, via lisgd) |

Swipe left/right accept any app via `launch:<app_id>` bindings, alongside the fixed actions.

System-level gestures (swipe up, edge swipes) belong to lisgd + IPC because they must work over any app. On-surface gestures (left/right/down/double-tap on home) are GTK gesture recognizers handled in-process by the launcher.

## Themes

Eight presets + custom solid colors. Backgrounds are **solid colors only** — never wallpaper images.

| Preset | Mode | Background |
|---|---|---|
| AMOLED (default) | dark | `#000000` |
| Graphite | dark | `#111827` |
| Forest | dark | `#10261B` |
| Ocean | dark | `#0F1C2E` |
| Paper | light | `#F3EEE2` |
| Mist | light | `#E6EDF5` |
| Aura | dark | `#0d0b14` |
| Burgundy | dark | `#2A1018` |

Light/dark/system mode switch. Text size scaling and per-surface alignment. **Theme changes apply instantly** — no preview/confirm step.

## Fonts

Bundled options: **JetBrains Mono Nerd (default)**, Space Mono, JetBrains Mono, System Light, generic Monospace, plus user-imported custom font. Font applies launcher-wide. The base type scale is deliberately small (home slots ~27pt, clock ~42pt, drawer rows ~13pt) — 20% below the original sizes.

## Backup / restore

Versioned JSON export covering: home slots, folders + membership, pins, app rename labels, widget config + tap actions, theme, hidden apps, gestures, prefs. Excluded: PIN hash, launch counts, active mutes, custom font files. Restore never writes on invalid payload. A phone reflash should restore the launcher in one file.

## System surfaces

XX-WM *is* the system UI, so the shell owns every surface beyond the launcher. These extend the same design language and already exist in `launcher/src/`:

lock screen (6-digit PIN, fingerprint when hardware supports), notification shade + daemon, quick settings tiles, app switcher, call UI (calls are placed from the Phone app, texts live in TxxT), first-boot wizard, power menu, volume HUD (in-shell; brightness has no HUD), virtual keyboard (xx-keyboard, built on Stevia, with the PiercingXX layouts; squeekboard as the fallback), display/power management.

### Lock screen

The lock opens on a **glance view** and moves to a **PIN view** (owner, 2026-12-05: pull in whatever looks or works better elsewhere; the glance, the wake rules, the keypad around the sensor and the fingerprint flow below came from that). It keeps the PiercingXX look: theme colours, the configured font, glyphs as text, no images and no blur.

- **The glance**: the time, the date, a weather line (only a reading less than 3 h old, from the weather cache; the lock never fetches), the battery at the top right (the status bar is hidden under the lock), the newest notifications as cards, and the media controls. Taps never unlock.
- **Notification cards**: the three newest, newest first, each with the app, the summary and its age (`now`, `5m`, `3h`, `2d`); the rest are one line ("2 more from Signal and Mail"). A tap on a card opens it to more of its text; a second tap asks for the PIN and then opens the shade. A sideways swipe of a third of the card's width (or a flick) dismisses that notification. `lock_screen_notifications` picks the privacy: `summary` (default: the app and the summary), `full` (an opened card also shows the body), `private` (the app and "Unlock to read"), `count` (one line, no cards) or `off`. Do Not Disturb hides them all.
- **Swipe up (or type a digit) for the PIN view.** No PIN set → the swipe unlocks. The PIN view goes back to the glance after 15 s without a key press, wiping a part-typed PIN, and at once when the screen goes dark. Smart Lock trust skips the PIN, never the swipe.
- **6-digit PIN with escalating lockout**, kept over a fixed wait because it survives a shell restart and grows by 30 s with each wrong PIN past the threshold, up to 5 min.
- **The keypad is touch-only and sits above an under-display fingerprint sensor**: the keys end a little above the sensor so a thumb on the sensor never presses one, and a thin ring in the theme's text colour marks the sensor while the finger may unlock. The position comes from `fingerprint_sensor` (default: a per-board table; `"none"` for a sensor elsewhere or no sensor).
- **Fingerprint unlock** (fprintd over D-Bus) runs on the glance and the PIN view alike, whenever the lock is up on a lit screen and a finger is enrolled. "Touch the sensor to unlock" says so. The finger stops working, and the line says why, until the PIN is entered: after a restart, after 5 misses in a row, and 72 h after the last PIN. A PIN lockout stops the finger too.
- **Emergency** shows only where a modem may be (an unknown modem counts) and opens our emergency dial pad, which hands the call to the call UI. Without a modem the button becomes Medical info when that is set, and goes otherwise.
- **Waking**: a touch on a dark screen only wakes it; for 0.4 s after a wake, touches do nothing, so the waking touch never presses a key or a card. A double tap on the dark panel wakes it (`double_tap_wake`, on by default) unless the proximity sensor says the phone is covered, and never during a call. The clock is redrawn before the first lit frame. Hardware keys (power, volume) wake through the lock. A screen that goes dark while unlocked locks at once (`auto_lock_timeout` 0, the default).
- **Every screen locks.** The lock UI sits on the handset screen (the portrait output, else the built-in panel, else the first), or on the monitor while docked; every other connected monitor shows a plain surface in the theme's background color, including one plugged in while locked. If the monitor carrying the lock UI is unplugged while locked, the UI moves to the screen that should carry it now (the handset after an undock); when that screen turns or changes mode, the keypad refits. On river and other compositors with ext-session-lock, the compositor holds the lock: a shell crash leaves every screen locked, and the restarted shell comes back on the lock. On phoc the lock is an overlay behind phoc's shell-mode shield.
- **Calls and the power menu over the lock.** An incoming call shows the full call screen over the lock (Answer, Decline); answering keeps the phone locked and shows the in-call controls there; when the call ends the lock is back. The power key's long-press menu also opens over the lock. Banners stay off while locked. With ext-session-lock these show inside the lock surface on the handset screen, looking the same as on phoc.

### Docked (river)

- **The phone screen** follows Settings › Connected devices › When docked › Phone screen: **Trackpad** (default) is pure black with the backlight at 0, and touches drive the monitor's pointer (one finger moves, tap clicks, two-finger tap right-clicks, two-finger drag scrolls with the content following the fingers, tap then touch-and-move drags); **Second screen** leaves the phone a normal phone screen; **Off** powers the phone's output down and ignores touches. Nothing is drawn on the black screen.
- **The pointer stays on the monitor** (it lands in the middle on dock and never wanders onto the black phone). The on-screen keyboard is off while the phone is black.
- **Calls, banners, the power menu and the lock screen show on the monitor**: an incoming call as a card down the right under the top bar and a banner as a card at the top right (same look as on the phone), the power menu and the lock full-screen. Locked with the phone as trackpad, the phone's lock cover is the trackpad too. A call answered docked carries on, full screen, on the phone after undocking.
- **Undocking** puts everything back: the phone shows what it showed, its backlight and keyboard return. A lock that started before docking keeps the phone lit until the PIN is in.

### Notification shade & quick settings

The layout and touch rules follow a phone shade the owner singled out ("the shade from omamobile alone is a drastic improvement UI wise"), redrawn in this design language: monochrome, the configured font, glyphs as text, no images. Credit for the adapted parts is in `THIRD_PARTY.md`.

- **One full-height sheet** on the theme's page color, with a grab handle at the bottom edge. Closing: a tap below the content, Escape or back; an upward drag that passes 60 px on release, or an upward flick of 900 px/s or faster. The sheet dims while it is pushed up, so letting go reads as closing. A pull down of 40 px over the header or tiles opens the full tile pages; over the notification list it just scrolls.
- **Header**: time over a caps date line, with the battery appended when it is known (`SAT 5 DEC · 44%`, `44%+` while charging, as on the status bar). Tapping it expands an inline text-first month calendar (no events, just the month). A caps **SETTINGS** text action on the date line opens Settings and collapses the shade. Privacy indicators sit beside it while a camera, microphone or location is in use. No power button: the power menu lives on the hardware key's long-press.
- **Now playing**: shown only while a player is playing or paused (a stopped player stays the media keys' target but leaves the card away; playerctld ranks after real players). It is an outline card, with title and source on the left and previous / play-pause / next glyph keys on the right (play-pause is the one inverted key). Under them run a 2 px progress line and a tabular `1:30 / 4:00`.
- **Tiles** are wide, two to a row. Each has a glyph, then a title over a state line, then a hairline and a chevron. Tapping the body toggles the tile. The chevron opens details: Wi-Fi and Bluetooth open their panel inside the sheet, other tiles open their Settings page. Holding a tile opens Settings. An "on" tile is filled and outlined in the foreground. The state line carries the real state (network, device, "No modem").
  - Missing hardware greys the tile and says why.
  - Missing software leaves the tile off the sheet.
  - The collapsed sheet shows the first four tiles. A quiet chevron opens the rest as pages of `quick_tiles_page_size` with dots under them; swipe sideways to turn the page. The pencil beside the dots opens edit mode: tap to remove, hold and drag to move, tap under "Add tiles" to add, and Reset (asks once) restores the built-in order. The order is the `quick_tiles` config key.
- **Wi-Fi and Bluetooth panels** replace the tiles in the sheet, with a back glyph, the title, the radio's switch and a Settings glyph at the top.
  - Wi-Fi lists Connected, Available and "Saved, not in range". There is one row per network, strongest first. Tap to connect, or to join with an inline password field. Hold for Disconnect or Forget. An 802.1X network goes to Settings.
  - Bluetooth lists Paired and Available. Unnamed devices sit behind a "Show N unnamed devices" row. Tap to connect or pair; the pairing code is asked inline. Hold for Disconnect, Rename or Forget. The battery shows when the device reports it.
  - Failures read in words ("Wrong password", "Pairing failed. Check the code"). A Bluetooth scan runs for 12 seconds.
- **Brightness and volume sliders** stay under the tiles: flat rows of glyph, a 2 px track with a bar thumb, and a tabular value. No brightness HUD.
- **Notifications** sit below, flat on the sheet like an inbox: a caps NOTIFICATIONS caption with the count, then hairlines between rows. The title runs up to two lines and the body up to four, and runs of one app share a header.
  - A row follows the finger sideways past a 12 px dead zone and fades as it goes. It leaves once it passes 35% of its width, or after a flick that way once it has moved a tenth; otherwise it springs back.
  - **CLEAR ALL** asks first: one tap turns it into **CLEAR ALL?** for four seconds, and a second tap clears. Resident rows stay.
  - With nothing to show, the whole section is hidden.
- One radius (8 px) and one 20 px gutter across header, media, tiles, panels, sliders and notifications.
- **Borders**: the CSS invariants in `todo.md` (no borders outside Settings) hold here with one exception. The shade's outlines are its own: the 1 px tile outline (dashed in edit mode), the media card's outline, and the outlined prompt in the Wi-Fi and Bluetooth panels. Everything else is borderless.

### Docked monitor (river with xxwm)

A monitor shows a **top bar and nothing else**; windows tile below it. The handset never gets these surfaces.

- **Top bar**: a 28 px strip on the theme's page color at the top of every monitor that is not the handset, with an exclusive zone so tiles sit below it. Left: the workspaces in use plus the one shown there (the shown one inverted, 4 px radius, like today in the calendar; a click shows another one on that monitor; a workspace the handset is showing is not listed), then the title of the window in front. Right: call state as an inverted chip (Incoming call / Calling / On call) while there is one, the notification count in a 1 px outline chip while there are any, the handset bar's state glyphs and battery, then the muted date (`Thu, Nov 12`) and the time. Every value comes from a source the shell already has; nothing is shown that is unknown. **Super+R** turns the bars off and on. Bars follow monitors in and out.
- **Launcher**: tapping **Super** alone or **Alt+Tab** opens the drawer search as a centered prompt in the upper third of the focused monitor: one 560 px outline panel (8 px radius) on the page color, a flat 16 px entry, a hairline, then up to eight 40 px rows (more scroll). Nothing is listed until something is typed. Same matches, renames, hidden apps, Launcher Settings row, `!` web row and single-result auto-launch as the drawer. The selected row is inverted. Enter opens it; Down/Up, Tab and Ctrl+J/K move the selection while typing; once moved down, j/k move, l opens and h goes back to typing. Escape, Super again, or a click outside closes it.
- **Keybind sheet**: **Super+/** shows the window manager's live binds (wm.conf overrides included) as a centered outline panel in up to three columns: caps section captions (Windows, Workspaces, Shell, Apps, Media), sentence-case action on the left, muted keys on the right. H/J/K/L and the arrows for one verb share a row, as do Super+1…0 and two keys for one action. Escape, Super+/ again, or a click outside closes it.

### Do Not Disturb

Modeled on the Pixel's DnD. One toggle silences notification sounds and banners; notifications still collect silently in the shade. Exceptions that always get through: alarms, **repeat callers** (same number calling twice within 15 minutes), and **starred contacts**. Optional schedules (days + start/end time). While active, the lock screen shows no notifications. State is config-backed so the notification daemon and call UI can consult it.

### Focus Mode

Modeled on the Pixel's Focus Mode. The user picks a list of distracting apps; while focus is active those apps render dimmed with a "paused" note on home and in the drawer, launching them is blocked, and their notifications are held silently and delivered when focus ends. **Take a break** pauses focus for 5/10/15 minutes, then auto-resumes. Optional schedule, sharing the DnD schedule machinery. Focus and DnD are independent toggles.

### Settings scope

The in-shell Settings page holds system sections — the things a config file can't own: WiFi networks, Bluetooth pairing, cellular/APN, sound devices, battery/power, system updates, backup/restore actions, about — plus one **Home & launcher** page that is the Android launcher's preference screen row for row (Home Screen, Widgets, App Drawer, Gestures — see `docs/launcher-settings-parity.md`). Menus and pickers open as in-window bottom sheets, like the Android launcher's ActionSheet; the system edge swipes live under System › Navigation gestures. It replaces both GNOME Settings and phosh-mobile-settings for everything that applies to this shell. Every *shell* preference lives in `~/.config/xx-wm/` and is edited there, through home edit mode, or through the Launcher section. The shell hot-reloads the config file, so editing it in a terminal is a first-class workflow.

Theme presets are also offered as a dedicated Appearance surface on the Settings page so they can be changed without a keyboard.

The page opens on a **category menu** (Android Settings style): Network & internet, Connected devices, Display & appearance, Home & launcher, Sound, Battery, Apps, Privacy & security, Storage & backup, System — each row with a live one-line summary, each opening a subpage with a back chevron (back returns to the menu, then to wherever Settings was opened from; `settings.open:<section>` deep links land on the subpage scrolled to that section). Every subpage uses one row grammar (`settings_ui.py`), flat on the page like the Android xx-* apps' settings: caps caption, rows split by 1 px hairlines (none after the last), title + muted status subtitle + one trailing control (switch, thin muted chevron, or caps action), at most one muted footnote; typed values open a sheet instead of sitting inline; a continuous value is a slider row (title and tabular value on one line, a 2 px track with a bar thumb under them). The category menu is one flat list. Row titles are sentence case everywhere, 18 px; subtitles 14 px, captions 12 px (scaled by text size). A feature that is not on the phone has no row, and a reading that is unknown has no row.

## Non-goals

Icon packs, wallpaper images, widgets from third-party apps, animations beyond functional reveals, desktop multi-window tiling.
