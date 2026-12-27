# Omamobile review: what XX-WM can learn

A gap analysis of Omamobile (commit `c6d2172`), a Hyprland-based Linux
phone shell, against XX-WM. Omamobile's shell is MIT: the parts XX-WM adapts
are listed with their credit in [`../THIRD_PARTY.md`](../THIRD_PARTY.md).
Its phone, telephony and messaging apps are GPL-3.0-or-later. Their READMEs
informed this review, but none of their code was read for reuse. Its
Hyprland patches are ideas only.

**Refreshed 2026-12-26** against commit `44633f1e` (185 commits later) and the
open Pixel 9 Pro pull request #1581 at `78be360a`. What that added is in
"Refresh, 2026-12-26" near the end. Phone facts from the pull request are in
[`../../docs/pixel-9-bringup.md`](../../docs/pixel-9-bringup.md).

Areas are ranked by value to XX-WM against cost. Cost: **S** is under a
day, **M** a few days, **L** a week or more or needs compositor work.
"Done" names the commit on `agent/xxwm-omamobile`.

The rules this review keeps:

- text first, with no icon grids and no images;
- XX-WM's own lock screen;
- xx-keyboard, with squeekboard as the fallback;
- lisgd for the system gestures;
- both the phoc and the river (xxwm) back ends (as written; Hyprland has
  since replaced river, see "Not adopted" at the end).

## Summary

