# Third-party code in XX-WM

XX-WM is MPL-2.0 (see [`../LICENSE`](../LICENSE)). The repository-wide
list of third-party parts is [`../THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).
This file lists code adapted into XX-WM from other projects: each file named
here keeps the original copyright line and permission notice in its header
and carries `SPDX-License-Identifier: MPL-2.0 AND MIT`.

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
