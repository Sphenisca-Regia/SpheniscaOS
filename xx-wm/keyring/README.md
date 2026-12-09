<!-- SPDX-License-Identifier: MPL-2.0 -->
# xx-keyring

The phone's login keyring opens at the first PIN unlock after boot. This
helper is the glue between the shell's lock screen and **oo7-daemon** (the
Secret Service, `org.freedesktop.secrets`). Apps reach it through libsecret
as usual.

## How it works

- **The keyring's secret is not the PIN.** It is a random 32-byte master.
  oo7 gets it as 64 lowercase hex characters.
- **The wrap holds the master.** The file is
  `$XDG_DATA_HOME/xx-os/keyring.wrap` (mode 0600, directory 0700). It keeps
  the master encrypted once per PIN that may open it:
  - Argon2id (v0x13; 32 MiB, t=2, p=1 by default) turns the PIN and a random
    salt into a key;
  - XChaCha20-Poly1305 seals the master under that key.
- **A phone with no PIN** gets a `nopin` entry. It has the same shape but
  protects nothing, just as the phone asks for nothing.
- **First unlock.** The lock screen checks the PIN with the root helper. When
  it matches, the shell runs `xx-keyring unlock` with the PIN on stdin. The
  helper unwraps the master and hands it to oo7-daemon over its PAM socket
  (`/run/user/<uid>/oo7-pam.sock`, as a `(ysayay)` GVariant message).
- **First boot.** oo7's keyring is still empty and accepts any secret, so the
  master becomes the keyring's secret.
- **PIN change.** The keyring is never re-keyed; only the wrap changes:
  1. `add` wraps the master under the new PIN as well.
  2. The root helper changes the PIN.
  3. If that worked, `unlock` with the new PIN prunes the old entry.
  4. If it failed, `drop` removes the new entry.

  At every point one PIN that the phone accepts opens the wrap. A crash
  between the steps leaves both PINs in the wrap until the next unlock.

  Setting the first PIN skips step 1: the `unlock` in step 3 finds only the
  `nopin` entry and re-wraps the master under the new PIN. The shell runs
  every step in the background (`launcher/src/keyring_client.py`), with a
  15 s limit on `add`, so the lock and settings screens never wait on it.
- **No PIN.** The shell's start-up calls `unlock` with an empty PIN. A drop-in
  on `oo7-daemon.service` runs `unlock --auto` each time the daemon starts. It
  acts only when the wrap's single entry is `nopin`, so a daemon that crashes
  and restarts reopens the keyring by itself.
- **PIN phones after a daemon crash.** The shell sees the bus name go away
  and opens the keyring again at the next PIN unlock. Until then the keyring
  stays closed (the shell keeps no PIN).

## Commands

PINs come on stdin, one per line. They are never on the command line and
never printed.

| Command | stdin | Does |
|---|---|---|
| `xx-keyring unlock` | PIN (empty line = no PIN) | Creates the wrap the first time. A PIN that opens nothing while a `nopin` entry exists replaces it. Prunes the other entries. Hands the master to oo7. |
| `xx-keyring unlock --auto` | — | Hands the master to oo7 only if the phone has no PIN. Never writes. |
| `xx-keyring add` | current PIN, new PIN | Makes the new PIN open the wrap too. |
| `xx-keyring drop` | current PIN, new PIN | Removes the new PIN's entry, but only while the current PIN still opens the wrap. |

Exit codes:

| Code | Meaning |
|---|---|
| 0 | OK |
| 2 | Wrong PIN |
| 3 | A login keyring exists that the wrap did not make (it is left alone) |
| 4 | oo7-daemon unavailable or refused |
| 5 | The wrap could not be read or written |
| 64 | Usage |

Environment:

| Variable | Use |
|---|---|
| `XDG_DATA_HOME` / `HOME` | Where the wrap lives |
| `OO7_PAM_SOCKET` | The daemon's socket, if not the default |
| `USER` / `LOGNAME` | The user name sent to the daemon |
| `XX_KEYRING_WAIT_MS` | How long `unlock` waits for the socket (default 10000) |
| `XX_KEYRING_ARGON2=m_kib,t,p` | Cost for new entries (the tests use a cheap one) |

## Recovery

- **The wrap is out of step with the phone's PIN.** For example, the PIN was
  changed outside the shell, so `unlock` exits 2. From a terminal, as the
  user:

  ```sh
  xx-keyring add      # type the old PIN, Enter, the current PIN, Enter
  ```

  The next PIN unlock prunes the old entry.
- **Exit 3.** A keyring existed before the wrap: gnome-keyring's, or one that
  an app created with a password prompt before the first unlock. Either open
  it with its own password in a keyring app, or move
  `~/.local/share/keyrings` aside to start empty. The helper never deletes it.

## Limits

- The wrap is only as strong as the PIN against someone who copies the file.
  A 4–6 digit PIN falls to an offline search; Argon2 only slows it down.
  Binding the wrap to a device secret held by the root helper would close
  this (an open question for the owner).
- The old PIN's entry stays until the next unlock after a PIN change.
- The master is never rotated. A PIN change re-wraps it but does not replace
  it.
- Fingerprint unlock cannot open the keyring. It has no secret to unwrap
  with, so the first unlock after boot must be the PIN.
- oo7 0.7.1 replies "success" to every Unlock on its PAM socket, even with a
  wrong secret. The helper cannot tell whether the keyring opened; the wrap is
  what makes the secret right.
- The daemon's start hook runs inside oo7-daemon.service's sandbox. That
  sandbox, and the PAM socket's peer check under `PrivateUsers=`, are
  unverified on the device.

## Install

`../hypr/install.sh` installs everything with the Hyprland session:

| Source | Installed to | What it is |
|---|---|---|
| `target/release/xx-keyring` (`KEYRING_BIN`) | `$PREFIX/libexec/` | The helper; the shell (`launcher/src/keyring_client.py`) looks in `/usr/local/libexec` and `/usr/libexec` |
| `data/org.freedesktop.secrets.service` | `$PREFIX/share/dbus-1/services/` | Session activation: the bus asks systemd for `oo7-daemon.service` and never runs a daemon itself (`Exec=/bin/false`), so there is never a second one |
| `data/oo7-daemon-xx-keyring.conf` | `$PREFIX/lib/systemd/user/oo7-daemon.service.d/xx-keyring.conf` | `ExecStartPost=-…/xx-keyring unlock --auto` |

`xx-wm-hyprland-session.target` wants `oo7-daemon.service`, so the daemon is
up before the first unlock. In other sessions the shell's first unlock asks
the bus to activate it. The package is ALARM's `oo7` (`scripts/alarm/packages.tsv`).

The shell runs the helper only in the real session (`XX_WM_SESSION=1`);
`XX_WM_KEYRING=0` turns it off, `XX_WM_KEYRING=1` on, and
`XX_WM_KEYRING_HELPER` names another binary (the shell's tests use a fake).

## Build and test

```sh
cargo build --release --locked   # target/release/xx-keyring
cargo test --locked
```

`tests/fake_oo7.rs` runs the real binary against a fake PAM socket. The cases
are:

- first unlock;
- wrong PIN;
- PIN change and rollback;
- no PIN and `--auto`;
- a daemon that crashes and restarts from its store;
- daemon down;
- a foreign keyring;
- usage errors;
- PINs and the secret never reaching the output.

The GVariant encoder is checked against bytes that GLib itself produced.