| Rank | Area | Adopt | Cost | State |
|---|---|---|---|---|
| 0 | Notification shade | The sheet's layout and touch rules | L | Done (0f9e9d5c, 64900d8b, 059c3f0c, 3bccba6d, 5847b7eb) |
| 1 | Display power | Confirm each mode change; retry a refused one; fall back cleanly | S | Done (de31c348) |
| 2 | Lock across output changes | Move the lock UI when its monitor goes; refit on resize | S | Done (85d28a30) |
| 3 | Power baselines | A repeatable floor measurement with its conditions | S | Done (9db83280) |
| 4 | Install and update UX | Battery gate on every update path | S | Done (3646bfc0) |
| 5 | Autorotate and sensors | A rotation policy with lock, hold-while-locked, sensor release | L | Proposed |
| 6 | First boot | Full, searchable time-zone list | S | Done (this branch) |
| 7 | Notifications | History that survives a shell restart | M | Done (2026-12-26) |
| 8 | Calls and SMS | Re-read the cell after registration changes | S | Not needed (ModemManager's signals do it) |
| 9 | Touch and gestures | Audit against 44 px targets and 8 px spacing | M | Done (2026-12-26) |
| 10 | Display power across rotation | Hold the frame while the output turns | L | Proposed (river) |
| 11 | OSK and layouts | Input-purpose variants (email, URL, terminal) | M | Done (2026-12-26) |
| 12 | Security posture | Portal prompts that time out deny; SSH only on USB | S | The shell's own prompts already end in no (pairing, system access, password); SSH only on USB not built, see §12 |
| 13 | Test and CI practice | Power A/B in the release checklist | S | Done (2026-12-26) |
| 14 | Audio routing | UCM verbs per device; speaker protection | L | Per device |
| 15 | GNSS | On-demand location through GeoClue | L | Deferred |
| 16 | Voice | Local dictation | L | Deferred |
| 17 | Settings | Nothing missing | — | No change |
| — | Text-only home widgets | — | — | Not adopted (conflicts with design.md §Non-goals) |
| — | Lock screen replacement | — | — | Not adopted (conflicts with design.md §Lock screen) |

## 0. Notification shade

**Omamobile:** a quick-settings sheet with wide two-column tiles in pages,
an edit mode, Wi-Fi and Bluetooth panels inside the sheet, a media card, and
notification rows with swipe, fling and clear-all rules.

**XX-WM:** `launcher/src/notification_shade.py`, `shade_model.py`,
`shade_tiles.py`, `shade_panels.py`.

**Adopted:** the layout and touch rules, redrawn in XX-WM's monochrome
type with glyphs as text. See design.md §Notification shade & quick
settings and THIRD_PARTY.md.

## 1. Display power: confirm and retry

**Omamobile:** a compositor patch retries a DPMS commit the driver
refused, every two frames for up to a second. Before suspend, the power
key waits up to 2 s for DRM to report the panel off.

**XX-WM:** `launcher/src/output_power.py` sent `set_mode` and trusted it.
On `failed` it dropped to the backlight at once. A mode the compositor
silently dropped left the panel lit, or dark, with the shell believing the
opposite.

**Adopted (de31c348):**

- Each change waits 750 ms for the compositor's `mode` event and is sent
  again twice before it is given up.
- A refused output gets a new power control and the mode again, up to
  three times. After that it falls back to the backlight.
- A failed wake turns the panel on with wlopm and restores the backlight
  (`display_manager.py`).

Tests: `tests/test_output_power.py::TestModeConfirmation` and
`tests/test_output_power_startup.py`.

## 2. Lock across rotation and output changes

**Omamobile:** a compositor patch reconfigures the lock surface when the
output's size changes, so a rotated or re-moded screen never shows a
stretched or clipped lock.

**XX-WM:** `launcher/src/session_lock.py`, `lock_screen.py`,
`dock_controller.py`. gtk4-session-lock unmaps a monitor's window when the
monitor goes and takes no second window for a monitor it already covers.
A lock UI on the docked monitor was lost for good when the dock was
unplugged while locked. The keypad was sized only when the lock was shown.

**Adopted (85d28a30):**

- When the UI's monitor goes, the UI moves into the cover of the monitor
  that should carry it: the dock's pick, else the handset rule. The dock's
  trackpad and black paint come off that cover first.
- A new monitor takes the UI when the target already has a cover.
- When the UI's monitor changes size, the keypad refits.

The compositor half is already river's: ext-session-lock surfaces get a new
configure on every output change.

## 3. Power baselines and how to measure them

**Omamobile:** each device has a recorded screen-off floor: the median of
12 `current_now` samples, with modem state, battery or cable, and gauge
calibration noted beside it. The floors range from about 80 to over 500 mA
across devices. An A/B script compares two builds.

**XX-WM:** `launcher/src/settings_battery_use.py` estimates per-app use
from CPU time. There was no whole-phone measurement and no agreed method.

**Adopted (9db83280):** `tools/power_baseline.py` and
[`power-baselines.md`](power-baselines.md).

- 12 readings 5 s apart, reported as the median ± MAD.
- The sign comes from the battery status, and power-only gauges are
  handled.
- It records the cable, DPMS and backlight, rfkill per radio, and gauge
  health and cycles.
- It warns when a run is a poor baseline.
- `compare` separates a change from noise and names conditions that
  differ.

The first floors on the FLX1s, Librem 5 and Pixel are an on-device todo.

## 4. Install and update UX

**Omamobile:**

- An update toast 2 min after login, then every 6 h.
- Updates refuse below 30% battery unless charging.
- The update runs as a user unit with its own log.
- Kernel and bootloader packages are held back.

**XX-WM:**

- `launcher/src/update_checker.py` checks 90 s after start, then daily,
  and snoozes for a week.
- `settings_updates.py` writes a log per run.
- `system_settings.power_for_update()` applies the 30% rule, but only the
  in-shell apk path called it.

**Adopted (this branch):** the owner-script path, which is the main update
path, now checks `power_for_update()` before it opens a terminal or runs
headless (`settings_page.py`, `tests/test_owner_update.py`).

**Not adopted:** holding back kernel and bootloader packages. The
distribution's update script owns package policy; the shell does not
second-guess it.

## 5. Autorotate and sensors

**Omamobile:**

- A daemon maps iio-sensor-proxy's orientation to output transforms 0–3.
  It keeps iio-sensor-proxy's hysteresis (35°, and a limit of 5 on the
  same axis) rather than its own.
- Rotation lock is a state file. While locked, the daemon releases the
  accelerometer (`ReleaseAccelerometer`), so the sensor can sleep.
- While the screen is locked, the output is held at its natural rotation;
  the wanted orientation applies at unlock.

**XX-WM:** none. No module claims the accelerometer and nothing sets an
output transform. `wm/src/wm.rs` decides "handset" by portrait geometry
(`rect.h > rect.w`), which a landscape-rotated phone would fail. The lock
UI's handset rule in `session_lock.handset_index` is the same rule.

**Adopt:** a `rotation.py` policy module:

- claim the accelerometer over D-Bus only while rotation is unlocked and
  the screen is on;
- apply the transform through wlr-output-management (river) or
  phosh-private/wlr-randr (phoc);
- add a Rotation lock tile to the shade;
- hold rotation 0 while locked;
- add a `rotation_lock` config key (default on) with a silent migration.

The handset rules in wm.rs and session_lock must first key on the
connector (DSI, eDP), not on the aspect ratio.

