# Third-party code in XX-WM

XX-WM is MPL-2.0 (see [`../LICENSE`](../LICENSE)). The repository-wide
list of third-party parts is [`../THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).
This file lists code adapted into XX-WM, and into the phone images around it,
from other projects: each file named
here keeps the original copyright line and permission notice in its header
and carries `SPDX-License-Identifier: MPL-2.0 AND MIT`.

## Omamobile shell (MIT)

- Source: Omamobile, commit `c6d2172` (2026-12-05),
  `packages/omamobile-shell/plugins/omamobile.quicksettings/`
- Holder: Copyright (c) 2026 Derek Ross
- Licence: MIT (`packages/omamobile-shell/LICENSE`)

What was taken, rewritten in Python and GTK4 rather than copied:

| XX-WM file | Taken from | What |
|---|---|---|
| `launcher/src/shade_model.py` | `TilesModel.js`, `NotificationsModel.js`, `NotificationRow.qml`, `QuickSettings.qml`, `MediaModel.js` | The tile-layout rules (sanitize, parse a list, move, add, remove, pages, quick row, the "always one page" rule), the mobile-data signal-bar rule, the notification swipe outcome (35% of the width, or a 900 px/s flick past a tenth), the row fade, the sheet's pull and close distances, the confirm timeout, the unavailable-state wording ("No modem" and the like), the media card's rules (only a playing or paused player, playerctld after real players, the `m:ss` / `h:mm:ss` time line). The tile catalogue, glyphs and keys are XX-WM's own. |
| `launcher/src/shade_panels.py` | `WifiPanel.qml`, `WifiModel.js`, `BluetoothPanel.qml`, `BluetoothModel.js` | The Wi-Fi and Bluetooth panels that open in the sheet: one row per network (the strongest), connected first, the rest by signal then name; the "Connected / Available / Saved, not in range" and "Paired / Available" sections and the "Searching…" line; what a tap and a hold do; the status lines ("Connecting…", "Saved", "Connected · 80%", "No name"); the failure wording ("Wrong password", "Network out of range", "Pairing failed. Check the code"); unnamed devices behind a "Show N unnamed devices" row; the device-kind rules (LE appearance, Class of Device, icon name) and their glyphs; the pairing prompts and PIN/passkey checks. NetworkManager and BlueZ are reached through XX-WM's own `system_settings`. |
| `launcher/src/shade_tiles.py` | `Tile.qml`, `EditTile.qml`, `SliderRow.qml`, `QuickSettings.qml` | The wide tile's anatomy (glyph, title and state line, a hairline divider and a chevron for details), the greyed unavailable tile, the edit-mode tile with its add/remove badge, the page dots and edit button below the pages, the slider row's glyph-track-percent layout. Drawn with XX-WM's monochrome theme colours and font; outlines and fills are XX-WM's own. |

## Omamobile lock screen and fingerprint (MIT)

- Source: Omamobile, commit `c6d2172` (2026-12-05),
  `packages/omamobile-omarchy/patches/` and
  `packages/omamobile-shell/plugins/omamobile.fingerprint/`,
  `packages/omamobile-shell/bin/omamobile-fp-enroll`
- Holder: Copyright (c) 2026 Derek Ross
- Licence: MIT (`packages/omamobile-omarchy/LICENSE`,
  `packages/omamobile-shell/LICENSE`). Nothing was taken from the files
  under `LICENSE.omarchy`.

What was taken, rewritten in Python and GTK4 rather than copied (their lock
is QML patches; ours shares no code with it):

| XX-WM file | Taken from | What |
|---|---|---|
| `launcher/src/lock_glance.py` | patches `0023` (the lock's glance view) and `0039` (the PIN view laid out around the fingerprint sensor) | The glance rules: cards newest first, the "N more from …" line, the 12 px drag decision between a card swipe and the swipe up, a card dismissed past 35 % of its width or by a flick, the 15 s return to the glance counted on the wall clock, the 0.4 s wake guard; the keypad ending above an under-display sensor. The board table, the privacy modes, the `fingerprint_sensor` key and the drawing are XX-WM's own. |
| `launcher/src/fprint_client.py` | `plugins/omamobile.fingerprint/SensorModel.js`, `bin/omamobile-fp-enroll` | The finger order for new enrolments, the enrolment and retry wording, and which final `EnrollStatus` results end an enrolment and whether they succeeded. The D-Bus client, the gate (restart, 5 misses, 72 h without the PIN) and the fake fprintd are XX-WM's own. |

Behaviour ported without code (ideas, written from the patch descriptions):
a touch on a dark screen only wakes (`0023`), double tap to wake with a
proximity check (`0029`), the clock right at a wake (`0038`). Stranded-lock
recovery (`0037`) was compared, not ported: XX-WM's ext-session-lock
takeover and the phoc shield already cover it.

## Omamobile Pixel 9 Pro package (MIT)

- Source: Omamobile, pull request #1581 (open when read, 2026-12-26), commit
  `78be360a65102aa41b32361c8ce6013b2a29e1b0`,
  `packages/omamobile-device-caiman/vendor/systemd/`
- Holder: Copyright (c) 2026 Derek Ross
- Licence: MIT (`packages/omamobile-device-caiman/LICENSE`)

These go into the phone's base image, not the shell. Paths are from the
repository root:

| Our file | Taken from | What |
|---|---|---|
| `scripts/alarm/sleep/10-sphenisca-sleep.conf` | `sleep.conf.d/10-omamobile.conf` | s2idle as the only sleep state |
| `scripts/alarm/sleep/sphenisca-cpuidle` | `system-sleep/omamobile-caiman-cpuidle` | Cores kept out of C2 across a sleep, the old values restored after |
| `scripts/alarm/sleep/sphenisca-wifi` | `system-sleep/omamobile-caiman-wifi` | The Wi-Fi driver unloaded for a sleep |
| `scripts/alarm/sleep/10-sphenisca-reboot-watchdog.conf` | `system.conf.d/10-omamobile-reboot-watchdog.conf` | A one-minute watchdog on a hung reboot |

The full MIT notice:

```text
MIT License

Copyright (c) 2026 Derek Ross

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

Where a later change takes code from another of its files, that file and
holder are added above.
