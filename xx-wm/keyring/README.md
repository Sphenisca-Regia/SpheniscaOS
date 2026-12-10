<!-- SPDX-License-Identifier: MPL-2.0 -->
# xx-keyring

The phone's login keyring opens at the first PIN unlock after boot. This
helper is the glue between the shell's lock screen, the root helper
(`io.piercingxx.XXWM.Helper1`) and **oo7-daemon** (the Secret Service,
`org.freedesktop.secrets`). Apps reach it through libsecret as usual.

**The PIN is asked once after boot.** Later unlocks do not touch the
keyring, and **fingerprint never opens it**: a fingerprint match releases
no secret, so after a restart the saved passwords stay closed until the
PIN is entered once. This is the accepted design (owner decision,
2026-12); Settings → Screen lock and the Fingerprint section say it in
the user's words.

## How it works

- **The keyring's secret is not the PIN.** It is a random 32-byte master.
  oo7 gets it as 64 lowercase hex characters.
- **The wrap holds the master.** The file is
  `$XDG_DATA_HOME/xx-os/keyring.wrap` (mode 0600, directory 0700), format
  version 2. It keeps the master encrypted once per PIN that may open it:
  - the root helper's `KeyringKey(pin)` checks the PIN against its record,
    with the same counter and lockout as the lock screen's `VerifyPin`,
    and only for a PIN it accepts returns
    `HMAC-SHA256(pepper, "xx-os keyring key v2\0" || pin)`. The pepper is
    32 random bytes per user, readable only by root
    (`/var/lib/xx-wm-helper/keyring-pepper/<uid>.key`, see
    `../docs/helper.md`, "Keyring pepper");
  - Argon2id (v0x13; 32 MiB, t=2, p=1 by default) turns that key and a
    random salt into the wrapping key;
  - XChaCha20-Poly1305 seals the master under it. The header line
    `xx-keyring-wrap 2 <pepper id>` and the entry's parameters are the
    associated data, so they cannot be edited without breaking the tag.

  **A copy of the wrap is useless without the pepper.** Someone who copies
  the user's files gets entries sealed under HMAC outputs they cannot
  compute, so even a 4-digit PIN cannot be searched offline; online, every
  guess goes through the helper's lockout. The pepper id in the header
  names the pepper (it is an HMAC of a fixed string, not the pepper), so a
  pepper that was lost reads as "reset", not as a wrong PIN.
- **A phone with no PIN** gets a `nopin` entry, sealed under the helper's
  no-PIN key (the HMAC of the empty PIN). It protects nothing against the
  phone's own user, just as the phone asks for nothing, but a copy of it
  still cannot be opened elsewhere.
- **First unlock.** The lock screen checks the PIN with the root helper. When
  it matches, the shell runs `xx-keyring unlock` with the PIN on stdin.
  `xx-keyring` asks the helper for the key (the PIN is checked a second
  time; a match is not a miss), unwraps the master and hands it to
  oo7-daemon over its PAM socket (`/run/user/<uid>/oo7-pam.sock`, as a
  `(ysayay)` GVariant message). The caller's bus uid picks the helper's
  record: there is no polkit prompt.
- **First boot.** oo7's keyring is still empty and accepts any secret, so the
  master becomes the keyring's secret.
- **PIN change.** The keyring is never re-keyed; only the wrap changes:
  1. `add` asks the helper for both keys in one call
     (`KeyringKeyPair(current, new)`: one check of `current`, counted like
     any PIN attempt) and wraps the master under the new key as well. A
     wrong `current` or a lockout stops the change here, before `SetPin`.
  2. The root helper changes the PIN (`SetPin`).
  3. If that worked, `unlock` with the new PIN prunes the old entry.
  4. If it failed, `drop` removes the new entry.

  At every point at least one entry opens with the PIN the helper accepts
  at that moment: the new entry is on disk before `SetPin`, the old one
  stays until an unlock with the new PIN, and every write is one atomic
  rename after an fsync. The tests inject a crash before and after the
  rename of every write of a change, a failed change, a first PIN, a PIN
  removal and a version 1 migration, and check this each time
  (`src/ops.rs`, `crash_anywhere_*`). A crash between the steps leaves
  both PINs in the wrap until the next unlock.

  Asking for the new key in the same call is deliberate: after `SetPin`
  the helper would no longer accept the old PIN, so a separate call for the
  new key would leave a window where a crash strands the wrap.

  Setting the first PIN skips step 1: the `unlock` in step 3 finds only the
  `nopin` entry, asks the helper for the PIN's key and the no-PIN key
  together, and re-wraps the master under the PIN's key ("heal"). Removing
  the PIN is a change to the empty PIN: `add` puts a `nopin` entry next to
  the PIN's. The shell runs every step in the background
  (`launcher/src/keyring_client.py`), with a 15 s limit on `add`, so the
  lock and settings screens never wait on it.