**Cost: L.** It needs both back ends, a wm.rs change tested on valkyrie,
and on-device checks of the sensor's axes on each phone.

## 6. First boot

**Omamobile:** the installer leaves a `firstboot.conf`, and each first-boot
step is idempotent. Onboarding asks for a name, then a PIN, then a
fingerprint.

**XX-WM:** `launcher/src/first_boot.py` already resumes a wizard
part-way through. It skips the PIN step when one is set, and has a theme
step and a tour. Its time-zone step offers 12 fixed zones (`_TIMEZONES`).

**Adopt:** list every zone in `/usr/share/zoneinfo` behind a search entry,
with the 12 as the first rows. Fingerprint enrolment belongs in the wizard
only on phones whose reader works under fprintd. **Cost: S.**

**Done:** `all_timezones()` reads `zone.tab` (one zone per country, so
Paris and Oslo are there) and `iso3166.tab` for country names. The step
lists the system zone, the 12, then the rest alphabetically. A search entry
filters by city or country ("new york", "germany") and moves the selection
to the first match. When nothing matches, the status line names the zone
Done will keep. Unreadable tables leave the 12. Fingerprint enrolment is
still open.

## 7. Notifications

**Omamobile:** live notifications and a history are stored on disk
(`live.json`, `history.json`; 100 rows, 24 h), so a shell restart loses
nothing.

**XX-WM:** `launcher/src/notification_shade.py` and `notif_daemon.py`
keep history in memory. A shell restart, which happens on every update,
empties the shade.

**Adopt:**

- Persist the history rows to `~/.local/state/xx-wm/notifications.json`,
  bounded the same way, written off the main loop.
- Do not persist bodies of notifications from apps under "Disable for…",
  or any whose hint says transient.
- Add a `notification_history_hours` config key (default 24).

**Cost: M.**

**Done (2026-12-26):** `launcher/src/notification_history.py`. 100 rows, 24 h,
0600, `0` turns it off and deletes the file. Muted apps never reach the shade's
rows, so they never reach the file; transient and resident notifications are
skipped. Text is stored, as Omamobile does. A restored row has no action
buttons. Tests: `tests/test_notification_history.py`.

## 8. Calls and SMS

**Omamobile** (from its apps' READMEs):

- With no modem, it waits for ModemManager's name rather than polling,
  and starts through D-Bus activation.
- The answer swipe completes at 0.6 of its travel.
- The cell is re-read at 1, 3 and 10 s after a change, then every 20 s.

**XX-WM:**

- `launcher/src/modem_monitor.py` already watches the name, uses
  `StartServiceByName`, and reports "no modem found" instead of
  failing.
- `call_screen.py` and `call_ui.py` own the call UI; TxxT owns texts.

**Adopt:** the short re-read schedule after a registration or technology
change. The first readings after a handover are often stale.
**Cost: S.** The 0.6 swipe threshold is worth comparing with
`call_screen.py`'s on a real call. Nothing else is missing.

## 9. Touch and gestures

**Omamobile:**

- Its touch plan sets 44 px targets with 8 px spacing, 14/12 px text and
  4.5:1 contrast.
- Back is a 14 px edge with a 56 px threshold.
- The home pill takes a 24/120 px swipe or a 350 ms hold.
- Drawer fling velocity is 350.
- Double-tap to wake must land within 0.4 s and 150 px, and is skipped
  when proximity reads near.

**XX-WM:**

- lisgd owns the system edges (design.md §Gestures), with
  `bottom_gesture.py` and `gesture_config.py` in the shell.
- `display_manager.py` handles the panel's `KEY_WAKEUP` double tap.

**Adopt:**

- A one-off audit of shell surfaces against the 44 px and 8 px rules, as a
  test over the CSS min sizes where it can be one.
- Skip the wake on a near proximity reading, which stops pocket wakes (done
  since).

The edge numbers stay lisgd's. **Cost: M.**

**Button heights done (2026-12-26):** the shade's expand, "Clear all", month,
edit and panel buttons, the app switcher's close button and the time-zone rows
were 28 to 40 px high and are now 44. `tests/test_touch_targets.py` fails on
any lower shell button. The quick tiles' chevron is still 34 px wide (it is as
high as its tile): 44 would cut the tile's title short.

**Spacing done (2026-12-26):** rows where two buttons sit side by side had 4 or
6 px between them and now have 8: the media controls, the header of the tile
editor, home edit mode, and the head and answer buttons of the shade panels.
Smaller gaps that remain are between lines of text or around a single button.

