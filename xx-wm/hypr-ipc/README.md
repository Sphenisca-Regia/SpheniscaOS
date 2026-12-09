<!-- SPDX-License-Identifier: MPL-2.0 -->
# xx-hypr-ipc

XX-WM's link to Hyprland (0.57, the Lua-config series). This crate has a
library (`hypr_ipc`) and a helper binary (`xx-hypr-ipc`). The handset shell
runs the helper and talks to it in JSON lines, through
`launcher/src/hypr_backend.py`. `xx-dock` (`../dock`) links the library for
its event socket reader (`events`) and its mode file reader (`mode`).

It reads Hyprland's two sockets in `$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/`:

- `.socket.sock` takes one request per connection: `j/clients`,
  `j/activewindow`, `j/locked`, `j/monitors all`, and `dispatch <lua>` for
  `hl.dsp.focus`, `hl.dsp.window.close` and `hl.dsp.dpms`.
- `.socket2.sock` sends `NAME>>DATA` events. Window events make the helper
  read the window list again.

Hyprland has no event for the lock state or for screen power, so the helper
polls the lock state every second. It also reads the xx-dock mode file
(`$XDG_RUNTIME_DIR/xx-dock/mode`) with the same rules as
`hypr/handset/mode.lua`.

## Usage

```text
xx-hypr-ipc shell        state out on stdout, requests in on stdin (see src/shell.rs)
xx-hypr-ipc events       Hyprland's events as JSON lines
xx-hypr-ipc windows | locked | mode
xx-hypr-ipc activate 0x… | close 0x… | workspace N | dpms on|off|toggle [MONITOR]
```

The exit status is 0 on success, 1 on failure and 2 on a usage error. When
`XX_HYPR_SOCKET_DIR` is set, it names the socket directory directly; the
tests use this.

## Safety

- The crate has no `unsafe` code.
- Outside tests there is no `unwrap` or `expect`.
- Malformed or overlong data on either socket or on stdin is skipped or
  reported, never a panic.
- A window or monitor is looked up before any dispatch, so a stale address
  cannot close the wrong thing, and an unknown monitor name cannot blank
  every screen.
- Only checked values (hex addresses, plain monitor names, integers) go into
  the Lua text of a dispatch.

## Build and test

```sh
cargo build --release      # target/release/xx-hypr-ipc; hypr/install.sh installs it
cargo fmt --check
cargo clippy --all-targets -- -D warnings
cargo test                 # a fake Hyprland on temp-dir sockets; no real session
```

The crate needs Rust 1.85 or later, and its only dependency is
`serde_json`.