- **The master is not rotated on a PIN change** (owner decision,
  2026-12). Rotating would mean re-encrypting oo7's keyring with a new
  secret, which oo7's PAM socket cannot do (it only unlocks), and a crash
  midway could leave a keyring no secret opens. What a rotation would buy
  (an old copy of the wrap opened with an old PIN) is already closed by
  the pepper: a copy needs the helper's pepper and the helper only accepts
  the current PIN.
- **Version 1 wraps** (`xx-keyring-wrap 1`, sealed under the raw PIN by
  earlier builds) still open once: the first `unlock` the helper accepts
  re-seals the master as version 2 in one atomic write, which is also what
  removes the version 1 entry. Nothing writes version 1 any more.
- **When the pepper is lost** (a reflash or a wipe of
  `/var/lib/xx-wm-helper/`), the helper makes a new one and the wrap names
  the old one: `unlock` exits 9 and changes nothing. The shell then shows
  **"Saved passwords from before the reset can't be opened"** in Settings
  → Screen lock, with **Start a fresh keyring**: that runs `xx-keyring
  reset` with the PIN, which moves the old login keyring and the wrap
  aside (renamed to `<name>.reset-<unix time>`, never deleted). A restart
  finishes it: the next unlock makes a fresh wrap and oo7 an empty
  keyring. The user's store is never replaced without that step. A wrap
  that does not parse is handled the same way. The pepper is never backed
  up, so nothing brings the old keyring back (see Limits).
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
| `xx-keyring unlock` | PIN (empty line = no PIN) | Creates the wrap the first time. A PIN that opens nothing while a `nopin` entry exists replaces it. Prunes the other entries. Migrates a version 1 wrap. Hands the master to oo7. |
| `xx-keyring unlock --auto` | — | Hands the master to oo7 only if the wrap's single entry is `nopin` and the helper holds no PIN. Never writes, never counts a miss. |
| `xx-keyring add` | current PIN, new PIN | Makes the new PIN open the wrap too. |
| `xx-keyring drop` | current PIN, new PIN | Removes the new PIN's entry, but only while the current PIN still opens the wrap. |
| `xx-keyring reset` | PIN | Only after exit 9: moves the old keyring and the wrap aside so the next unlock starts fresh. |

Every command but `unlock --auto` asks the helper first, so every wrong PIN
counts against the same lockout as the lock screen. `xx-keyring` holds the
PIN, the keys and the master in zeroizing buffers, turns off core dumps and
ptrace for itself, and never puts any of them in argv, a log, an error
message or an exit status.

Exit codes:

| Code | Meaning |
|---|---|
| 0 | OK |
| 2 | Stale: the helper accepted the PIN, but no entry opens with it (the PIN changed without the shell) |
| 3 | A login keyring exists that the wrap did not make (it is left alone) |
| 4 | oo7-daemon unavailable or refused |
| 5 | The wrap could not be read or written |
| 6 | The helper did not accept the PIN (counted) |
| 7 | Locked out; the seconds left are on stdout |
| 8 | The helper is unavailable, or too old for `KeyringKey` |
| 9 | Reset: the wrap was sealed under a pepper the helper no longer has, or is damaged. Saved passwords from before can't be opened |
| 10 | `reset` refused: the wrap still opens, or there is none |
| 64 | Usage |

Environment:

| Variable | Use |
|---|---|
| `XDG_DATA_HOME` / `HOME` | Where the wrap lives |
| `OO7_PAM_SOCKET` | The daemon's socket, if not the default |
| `USER` / `LOGNAME` | The user name sent to the daemon |
| `DBUS_SYSTEM_BUS_ADDRESS` | The helper's bus (default the standard system socket; the tests use a private bus) |
| `XX_KEYRING_WAIT_MS` | How long `unlock` waits for the socket (default 10000) |
| `XX_KEYRING_ARGON2=m_kib,t,p` | Cost for new entries (the tests use a cheap one) |

## Recovery

- **The wrap is out of step with the phone's PIN.** For example, the PIN was
  changed outside the shell, so `unlock` exits 2. From a terminal, as the
  user:

  ```sh
  xx-keyring add      # type the current PIN, Enter, the old PIN, Enter
  ```

  The helper checks the current PIN and releases the keys for both; the
  old PIN's key opens the wrap and the master is wrapped under the current
  PIN's key too. The next PIN unlock prunes the old entry. (So someone who
  knows the current PIN can test guesses for an old one this way without
  the guesses counting; they can already open the keyring with the current
  PIN.)