## 10. Holding the frame across rotation

**Omamobile:** a compositor patch holds the last frame for up to 500 ms
while an output turns, then animates the turn. Clients never show a
half-resized frame.

**XX-WM:** no rotation yet (§5). On river the compositor owns the frame.

**Adopt** with §5: xxwm can hold the layout commit until the clients
acknowledge the new size, and give up after a timeout. **Cost: L**, in
`wm/` with cargo tests on valkyrie. Not before §5.

## 11. OSK and layouts

**Omamobile:** 104 generated squeekboard layouts, plus email, URL and
terminal variants chosen by input purpose.

**XX-WM:** `launcher/src/osk.py` drives xx-keyboard, then Stevia, then
squeekboard (`KeyboardLink`), with layouts from `keyboard_layouts.py`.

**Not adopted:** the generated layout set (xx-keyboard has its own
layouts, design.md §System surfaces).

**Adopt:** check that xx-keyboard switches to an email, URL or terminal
layer from the text-input purpose that GTK already sends. **Cost: M**, in
xx-keyboard.

**Done (2026-12-26):** xx-keyboard already did this
(`xx-keyboard/src/pos-purpose.c`), but most of our own fields never said what
they hold. They do now: phone numbers, numbers and PINs get the keypad, email
and web addresses get their extra keys, and passwords are marked as passwords.
That last one matters beyond layout: hiding a field's text does not stop the
keyboard from learning it. `common/tests/test_entry_purpose.py` fails on a
hidden field without a password or PIN purpose.

## 12. Security posture

**Omamobile:**

- ufw allows SSH only on `usb0`.
- A portal prompt that times out counts as a deny.
- The lock screen never fetches art from the network.

**XX-WM:**

- `settings_firewall.py` gives each feature (SSH, wireless debugging,
  and others) its own ports in XX-WM's nft table, with ufw only where nft
  is missing.
- The lock screen shows no images (design.md).
- xxdb pairing is fingerprint-pinned, and trust lapses
  (`tools/README.md`).

**Adopt:**

- Confirm that every shell-side consent sheet resolves to deny on timeout
  or dismiss (a test per sheet).
- Let the SSH feature's ports be limited to the USB network interface,
  as an option.

**Cost: S.**

**SSH only on USB: not built (2026-12-26).** Only the bring-up initramfs
(`scripts/pixel/initramfs/init`) makes a USB network. The finished phone has
none, so the option would only cut SSH off. Look again if the phone gains USB
networking.

## 13. Test and CI practice

**Omamobile:** each package has its own test entry point, QML render
tests, screenshot tests and a power A/B script.

**XX-WM:** `scripts/check.sh` runs ruff, pyright and pytest, about 5,500
tests. CI is the repository's `.github/workflows/check.yml` in an Arch
container under xvfb. Screenshot tools are `tools/snap_*.sh`. The wm crate has cargo
tests.

**Adopt:** a power A/B row (§3) in the release checklist for any change to
display power, suspend or the modem. **Cost: S.**

**Done (2026-12-26):** "Cutting a release" in
[`../../docs/versioning.md`](../../docs/versioning.md) asks for it.

## 14. Audio routing

**Omamobile:** per-device UCM verbs (HiFi, Voice Call), hidden voice
PCMs, and a speaker-protection filter.

**XX-WM:** `launcher/src/call_ui.py` moves a call to the earpiece by
looking for a "Voice Call" card profile or an earpiece port through
`pactl`. `sound.py` only plays event sounds. Device UCM lives in the
device packages, not in the shell.

**Adopt** per device: the speaker-protection filter for phones whose amp
needs it, in the device's package. Bluetooth and headset call routing are
missing: `call_ui.py` knows only earpiece and speaker. **Cost: L**
across devices.

## 15. GNSS

**Omamobile:** the GNSS daemon starts on demand from a socket, with LTO
assistance data, behind GeoClue.

**XX-WM:** nothing. The shade header already has a location privacy
indicator.

**Deferred:** start ModemManager's location (or the device's GNSS) only
while a GeoClue client holds it. **Cost: L.** It depends on each modem.

## 16. Voice

**Omamobile:** dictation with Voxtype and Whisper.

**XX-WM:** none.

**Deferred:** a Whisper model is large, and dictation costs a lot of
power. If it comes, it should be an optional app that types through the
OSK's input method, not part of the shell.

