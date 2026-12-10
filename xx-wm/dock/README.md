# xx-dock

The xx-os dock controller (design: `docs/pixel-9-pro-design.md` §4.2,
milestone M-C2). It works out the mode from what is connected, and makes the
one Hyprland session match.

| Mode       | When                                          | `xx/active` link | `xx-desk.target` |
|------------|-----------------------------------------------|------------------|------------------|
| `handset`  | no external monitor, no hardware keyboard      | `handset/`       | stopped          |
| `keyboard` | a hardware keyboard, no external monitor (C1)  | `handset/`       | stopped          |
| `desk`     | an external monitor, with or without keyboard  | `desk/`          | started          |

An **external monitor** is any enabled Hyprland output whose name does not
match `internal_outputs` (default `DSI-*`, `eDP-*`, `LVDS-*`) or
`ignored_outputs` (default `HEADLESS-*`, `FALLBACK`).

A **keyboard** is an input device with all of these:

- `ID_INPUT_KEYBOARD=1` in the udev database;
- all 26 letter keys in its `KEY` capability bitmap;
- on the USB (0x03) or Bluetooth (0x05) bus;
- not virtual (not bus 0x06, not under `/devices/virtual/input/`; Bluetooth
  keyboards behind `uhid` count);
- not a touchscreen, not named `gpio-keys`, `squeekboard` or `xx-keyboard`;
- not a security key (below), and not in `ignored_keyboards`.

**Security keys** never count by default. Many YubiKeys and other FIDO/U2F
tokens have a HID keyboard interface with every letter key, to type one-time
passwords, and would otherwise switch the phone to keyboard mode. The
built-in list (`SECURITY_KEY_IDS` in `src/keyboard.rs`) matches USB
`vendor:product` ids taken from the USB ID database (`usb.ids`, hwdata
2026.06.26): Yubico (1050), Nitrokey FIDO (20a0:4287, 42b1, 42b2), Feitian
Multipass FIDO (096e:085a) and SoloKey (1209:5070, 50b0). As a second net,
any device whose name contains `YubiKey`, `Security Key`, `FIDO` or `U2F`
(any case) is left out too. `ignored_keyboards` adds to this list;
`ignore_security_keys = false` turns the built-in list off.

`xx-dock keyboards` lists every input device with its verdict.

## How it works

It reconciles; it does not toggle. Each run reads what is connected now
(`hyprctl -j monitors all`, `/sys/class/input` plus `/run/udev/data`) and
changes only what differs. A run happens:

- at start;
- one debounce (`debounce_ms`, 1 s) after the last hot-plug event of a burst,
  capped at five debounces when the events never stop;
- after connecting to a Hyprland that started or restarted;
- after a failed run, backing off from 1 s to 30 s;
- every `resync_s` (120 s; 0 turns it off) with no event, to catch anything
  missed;
- on `xx-dock reconcile`.

The events are Hyprland's `monitoradded`, `monitoraddedv2`, `monitorremoved`
and `monitorremovedv2` on `$XDG_RUNTIME_DIR/hypr/<sig>/.socket2.sock`, and
kernel uevents for the `input` subsystem (netlink, `NETLINK_KOBJECT_UEVENT`).
The event socket is reconnected whenever it closes; the instance is the one in
`$HYPRLAND_INSTANCE_SIGNATURE` if it is alive, else the newest live one.

A failed monitor or keyboard query changes nothing.

### Apply order

1. Journal `pending` (`$XDG_RUNTIME_DIR/xx-dock/applied`), before the first change.
2. Leaving desk: `systemctl --user stop xx-desk.target`.
3. Point `$XDG_CONFIG_HOME/hypr/xx/active` at `<profiles_root>/{handset,desk}`
   (new link, then `rename`: atomic). A real directory there is left alone,
   with a warning.
4. Write the mode file.
5. `hyprctl reload`, when step 3 changed the link or step 4 changed the
   mode Hyprland reads, or when an earlier apply to this Hyprland was cut off.
6. Entering desk: `systemctl --user start xx-desk.target`.
7. Entering desk: move each numbered workspace with windows from the phone
   panel to the external monitor with the lowest id
   (`hl.dsp.workspace.move({workspace = N, monitor = "NAME"})`). The
   workspace the user is looking at moves last, so it keeps focus. Moves happen
   once per dock: a window put back on the panel while docked stays there.
8. Journal `done`.

A kill at any step leaves a usable session. Until the reload, Hyprland runs
the old, complete config. The link is replaced atomically. The next start sees
the `pending` journal and finishes the job, reloading even if the files
already match.

## Interfaces

### Mode file: `$XDG_RUNTIME_DIR/xx-dock/mode`

One word and a newline: `handset\n`, `keyboard\n` or `desk\n`. Written
atomically (temp file, `fsync`, `rename`). A missing or unreadable file means
`handset`. The handset profile's `mode.lua` and `xx-hypr-ipc` read it this way.
The directory is mode 0700.

### Status: `$XDG_RUNTIME_DIR/xx-dock/state.json`

Written after every run, and returned by `xx-dock status`:

```json
{
  "version": 1,
  "mode": "desk",
  "docked_phone_screen": "trackpad",
  "instance": "<signature>",
  "outputs": [{"id": 0, "name": "DSI-1", "disabled": false, "internal": true, "external": false}],
  "keyboards": ["Fake USB Keyboard (input7)"],
  "last_actions": ["xx/active -> /usr/share/xx-os/hypr/desk", "..."],
  "warnings": [],
  "error": null,
  "updated_unix": 1765280000,
  "pid": 1234
}
```

`docked_phone_screen` is the setting (`trackpad`, `second-screen`, `off`). It
is stored and published here only; xx-dock does not act on it. Fields may be
added; existing ones keep their meaning while `version` is 1.

### Control socket: `$XDG_RUNTIME_DIR/xx-dock/control`

A Unix stream socket, mode 0600. One request line in, one reply line out:

| Request     | Reply                                                     |
|-------------|-----------------------------------------------------------|
| `mode`      | the mode word                                             |
| `status`    | the status document                                       |
| `reconcile` | runs now: `ok <mode>` or `error <text>`                   |
| `nudge`     | `ok`; a run follows one debounce later, like a hot-plug   |

It also keeps a second daemon from starting. There is no D-Bus interface:
the mode file and this socket cover the readers so far, with no new
dependency.

### Units

- `units/xx-dock.service`: the daemon (`Restart=on-failure`). It has no
  `[Install]` section (owner, 2026-12-09): `xx-wm-hyprland-session.target`
  (`../hypr/session/`) starts it by name, the one way it starts, so there is
  nothing to `systemctl --user enable`. That target imports the environment
  first, `HYPRLAND_INSTANCE_SIGNATURE` and `XX_OS_HYPR_DIR` included.
- `units/xx-desk.target`: started in desk mode only. Desk-only programs use
  `PartOf=xx-desk.target` and `WantedBy=xx-desk.target`.

The daemon needs `XDG_RUNTIME_DIR` and `XDG_CONFIG_HOME` or `HOME`. It uses
`HYPRLAND_INSTANCE_SIGNATURE` from the user manager if it is there, and finds
the instance itself if not.

## Config

`$XDG_CONFIG_HOME/xx-dock/config.toml` (or `--config PATH`, or
`$XX_DOCK_CONFIG`). `config/xx-dock.toml` lists every key with its default
value. A missing file means all defaults; a bad value is warned about and its
default kept. `XX_OS_HYPR_DIR` sets the profile root when the config file
does not. `xx-dock config` prints the effective config.

## Command line

```
xx-dock [--config PATH] [run|once|mode|status|reconcile|keyboards|config]
```

`XX_DOCK_DEBUG=1` turns on debug logging. Under systemd, log lines carry
journal priorities.

## Code

| File | What |
|---|---|
| `src/mode.rs` | the mode decision (pure) and the dock target |
| `src/keyboard.rs` | keyboard qualification from udev properties (pure) |
| `src/inputs.rs` | reading `/sys/class/input` and the udev database |
| `src/hypr.rs` | event socket (through `hypr_ipc`), instance discovery, `hyprctl` |
| `src/uevent.rs` | the netlink uevent listener |
| `src/systemd.rs` | `systemctl --user` |
| `src/files.rs` | link, mode file, journal, atomic writes |
| `src/system.rs` | the traits every side effect goes through |
| `src/reconcile.rs` | one reconcile; the fake world and crash tests |
| `src/debounce.rs` | the debounce, on a caller-supplied clock |
| `src/daemon.rs` | the loop, status, and the real `System` |
| `src/control.rs` | the control socket |
| `tests/fake_session.rs` | the real binary against a fake Hyprland, `hyprctl` and `systemctl` |

Dependencies:

- `rustix`: the netlink socket with no `unsafe` and no C library.
- `serde_json`: `hyprctl -j` output and the status file.
- `toml`: the config.
- `xx-hypr-ipc` (`../hypr-ipc`, library `hypr_ipc`, ours): the event socket
  reader (with a 5 s connect timeout) and the mode file reader, so xx-dock and
  the shell read both the same way. Requests stay on `hyprctl`. The end-to-end
  tests fake that program, and moving the requests to the library's socket
  client would mean a fake request socket as well. The instance search (newest
  live instance when the signature is stale) stays here, because the library
  takes the instance from the environment only.

## Checks

```
cargo fmt --check
cargo clippy --all-targets -- -D warnings
env -u HYPRLAND_INSTANCE_SIGNATURE -u WAYLAND_DISPLAY cargo test
```

The end-to-end tests (`tests/fake_session.rs`) bind the fake Hyprland's
socket at `$TMPDIR/xd-<test>-<pid>/run/hypr/<signature>/.socket2.sock`, up
to 69 bytes more than `$TMPDIR`. A Unix socket path holds at most 107 bytes,
so `TMPDIR` must be an absolute path of 38 bytes or less. The default `/tmp`
fits. Where it is longer (a deep build directory, say), point `TMPDIR` at a
short directory of your own:

```
mkdir -p /srv/short/t
env -u HYPRLAND_INSTANCE_SIGNATURE -u WAYLAND_DISPLAY TMPDIR=/srv/short/t cargo test
```

A `TMPDIR` that is too long makes each end-to-end test stop with a message
naming the socket path and its length, before anything is started.

The tests never reach a real session. The daemon under test runs with a
cleared environment, `PATH` holds only the fakes, and every path is in a
temporary directory.
