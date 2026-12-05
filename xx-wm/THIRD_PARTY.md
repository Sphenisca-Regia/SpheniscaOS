# Third-party code in XX-WM

XX-WM is MPL-2.0 (see [`../LICENSE`](../LICENSE)). The repository-wide
list of third-party parts is [`../THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).
This file lists code adapted into XX-WM from other projects: each file named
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