## 17. Settings

**Omamobile:** a settings app with Display, Battery (charge limit
80–100%) and About.

**XX-WM:** `settings_display.py`, `settings_charging.py` (charge limit)
and the About section already cover it, and more. Nothing to adopt.

## Refresh, 2026-12-26

The project moved to its own organisation and added phones (Pixel 10 and 11,
Galaxy, Motorola, Xiaomi) and on-device AI packages. Its latest release is
still the developer preview of 2026-11-24.

**Taken:**

| What | Where |
|---|---|
| s2idle only, C2 and Wi-Fi sleep hooks, reboot watchdog (MIT, adapted) | `scripts/alarm/sleep/` |
| The Pixel 9 Pro panel's real brightness range (120 to 3271) | `launcher/src/backlight.py` |
| A failed update check is not "up to date" | `launcher/src/update_checker.py` |
| Notification history (§7) | `launcher/src/notification_history.py` |

**Left out:**

- *Charge guard:* our kernel's charger driver already applies the device
  tree's temperature table.
- *Power off at critical battery:* only after a test shows that a powered-off
  9 Pro stays off. If the PMIC restarts it, the phone loops and uses up slot
  B's tries.
- *CPU governor `rate_limit_us`:* no measured gain.
- *Clock-sync fix:* for systemd-networkd, which we do not use.
- *Monitor output plan:* research only there; our pinned kernel already has
  the driver.
- *On-device AI, new phones:* outside this project.

## Apps, 2026-12-26

A look at omamobile's own apps: omatel (`6ecceb9`), omaphone (`599598a`),
omamessages (`7f172fa`) and omacam (`4146803`). All four are GPL-3.0, so only
behaviour was taken and no code. Speed and reliability came first. Nothing
here has run on a phone yet.

Reliability:

- **Texts:** the message database now syncs every commit. A text that cannot
  be saved (full disk) stays on the modem, is tried again with growing gaps,
  and the owner is told once. A modem that appears late is checked for
  waiting texts.
- **Notes:** saves run in order on one worker. A failed save shows "Not
  saved" and is retried, and closing the window waits for writes.
- **Clock:** only a damaged database is set aside. A full disk or a lock no
  longer costs the alarms.
- **Settings, drafts and stores** in most apps go through
  `common/xx_phone/files.py`: write, sync, then rename, so a power cut leaves
  the old file or the new one.
- **Call history** is readable by its owner only.

Speed and battery:

- Clock, auth, auto, dialer rules and calendar stop their timers while the
  window is not shown (`common/xx_ui/ticker.py`). The audiobook player does
  the same.
- The text service no longer wakes every 5 seconds: a timer exists only when
  a resend is due.
- Files builds the first 60 rows of a folder at once and the rest while idle.
- Health data is imported in one transaction instead of one per day.

Look and use:

- Contacts: hold a number, address or date to copy it.
- Weather names the day when a reading is not from today.
- The music loading line stands still when animations are off.

Calls and texts:

- The answer screen can decline a call with one of three fixed texts.
- The text box counts texts once a message gets close to the limit.
- Auto-download loads pictures only from people you know; others wait for a
  tap.

Not built: **one background service for calls and texts.** Measured on a desktop
(2026-12-26), the dialer's policy service takes 20 MB and does not wake while
idle; 15 MB of that is Python and GLib. Merging would save about that much, and
a crash in the text service would then take call screening with it.

Left for later: group messages.

## Not adopted

- **Text-only home widgets** (OWL): not adopted (conflicts with design.md
  §Non-goals, "widgets from third-party apps", and §Home screen, where the
  widget block is XX-WM's own fixed set).
- **Lock screen replacement:** not adopted (conflicts with design.md §Lock
  screen and §System surfaces: XX-WM keeps its own lock UI on both back
  ends).
- **Icon-based tiles, artwork and branding:** not adopted (conflicts with
  design.md §Design language: text first, no images). The shade took the
  layout rules only.
- **Hyprland itself:** adopted since this review. The owner moved the
  compositor from river to Hyprland on 2026-12-08
  (`docs/pixel-9-pro-design.md` §0 and §4.1). XX-WM talks to it through
  `xx-wm/hypr-ipc` and loads its own handset and desk profiles
  (`xx-wm/hypr/`). river is frozen and is retired once Hyprland passes M1;
  phoc stays for the FLX1s and the Librem 5. The review's other rules hold.
  Omamobile's Hyprland patches stay ideas only.
