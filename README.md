# SpheniscaOS

A complete, minimal phone OS for Linux phones: the **XX-WM** shell and the xx apps. Website: [spheniscaregia.com/os](https://spheniscaregia.com/os/). (This repository was called `xx-os`; the old URLs redirect here.)

It runs today on phoc-based systems (postmarketOS, Mobian, FuriOS); the target is a Pixel 9 on Debian with the shell on the river compositor and a docked desktop on an external monitor ([`docs/pixel-9-pro-design.md`](docs/pixel-9-pro-design.md)). Python + GTK4/libadwaita today, moving to 100% Rust (everything new is Rust), phone-first (360×720, works down to 320 px wide).

| Directory | What it is |
|---|---|
| [`xx-wm/`](xx-wm/) | The shell: home, app drawer, shade, lock screen, calls, notifications, settings, power, privacy, screen time, captions tile. [`xx-wm/wm/`](xx-wm/wm/) is xxwm, its Rust window manager for river |
| [`xx-keyboard/`](xx-keyboard/) | On-screen keyboard, built on Stevia, with QWERTY, Colemak and Piercing Num layouts and glide typing |
| [`xx-contacts/`](xx-contacts/) | Contacts. Owns the phone's contact store and serves it over D-Bus |
| [`xx-dialer/`](xx-dialer/) | Phone app with call screening and spam blocking (the shell asks it before ringing) |
| [`txxt/`](txxt/) | SMS/MMS messaging (owns SMS on the phone) |
| [`xx-calendar/`](xx-calendar/) | Calendar. Owns its events (lossless iCalendar) |
| [`xx-calculator/`](xx-calculator/) | Expression calculator with history and scientific keys (offline) |
| [`xx-email/`](xx-email/) | Gmail client with offline outbox, snooze and background sync |
| [`xx-vitals/`](xx-vitals/) | Health and steps, synced to a self-hosted server |
| [`xx-share/`](xx-share/) | Nearby Share, compatible with LocalSend |
| [`xx-captions/`](xx-captions/) | On-device live captions and call transcription |
| [`xx-find/`](xx-find/) | Self-hosted Find My Device (built, not enabled) |
| [`xx-auto/`](xx-auto/) | Driving screen for a phone in a car mount (MPRIS media, maps, starred-contact calls) |
| [`xx-radio/`](xx-radio/) | Unofficial YouTube Music player: search, radio, queue, background playback, offline downloads |
| [`xx-audiobook/`](xx-audiobook/) | Self-hosted audiobooks from your own server: library, player, downloads, zones |
| [`xx-note/`](xx-note/) | Markdown notes as plain files, with labels, archive, trash and optional WebDAV sync |
| [`xx-weather/`](xx-weather/) | ZIP-code weather from the National Weather Service (US only), with saved locations and rain/freeze alerts |
| [`xx-files/`](xx-files/) | Tree-first local file manager: list/tree/grid, Trash with restore, share via xx-share |
| [`xx-auth/`](xx-auth/) | Offline TOTP/HOTP two-factor codes, encrypted at rest, Aegis vault files |
| [`xx-clock/`](xx-clock/) | Alarms, timers and clock with a schedule-owning user service that rings when the window is closed |

Each directory is a self-contained project with its own `meson.build`, tests and README. How the pieces talk to each other is in [`docs/dbus.md`](docs/dbus.md).

### Coming later

Ports of the Android apps still to come, after the current batch:

- **xx-maps:** offline navigation
- **xx-camera:** pro camera (burst HDR, manual, RAW)
- **xx-photos:** Immich client

## Install

The shell: see [`xx-wm/README.md`](xx-wm/README.md) (`sh xx-wm/scripts/install.sh`). Each app installs with meson from its directory:

```sh
cd xx-contacts && meson setup build --prefix=/usr && sudo meson install -C build
```

## Develop

```sh
python3 -m venv --system-site-packages .venv && .venv/bin/pip install pytest ruff
sh scripts/check-all.sh          # every project's tests + lint
sh scripts/check-all.sh txxt     # just one
```

GTK widget tests run on a virtual display (`gtk4-broadwayd`) and skip cleanly when it isn't installed.

## License

| Part | Licence |
|---|---|
| SpheniscaOS code (the shell, xxwm, the apps, `common/`, scripts) | Mozilla Public License 2.0 ([`LICENSE`](LICENSE)) |
| `xx-keyboard/` (a Stevia fork), `common/xx_phone/mmi.py`, the GNOME OSK layout | GPL-3.0-or-later ([`LICENSES/GPL-3.0-or-later.txt`](LICENSES/GPL-3.0-or-later.txt)) |
| Documentation (`docs/`, the READMEs) | CC-BY-4.0 ([`LICENSES/CC-BY-4.0.txt`](LICENSES/CC-BY-4.0.txt)) |
| Wayland protocol XML files | Their own MIT-style notices, inside each file |
| The names SpheniscaOS, Sphenisca and XX-WM, the wordmark and the logo | [`TRADEMARKS.md`](TRADEMARKS.md) |

Every source file says its licence in its `SPDX-License-Identifier` line. Details and origins: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md). The licensor is Sphenisca Regia LLC.