- **Exit 9.** See "When the pepper is lost" above: Settings → Screen lock
  → Saved passwords → Start a fresh keyring, or from a terminal
  `xx-keyring reset` (type the PIN, Enter), then restart.
- **Exit 3.** A keyring existed before the wrap: gnome-keyring's, or one that
  an app created with a password prompt before the first unlock. Either open
  it with its own password in a keyring app, or move
  `~/.local/share/keyrings` aside to start empty. The helper never deletes it.

## Limits

- Against someone with root on the running phone the pepper is no help:
  root can read it and the user's files both. It protects copies (a
  backup, a stolen home directory, another user's process reading a file
  left world-readable), not a compromised root.
- Python cannot wipe memory reliably: the helper zeroes its copy of the
  pepper after each HMAC, but the `hmac` module and the D-Bus reply keep
  their own copies until reused. The helper exits after a minute idle.
- **A reinstall erases saved passwords; the pepper is never backed up**
  (owner decision, 2026-12). Losing the helper's state (a reflash, a
  wiped `/var/lib`) loses the pepper, and with it every keyring sealed
  under it. A backup of the pepper, root-only or not, would put it next
  to the files it protects and undo the point of it: a copy of the wrap
  plus a copy of the pepper can be searched offline. So the user is told
  instead: Settings → Screen lock says "Saved passwords are tied to this
  phone: reinstalling the system erases them." after the PIN-once note
  (`launcher/src/settings_lock.py`, `KEYRING_DEVICE_NOTE`).
- **A phone with no PIN is protected by the pepper alone** (owner
  decision, 2026-12). Its `nopin` entry opens for anyone using the phone,
  as the phone itself does, but a copy of the wrap still cannot be opened
  anywhere else. That is the most a phone that asks for no secret can
  have: there is nothing the user knows to mix in.
- The old PIN's entry stays until the next unlock after a PIN change.
- The master is never rotated (see above).
- Fingerprint unlock cannot open the keyring. It has no secret to unwrap
  with, so the first unlock after boot must be the PIN.
- A reset moves the old files aside while oo7-daemon may still hold the
  old keyring in memory; if an app saves a secret before the restart, the
  daemon may write the old keyring back, and the next unlock then exits 3
  (unverified on the device).
- oo7 0.7.1 replies "success" to every Unlock on its PAM socket, even with a
  wrong secret. The helper cannot tell whether the keyring opened; the wrap is
  what makes the secret right.
- The daemon's start hook runs inside oo7-daemon.service's sandbox. That
  sandbox, whether it can reach the system bus for `KeyringKey` (`unlock
  --auto` exits 8 otherwise, and a no-PIN phone's keyring then opens only
  at the shell's start), and the PAM socket's peer check under
  `PrivateUsers=`, are unverified on the device.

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

`tests/fake_oo7.rs` runs the real binary against a fake PAM socket and a
fake helper on a private bus socket. The cases are:

- first unlock;
- wrong PIN, and the lockout applying to `KeyringKey`;
- PIN change, rollback, and recovery from a stale wrap;
- no PIN and `--auto` (and `--auto` refusing on a phone with a PIN);
- a version 1 wrap migrating to version 2;
- a lost pepper: exit 9, `reset`, and `reset` refused while the wrap opens;
- a helper that is down or too old;
- a daemon that crashes and restarts from its store;
- daemon down;
- a foreign keyring;
- usage errors;
- PINs, keys and the secret never reaching the output.

The PIN search skips only what is random by design: the test's temp
directory (it holds the process id) and lowercase hex tokens of exactly
the lengths the binary writes (32, 48, 64 and 96 characters). Random hex
holding "1234" then cannot fail a run by chance, while a PIN printed
anywhere else, even glued to a hex value, is still found;
`the_pin_check_ignores_random_hex_but_not_a_pin` checks both on fixed text.

The unit tests (`src/ops.rs`, `src/store.rs`, `src/wrap.rs`) add a copy of
the wrap without the pepper failing to open, and a crash injected before
and after every rename of every PIN change path.
`../tests/test_keyring_e2e.py` runs the built binary against the real
Python helper on a private D-Bus daemon (temp PIN store and pepper
directory, no polkit), when `XX_KEYRING_BIN` names it.

The GVariant encoder is checked against bytes that GLib itself produced.
