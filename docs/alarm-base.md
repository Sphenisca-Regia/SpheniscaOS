# Arch Linux ARM as the SpheniscaOS base

This page covers the Pixel 9 Pro (`caiman`, Tensor G4) userland on Arch Linux ARM
(ALARM, aarch64) instead of Debian trixie:

- the decision record;
- the package set;
- how the pinned, signed snapshot is taken;
- how a root filesystem and the bring-up initramfs are built from it, without an
  emulator;
- how a rolling base is kept safe for phones.

The scripts are in `scripts/alarm/`.

Status, 2026-12-05:

- one real snapshot exists and has been verified;
- the root filesystem builds from it;
- the initramfs builds from it.

Nothing has been booted. The Debian path is unchanged and is still the default
(`XXOS_DISTRO=debian`).

Evidence tags as in the design doc: *verified* (done or read by us, with the date),
*sourced* (a public page), *assumed*.

## 1. Decision record

**Accepted by the owner, 2026-12-05: "yes arch officially"** (answers in section 8).

**Decision (proposed; owner preference of 2026-12-05).** The owner would much prefer
ALARM over Debian, *if practical*. This work tests "if practical". On the evidence
below it is practical, at the costs listed. The design docs still say Debian. The edits
that would change them are proposed in section 9 and have not been applied.

### 1.1 Evidence

The base comparison is from the Tensor G4 survey (`research/zumapro-survey/survey.md`
§5, 2026-12-05). The Debian columns are taken from the survey as written and were not
re-checked here. Every ALARM version below was re-checked against the lock of snapshot
2026-12-05 (*verified*).

| Need | Debian trixie (backports) | ALARM in the 2026-12-05 lock |
|---|---|---|
| Mesa ≥ 26.3: Mali-G715 under Panthor | 25.0.7 (26.1.6) | mesa 1:26.3.1-3, vulkan-panfrost 1:26.3.1-3 |
| Mali CSF firmware `arm/mali/arch11.8/mali_csffw.bin` | no (yes, firmware 20260916) | linux-firmware-other 20261124-1 has it (299008 bytes, *verified*) |
| river 0.5 (XX-WM's compositor until 2026-12-08; frozen until M1) | not in Debian | river 0.5.0-1 |
| zig 0.16 (to build our patched river; frozen with it) | not in Debian | zig 0.16.0-1 |
| wlroots 0.20 | 0.18 | wlroots0.20 0.20.2-1 |
| GTK4 / libadwaita / gtk4-layer-shell | 4.18.6 / 1.7.6 / 1.0.4 | 1:4.24.2-1 / 1:1.10.0-1 / 1.3.0-1 |
| python-gobject | 3.50.0 | 3.58.1-1 |
| Rust | 1.85.1 (1.98.1) | 1:1.100.1-1.1 |
| systemd | (not compared) | 262.2-1 |
| Hyprland 0.57 (the compositor from 2026-12-08; added 2026-12-09, not in that lock) | 0.55.2 in trixie-backports | hyprland 0.57.2-3 in ALARM `extra` on 2026-12-09 (section 2.1.1) |

Other facts:

- **XX-WM already targets pacman** (*verified*, 2026-12-05).
  - The installer has a pacman package list (`xx-wm/scripts/install.sh`, around lines
    139 and 171).
  - CI runs in `archlinux:latest`.
- **The survey's "mirrors HTTP only" is not true of every mirror.**
  `https://ca.us.mirror.archlinuxarm.org` answers over HTTPS with a valid certificate
  (HTTP/2 200, *verified* 2026-12-05 21:34Z). The snapshot uses that mirror by name
  (`ALARM_MIRROR`, `scripts/alarm/lib.sh`). The trust does not rest on the transport
  anyway (section 3).
- **ALARM does not sign its repository databases**, and has no official archive or
  snapshot service (*sourced*, survey). Its packages are signed with one build key
  (section 3.2).
- **Most of the work rests on one person.** About 73% of recent PKGBUILD commits are
  by a single maintainer (*sourced*, survey).
- **Omamobile, the closest working G4 project, runs on ALARM** (*sourced*, survey
  §1.4). It builds its own packages under qemu-user into a signed repository.

### 1.2 Costs

| | Cost | State |
|---|---|---|
| a | **Our own pinned, signed repository.** Never pull a live mirror into an image. Storage: about 0.8 GiB per snapshot of today's set. A refresh job, weekly by proposal (section 6). | Done: `snapshot.sh`. Hosting and the real key are open (section 8). |
| b | **Scripts:** an initramfs source and a rootfs builder. | Done: `initramfs-packages.sh`, `make-rootfs.sh`. |
| c | **Documentation:** this page, plus the design-doc edits. | This page is done. The design-doc edits are proposed in section 9. |
| d | **A rolling base.** Regular rebuilds, and a small upstream team. | Mitigated by staged snapshots and rollback (section 7). Keep the Debian scripts until Boot 2 passes on ALARM. |
| e | **No package scriptlets without qemu-user on the build host.** Not in the survey. | The build skips them and covers each one, either on the host or at first boot (section 4). The owner can install qemu-user binfmt to close the gap. |
| f | **Packages missing from ALARM:** lisgd, ofono (section 2.2). The pinned zig only mattered for river, which is frozen. | lisgd and ofono are open. |

## 2. Package set

`scripts/alarm/packages.tsv` holds the package set. Each row gives the set, the ALARM
name, the Debian package it replaces, and why it is there. There are four sets:

| Set | Rows | Use |
|---|---|---|
| `image` | 85 | installed in the phone root |
| `later` | 3 | locked now, installed once the hardware is up (modem) |
| `build` | 26 | to build our Hyprland rebuild, `hypr-ipc`, xxwm and xx-keyboard; not in the image |
| `initramfs` | 4 | unpacked into the busybox initramfs |

The snapshot locks every set together with its full aarch64 dependency closure.
For the set of snapshot 2026-12-05 (86 image and 23 build rows, with river):

- 591 packages and 792 MiB;
- the image alone installs 531 of them.

The set changed on 2026-12-09 (sections 2.1.1 and 2.1.2) is not locked yet.

### 2.1 Versions in snapshot 2026-12-05

Generated from `packages.tsv` as it was at that snapshot, and
`scripts/alarm/locks/2026-12-05.lock`. Every row resolves in the lock. This table
is the record of that snapshot; the rows changed since are in section 2.1.1.

| Set | ALARM | Locked version | Debian (trixie) | Why |
|---|---|---|---|---|
| image | base | 3-3 | (debootstrap minbase) systemd-sysv | filesystem, glibc, bash, coreutils, systemd, pacman |
| image | archlinuxarm-keyring | 20240419-2 | debian-archive-keyring | ALARM package signing keys for pacman on the phone |
| image | sudo | 1.9.17.p2-7 | sudo | admin access for the user |
| image | openssh | 10.6p2-1 | openssh-server | ssh over USB NCM during bring-up (not enabled by default) |
| image | ca-certificates | 20240618-1 | ca-certificates | TLS trust store |
| image | linux-firmware-other | 20261124-1 | firmware-misc-nonfree | carries arm/mali/arch11.8/mali_csffw.bin (Panthor) |
| image | wireless-regdb | 2026.09.03-1 | wireless-regdb | cfg80211 regulatory database |
| image | mesa | 1:26.3.1-3 | libgl1-mesa-dri libegl-mesa0 libgbm1 | panfrost gallium driver (Panthor kernel driver), Mesa 26.3 |
| image | vulkan-panfrost | 1:26.3.1-3 | mesa-vulkan-drivers | PanVK |
| image | vulkan-icd-loader | 1.4.363.0-1 | libvulkan1 | Vulkan loader |
| image | mesa-utils | 9.0.0-7 | mesa-utils | eglinfo/glxinfo for bring-up |
| image | vulkan-tools | 1.4.363.0-1 | vulkan-tools | vulkaninfo for bring-up |
| image | libdrm | 2.4.134-1 | libdrm2 libdrm-tests | modetest |
| image | river | 0.5.0-1 | (not in Debian) | river 0.5 runtime closure; replaced by our patched build (xx-wm/wm/river) |
| image | wlroots0.20 | 0.20.2-1 | (not in trixie) | river's wlroots |
| image | greetd | 0.10.3-2 | greetd | login manager; [initial_session] starts XX-WM |
| image | wlr-randr | 0.5.0-1 | wlr-randr | output scale in the river session |
| image | wl-clipboard | 1:2.3.0-1 | wl-clipboard | clipboard tools used by XX-WM |
| image | grim | 1.5.0-2 | grim | screenshots |
| image | wtype | 0.4-2 | wtype | text injection used by XX-WM |
| image | wlsunset | 0.4.0-1 | wlsunset | night light |
| image | brightnessctl | 0.5.1-3 | brightnessctl | backlight |
| image | xdg-desktop-portal | 1.22.1-2 | xdg-desktop-portal | portals |
| image | xdg-desktop-portal-gtk | 1.15.3-2 | xdg-desktop-portal-gtk | portals |
| image | xdg-desktop-portal-wlr | 0.8.4-1 | xdg-desktop-portal-wlr | screen sharing portal |
| image | foot | 1.28.0-2 | foot | terminal for bring-up |
| image | gtk4 | 1:4.24.2-1 | libgtk-4-1 gir1.2-gtk-4.0 | toolkit |
| image | libadwaita | 1:1.10.0-1 | libadwaita-1-0 gir1.2-adw-1 | toolkit |
| image | gtk4-layer-shell | 1.3.0-1 | libgtk4-layer-shell0 gir1.2-gtk4layershell-1.0 gir1.2-gtk4sessionlock-1.0 | layer shell and session lock |
| image | python | 3.14.10-1 | python3 | shell runtime |
| image | python-gobject | 3.58.1-1 | python3-gi | GI bindings |
| image | python-cairo | 1.29.2-1 | python3-gi-cairo python3-cairo | cairo bindings |
| image | python-pywayland | 0.4.19-1 | python3-pywayland | Wayland protocol client |
| image | python-phonenumbers | 9.0.43-1 | python3-phonenumbers | dialer, contacts |
| image | python-cryptography | 51.0.1-1 | python3-cryptography | auth, email |
| image | python-zeroconf | 0.149.16-1 | python3-zeroconf | share |
| image | python-ytmusicapi | 1.12.4-1 | python3-ytmusicapi | music |
| image | python-pillow | 13.0.0-1 | python3-pil | images |
| image | python-dateutil | 4.0.0-1 | python3-dateutil | calendar |
| image | python-libevdev | 0.13.1-1 | python3-libevdev | input |
| image | python-pynacl | 1.6.2-1 | python3-nacl | share |
| image | python-requests | 2.34.2-1 | python3-requests | network |
| image | python-secretstorage | 3.5.0-1 | python3-secretstorage | secrets |
| image | python-pyopenssl | 26.5.1-1 | python3-openssl | email |
| image | python-numpy | 2.5.5-1 | python3-numpy | captions, vitals |
| image | python-fonttools | 4.69.1-1 | python3-fonttools | fonts |
| image | gst-python | 1.28.9-3 | python3-gst-1.0 | media from Python |
| image | libsecret | 0.21.8.2-1 | gir1.2-secret-1 | secrets |
| image | libnotify | 0.8.9-1 | gir1.2-notify-0.7 | notifications |
| image | gsettings-desktop-schemas | 51.0-1 | gsettings-desktop-schemas | gsettings |
| image | adwaita-icon-theme | 51.0-1 | adwaita-icon-theme | icons |
| image | noto-fonts | 1:2026.12.01-1 | fonts-noto-core | fonts |
| image | ttf-jetbrains-mono | 2.304-2 | fonts-jetbrains-mono | fonts |
| image | ttf-jetbrains-mono-nerd | 3.5.1-2 | (not in Debian) | fonts |
| image | ttf-space-mono-nerd | 3.5.1-2 | (not in Debian) | fonts |
| image | gstreamer | 1.28.9-3 | gstreamer1.0-tools gir1.2-gstreamer-1.0 | media |
| image | gst-plugins-base | 1.28.9-3 | gstreamer1.0-plugins-base gir1.2-gst-plugins-base-1.0 | media |
| image | gst-plugins-good | 1.28.9-3 | gstreamer1.0-plugins-good | media |
| image | gst-plugins-bad | 1.28.9-3 | gstreamer1.0-plugins-bad | media |
| image | gst-libav | 1.28.9-3 | gstreamer1.0-libav | media |
| image | yt-dlp | 2025.12.08-2 | yt-dlp | media |
| image | nodejs | 26.14.0-1 | nodejs | yt-dlp JavaScript challenges |
| image | zbar | 0.23.95-3 | zbar-tools | QR codes (auth) |
| image | sqlite | 3.54.1-1 | sqlite3 | sqlite3 CLI used by apps |
| image | networkmanager | 1.58.1-3 | network-manager | Wi-Fi and mobile data (nmcli) |
| image | wpa_supplicant | 2:2.12-2 | wpasupplicant | Wi-Fi backend |
| image | nftables | 1:1.1.7-3 | nftables | firewall (XX-WM settings) |
| image | iptables | 1:1.8.13-1 | iptables | nftables backend (Arch's iptables replaces iptables-nft) |
| image | avahi | 1:0.9rc5-2 | avahi-daemon | discovery (share) |
| image | bluez | 5.88-1 | bluez | Bluetooth |
| image | bluez-utils | 5.88-1 | bluez | bluetoothctl |
| image | openssl | 4.1.1-1 | openssl | certificates (auth, share) |
| image | pipewire | 1:1.6.12-1 | pipewire | audio server |
| image | pipewire-pulse | 1:1.6.12-1 | pipewire-pulse | PulseAudio protocol |
| image | pipewire-alsa | 1:1.6.12-1 | pipewire-alsa | ALSA clients |
| image | wireplumber | 0.5.19-1 | wireplumber | session manager |
| image | alsa-ucm-conf | 1.2.16.1-1 | alsa-ucm-conf | use-case maps |
| image | alsa-utils | 1.2.16-1 | alsa-utils | amixer, aplay |
| image | libpulse | 17.0+r134+g77d25a1e6-2 | pulseaudio-utils | pactl (used by XX-WM) |
| image | pipewire-jack | 1:1.6.12-1 | pipewire-jack | pins the JACK provider to PipeWire (else jack2) |
| image | polkit | 128-1 | polkitd gir1.2-polkit-1.0 | privileged settings |
| image | upower | 1.91.5-1 | upower | battery |
| image | iio-sensor-proxy | 3.9-1 | iio-sensor-proxy | rotation, light |
| image | geoclue | 2.8.2-2 | geoclue-2.0 | location |
| image | feedbackd | 0.8.9-2 | feedbackd | haptics, LEDs, sounds |
| image | evtest | 1.36-1 | evtest | input debugging |
| later | modemmanager | 1.24.2-2 | modemmanager | modem (once the modem is up) |
| later | libqmi | 1.38.0-2 | libqmi-utils | modem |
| later | libmbim | 1.34.0-2 | libmbim-utils | modem |
| build | base-devel | 1-2 | build-essential | makepkg for our own packages |
| build | zig | 0.16.0-1 | (not in Debian) | river 0.5 needs Zig 0.16 |
| build | rust | 1:1.100.1-1.1 | rustc cargo | xxwm |
| build | wayland | 1.26.0-1 | libwayland-dev | river, xxwm |
| build | wayland-protocols | 1.50-1 | wayland-protocols | river, xx-keyboard |
| build | libxkbcommon | 1.13.2-1 | libxkbcommon-dev | river |
| build | libinput | 1.32.0-2 | libinput-dev | river |
| build | libevdev | 1.14.0-1 | libevdev-dev | river |
| build | pixman | 0.46.4-1.1 | libpixman-1-dev | river |
| build | pkgconf | 3.0.11-1 | pkg-config | builds |
| build | git | 2.56.1-1 | git | builds |
| build | meson | 1.12.1-2 | meson | xx-wm, xx-keyboard |
| build | ninja | 1.13.2-3 | ninja-build | xx-wm, xx-keyboard |
| build | gettext | 1.0-2 | gettext | xx-keyboard |
| build | libgmobile | 0.7.5-1 | libgmobile-dev | xx-keyboard (Arch name of gmobile) |
| build | gtk3 | 1:3.24.52-2 | libgtk-3-dev | xx-keyboard |
| build | libhandy | 1.8.3-3 | libhandy-1-dev | xx-keyboard |
| build | gnome-desktop | 1:51.0-1 | libgnome-desktop-3-dev | xx-keyboard |
| build | json-glib | 1.10.8-1 | libjson-glib-dev | xx-keyboard |
| build | dconf | 51.0-1 | dconf-cli | xx-keyboard |
| build | hunspell | 1.7.6-1 | libhunspell-dev | xx-keyboard |
| build | hunspell-en_us | 2026.02.25-1 | hunspell-en-us | xx-keyboard |
| build | npm | 12.2.3-1 | npm | media tooling |
| initramfs | busybox | 1.36.1-4 | busybox-static | PID 1 and the shell |
| initramfs | glibc | 2.43+r22+g8362e8ce10b2-2 | libc6 | modetest and evtest |
| initramfs | libdrm | 2.4.134-1 | libdrm2 libdrm-common libdrm-tests | modetest |
| initramfs | evtest | 1.36-1 | evtest | input probe |

### 2.1.1 River to Hyprland (2026-12-09, not locked yet)

The owner moved the compositor from river to Hyprland on 2026-12-08 (design doc
§0, §4.1). Names and versions below are from ALARM's aarch64 `core`, `extra` and
`alarm` databases, downloaded on 2026-12-09 07:09Z from the snapshot's mirror
(*verified*; nothing installed). They are in no lock yet.

| Change | Set | ALARM | Version 2026-12-09 | Debian | Why |
|---|---|---|---|---|---|
| added | image | hyprland | 0.57.2-3 (built 2026-12-06) | 0.55.2 in trixie-backports | the compositor. **Stands in for our rebuild** of Omamobile's patched build (below) |
| added | image | xdg-desktop-portal-hyprland | 1.5.0-3 | 1.4.1 in trixie-backports | screenshot and screencast portal on Hyprland. **Kept (owner, 2026-12-09)** for its window picker: it adds 12 packages and about 94 MiB installed (`qt6-base` 73 MiB, `qt6-translations` 16 MiB; ALARM aarch64 databases, 2026-12-09). The wlr portal is 0.4 MiB but shares only whole outputs, with no window picker. `xx-wm-portals.conf` keeps `wlr` second for phoc |
| added | build | cmake | 4.5.1-1 | cmake | builds Hyprland |
| added | build | glaze | 9.1.0-1 | source in trixie-backports | builds Hyprland |
| added | build | hyprland-protocols | 0.8.0-1 | trixie-backports | builds Hyprland |
| added | build | hyprwayland-scanner | 0.4.6-1 | trixie-backports | builds Hyprland |
| added | build | xorgproto | 2026.1-1 | x11proto-dev | builds Hyprland |
| removed | image | river | 0.5.0-1 | — | frozen until M1 (section 2.2) |
| removed | image | wlroots0.20 | 0.20.2-1 | — | river's wlroots |
| removed | image | wlr-randr | 0.5.0-1 | — | river session only; Hyprland sets scale through its monitor rules |
| removed | image | xdg-desktop-portal-wlr | 0.8.4-1 | — | replaced by the Hyprland portal |
| removed | build | zig | 0.16.0-1 | — | river only |
| removed | build | libevdev | 1.14.0-1 | — | was listed for river; still in the image closure through libinput and python-libevdev |

Not added, on purpose: `hyprlock` 0.9.7-5 (the XX-WM lock stays, C2), `swaync`
0.12.7-1 (the shell keeps notifications, C3), `hyprpm` (no plugins). `hypridle`,
`hyprpaper`, `hyprsunset`, `waybar` and `fuzzel` are the desk profile's to add (its
lane); the handset profile needs none of them.

Hyprland's libraries in that database, with the sonames `hyprland` 0.57.2-3 links:
aquamarine 0.16.0-1 (`libaquamarine.so=15`), hyprutils 0.14.4-1 (`=13`),
hyprgraphics 0.8.0-1 (`=7`), hyprlang 0.6.8-5 (`=2`), hyprcursor 0.1.14-1 (`=0`),
hyprwire 0.3.1-3 (`=3`), hyprtoolkit 0.8.0-1 (`=8`, through hyprland-guiutils
0.2.2-8), and lua 5.5.1-1, already in the 2026-12-05 lock.

**Our rebuild.** Omamobile's build is 0.57.0-3.5 and needs `libhyprgraphics.so=6`;
ALARM now ships `=7`, so that binary no longer resolves against ALARM. Our package
rebuilds its three phone patches (DPMS retry, rotation hold, lock surface follows
a turn) on the version we pin, against the same snapshot's libraries, and is
published in our repository with a release that sorts above ALARM's. Until it
exists, the snapshot locks ALARM's `hyprland`: `snapshot.sh` resolves from ALARM's
repositories only, so the lock can only hold ALARM's build.

**Closure** (computed from the databases with a small resolver, not pacman, so
*approximate*; the next snapshot gives the exact numbers): against the 2026-12-05
lock, 37 packages are added (about 92 MiB; `hyprland` itself is 48 MiB and `qt6-base`
15 MiB) and 11 dropped (113 MiB, mostly zig's LLVM 21). The image grows by about
24 packages and 67 MiB.

**The lock is not regenerated in this change.** A new lock comes only from
`snapshot.sh` on valkyrie (the repository's DEV key is there), and is promoted only
under the section 6 policy. Hyprland is on the high-risk list (section 6, item 2).
`hyprland` 0.57.2-3 was built on 2026-12-06, and 0.57.2 is already past 0.57's first
point release. This lane counts its arrival in the image as a major change (there is
no previous version to hold back to), so the wait is 14 days: 2026-12-20 at the
earliest, even counted from the build date. The test-pixel gate also needs a phone.
**The owner confirmed this hold as it stands on 2026-12-09:** earliest promotion
2026-12-20, and only after the test-pixel gate. If
the gate fails, the snapshot is not promoted, and phones stay on snapshot 2026-12-05
(river).

`make-rootfs.sh` reads the snapshot's own copy of `packages.tsv`, so images built
from snapshot 2026-12-05 are unchanged (river) until a new snapshot is taken.

**`make-rootfs.sh` stays on the river session for now.** It is switched to the
Hyprland session only after the first boot on the device (section 4, "Session").
Until then, an image built from a snapshot without river would have greetd start a
session it cannot run, so for that first boot the Hyprland session and its greetd
command are installed by hand.

### 2.1.2 Login keyring (2026-12-09, not locked yet)

The owner asked on 2026-12-09 for a keyring that the phone unlocks at login
(`xx-wm/keyring/README.md`). The Secret Service is oo7's daemon:

| Change | Set | ALARM | Version | Debian | Why |
|---|---|---|---|---|---|
| added | image | oo7 | 0.7.1-1 (built 2026-11-11) | gnome-keyring | the Secret Service and login keyring, opened at the first PIN unlock by `xx-keyring` |

The name, version, architecture (aarch64) and dependencies (`glibc`, `libgcc`,
`pam`; it provides `org.freedesktop.secrets`) are from ALARM's `extra` database
of snapshot 2026-12-05 (*verified*). It is about 6.5 MiB to download and 34 MiB
installed. Its dependencies are already in the image, so the closure should add
only `oo7` itself (*not checked with pacman*).

The package itself was fetched from the ALARM mirror on 2026-12-09 and its
SHA-256 matches the database (*verified*). It ships:

- `/usr/lib/oo7-daemon`, with the user unit `oo7-daemon.service` (`Type=dbus`,
  `BusName=org.freedesktop.secrets`, `Restart=on-failure`, `PrivateUsers=yes`
  and more sandboxing, `WantedBy=default.target`) and its alias
  `dbus-org.freedesktop.secrets.service`;
- `pam_oo7.so` and `/usr/lib/oo7-daemon-login`;
- `oo7-portal` and its unit, `oo7-cli`, and Python bindings;
- no D-Bus activation file for `org.freedesktop.secrets` (only one for the
  portal), so ours (`xx-wm/keyring/data/`) does not collide with it.

gnome-keyring 1:51.1-1 is in the same database and was not chosen:

- oo7 is Rust, which is our rule when there is a choice.
- oo7's `Type=dbus` user unit and its PAM socket, which takes the keyring's
  secret directly, are all `xx-keyring` needs.
- gnome-keyring's package (fetched and checked the same way) has
  `org.freedesktop.secrets.service` run `gnome-keyring-daemon --start` itself,
  not through systemd, beside its own `gnome-keyring-daemon.service`. An
  on-demand start could then race the session's and run a second daemon.

The cost is maturity: oo7's daemon is younger than gnome-keyring, so it is
tried on the phone before the package is locked.

### 2.2 Name differences and gaps

- **Different names:**
  - Debian `gmobile` is `libgmobile` (0.7.5-1).
  - Debian `iptables-nft` is Arch's `iptables` (1:1.8.13-1), whose nft backend
    replaces it.
  - Debian splits `libdrm2`, `libdrm-common` and `libdrm-tests`; Arch ships them as
    one `libdrm`.
  - The GObject introspection data (`gir1.2-*`) ships inside the library packages.
- **Not in ALARM** (core, extra and alarm checked 2026-12-05, *verified*):
  - `lisgd`, the touch gestures for XX-WM. Not in Arch either. To do: build it from
    `git.sr.ht/~mil/lisgd` as one of our own packages. Until then the gestures are
    missing, and the session runs without them.
  - `ofono`. The design's modem row (`pixel-9-pro-design.md:220`) uses oFono's binder
    plugin, presented as ModemManager. ALARM has `modemmanager`, `libqmi` and `libmbim`;
    these are locked in `later`. Either we package oFono plus its binder plugin, or the
    design changes to use ModemManager directly. That is an owner question.
- **Frozen until M1** (2026-12-09): river 0.5.0-1, wlroots0.20 0.20.2-1, zig
  0.16.0-1, wlr-randr 0.5.0-1 and xdg-desktop-portal-wlr 0.8.4-1. They are out of
  `packages.tsv`, so the next snapshot no longer locks them; snapshot 2026-12-05 keeps
  them, and `xx-wm/wm/river` keeps building against that snapshot's zig if Hyprland
  fails M1 and river comes back. River is removed for good once M1 passes on
  Hyprland. (The note on zig: River 0.5.2 needs zig 0.17; ALARM's `zig0.16` is AUR
  only.)
- **In ALARM, but deliberately not in the image:**
  - `phoc` 0.59.0-1 and `squeekboard` 1.43.1-6. XX-WM uses Hyprland and our xx-keyboard.
  - `hyprlock` 0.9.7-5 and `swaync` 0.12.7-1 (C2, C3).
- **Ours, not packaged yet:**
  - our Hyprland rebuild, `hypr-ipc`, XX-WM, `xx-keyboard` (and, frozen, our patched
    river and `xxwm`). The image carries ALARM's `hyprland` and the session files.
    Until our packages exist in the repository, the session needs them installed on
    the phone.

## 3. Snapshot, lock and signing (`scripts/alarm/snapshot.sh`)

Everything runs as an ordinary user, and nothing is installed on the host.

The pacman tools come from a **tool root**:

- It is the Arch Linux x86_64 bootstrap of 2026-12-01 from the Arch Linux Archive.
- Its signature was checked against `archlinux-keyring` on 2026-12-05.
- Its SHA-256 is pinned in `lib.sh`.

It is entered with an unprivileged user namespace and `chroot`, through `unshare
--map-auto --map-root-user`, which needs subordinate ids for the user. The work
area is `$ALARM_WORK`:

- by default `$XXOS_PIXEL_WORK/alarm`;
- on valkyrie, `/srv/valkyrie-data/sphenisca/alarm`.

### 3.1 Steps

1. **Fetch the databases.**
   - It fetches the `core`, `extra` and `alarm` databases from the one named mirror,
     and records their SHA-256 in the lock header.
   - ALARM does not sign these databases. The packages carry the trust (step 4).
2. **Take the keyring and check it.**
   - It takes `archlinuxarm-keyring` and checks that every key in it is one of the
     pinned fingerprints.
   - It checks that the build key is present and not revoked.
   - It checks the keyring package's own signature by the build key.
3. **Resolve and download.** pacman, running in the tool root against a throwaway
   aarch64 database, resolves the closure of every set. Each package and its `.sig`
   are downloaded.
4. **Verify every package.** Two checks:
   - its SHA-256 must equal the upstream database entry;
   - `gpgv` must report a good signature whose primary fingerprint is the pinned build
     key (`verify_pkg_sig` in `lib.sh`). Any key in the keyring is not enough. Expired,
     revoked or bad signatures fail.

   Any failure stops the snapshot.
5. **Write the lock** (`sphenisca-alarm.lock`). Its header gives:
   - the mirror and the database hashes;
   - the keyring version and hash;
   - the signer fingerprints.

   Then one line per package: name, version, repository, file, SHA-256, size and
   signer fingerprint.
6. **Build our repository.**
   - `repo-add` builds `sphenisca-alarm.db` and `.files` over the downloaded packages.
   - The databases and the lock are signed with the **SpheniscaOS repository key**.
   - It writes `SHA256SUMS`, then `DONE`, which holds the completion time.

   A snapshot with `DONE` is never overwritten. Tools pick the newest by that time
   (`latest_snapshot`).

A copy of each published lock is committed under `scripts/alarm/locks/`. A refresh
then shows up as a reviewable diff of package versions.

### 3.2 Keys

- **ALARM.**
  - `archlinuxarm-keyring` 20240419-2 holds only the build key, 68B3 537F 39A3 13B3
    E574 D067 7719 3F15 2BDB E6A6.
  - The key is self-signed, directly trusted, and its revocation list is empty.
  - The three master keys are published on archlinuxarm.org and in the keyring's
    GitHub repository (they agree, *verified* 2026-12-05), but they are **not
    shipped**.
  - So the trust anchor is the pinned build-key fingerprint, not a chain of master
    signatures. If ALARM rotates the build key, the snapshot fails until a person
    checks the new key and updates the pin in `lib.sh`. That is intended.
- **SpheniscaOS repository key.** For now this is a **development key**:
  - fingerprint 84B8 FE9A 8625 5336 77A2 AC1A FFD6 904A 35CB 00C6;
  - user ID "SpheniscaOS repo DEV KEY (development only, never for release)";
  - generated by `snapshot.sh` on first use, under `$ALARM_WORK/keys/`, outside git.

  Its secret half exists only on valkyrie (`/srv/valkyrie-data/sphenisca/alarm/keys/`).
  The release key, where it lives and who holds it, is the owner's decision (section 8).

### 3.3 The first snapshot

`2026-12-05` on valkyrie, at `/srv/valkyrie-data/sphenisca/alarm/2026-12-05/`, run
through `farm`.

- **Size:** 591 packages, 792 MiB of packages, 809 MiB in all.
- **Checks:** every package passed SHA-256 and the build-key signature, and the result
  was re-checked afterwards with Debian's `gpgv`.
- **Hashes:**
  - lock sha256 `f2040337786fa1c4f8f07c38a72a618d6551d76e16a85f045416ac2afe6cf8cc`;
  - completed 2026-12-05T21:19:42Z.

## 4. Root filesystem (`scripts/alarm/make-rootfs.sh`)

`make-rootfs.sh [ID]` builds from a complete snapshot only. Before pacman runs, it
checks that:

- the lock's signature and both database signatures are valid under the repository
  key;
- every package file matches the lock.

pacman then installs from `file://` our repository only:

- with `SigLevel = Required DatabaseRequired`;
- inside `unshare --net`, so no live mirror can be reached.

Afterwards every installed package must be its locked version.

Output goes to `$ALARM_WORK/rootfs/ID/`:

- `root/`;
- `sphenisca-rootfs-ID.tar.zst` (numeric owners, xattrs);
- `manifest.tsv`;
- `build-report.md`.

`--clean ID` removes the unpacked tree, which belongs to the subordinate ids.

### 4.1 Without qemu: what is done, and where

An x86 host cannot run the aarch64 install scriptlets and hooks without qemu-user
binfmt. main-rig and valkyrie have neither (checked 2026-12-05). So the build:

- **installs with `--noscriptlet`;**
- **masks every hook** in the tool root and in the image by name, with a `/dev/null`
  link in a private `HookDir`. The build fails if pacman's log shows a hook ran.
- **redoes on the host, with the tool root's x86 tools, what does not depend on the
  CPU:**
  - `systemd-sysusers --root`, and the `/etc/shells` entry from systemd's scriptlet;
  - `glib-compile-schemas`;
  - `systemd-hwdb --root --usr update`;
  - `journalctl --root --update-catalog`;
  - `update-ca-trust`, run against the image's trust store through bind mounts;
  - fontconfig's `conf.d` links;
  - the units that the systemd, pipewire, pipewire-pulse, wireplumber and p11-kit
    scriptlets enable. These are written as system and user presets that end in
    `disable *`.
- **leaves the CPU-bound rest to the first boot:**
  - systemd's own first boot handles the machine id, `ldconfig.service`, tmpfiles,
    and the `ConditionNeedsUpdate` units. `/etc/.updated` is removed so they run.
  - `sphenisca-firstboot.service` (before greetd) runs `ldconfig`, the gdk-pixbuf,
    gio, GTK 3 and GTK 4 module caches, `fc-cache -rs`, `update-mime-database`, icon
    caches, `update-desktop-database`, `dconf update`, `setcap` on `gst-ptp-helper`,
    and `pacman-key --init` and `--populate`.
- **writes `build-report.md`.** It lists every skipped scriptlet and hook, and how
  each is covered. Anything unmapped is reported as "NOT COVERED". The 2026-12-05
  build has none.

pacman also tries the image's `ldconfig` once, which prints "Exec format error". This
is harmless; it runs again at first boot.

The configuration follows the Debian plan in `pixel-9-bringup.md`:

- **Host and user.** Hostname `sphenisca`; user `user` (uid 1000) in wheel, video,
  input and audio, with sudo for wheel. The password is locked unless
  `ROOTFS_PASSWORD_HASH` is given.
- **Session.** The XX-WM river session files are installed. greetd's
  `initial_session` starts XX-WM, and `agreety` takes over after logout. (To do with
  the first Hyprland snapshot: install the Hyprland session and
  `/usr/share/xx-os/hypr/` instead; `make-rootfs.sh` still installs the river
  session, which only snapshot 2026-12-05 can run.) **Not switched yet, on purpose
  (2026-12-09):** the switch waits for the first boot of the Hyprland session on the
  device. For that first boot, an image from a newer snapshot gets the Hyprland
  session (`xx-wm/hypr/install.sh`) and its greetd command by hand.
- **Services.** Enabled: NetworkManager, bluetooth and timesyncd. sshd is installed,
  not enabled.
- **Sleep** (2026-12-26). s2idle only, two sleep hooks (CPU idle states, Wi-Fi), and a
  one-minute watchdog on a hung reboot, from `scripts/alarm/sleep/`. What each is for:
  `pixel-9-bringup.md` 3.9.
- **pacman on the phone.** It points at our signed repository only, through a
  placeholder URL; ALARM's mirrors are not configured.
- **os-release and the logo** (2026-12-09). See 4.1.1.

#### 4.1.1 os-release: SpheniscaOS, kept across upgrades

The image's `/usr/lib/os-release` is `scripts/alarm/os-release` (`ID=sphenisca`,
`ID_LIKE="archarm arch"`, `BUILD_ID=rolling`, `LOGO=sphenisca-logo`; no
`VERSION_ID`). `/etc/os-release` is a relative link to it, as os-release(5) asks. The
shell's `settings_device.is_sphenisca()` reads it.

`ANSI_COLOR="38;2;180;146;86"` is the Sphenisca gold `#B49256`, sampled from the crown
of the logo and used on spheniscaregia.com (owner, 2026-12-09). It is not the theme
accent.

**Who owns what** (*verified* 2026-12-09 against the ALARM `.files` databases of
2026-12-09 and the locked packages):

- `filesystem` 2025.10.12-1 (any) owns `usr/lib/os-release` ("Arch Linux ARM",
  `ID=archarm`). Not in its `backup` list; no install scriptlet.
- No package owns `etc/os-release`. systemd 262.2-1's `tmpfiles.d/etc.conf` makes
  the link at boot if it is missing.
- pacman 7.1.0.r9.g54d9411-4 lists `etc/pacman.conf` in `backup`, so a changed
  `pacman.conf` is kept on upgrade (pacman's own goes to `.pacnew`).

**How it is kept:**

1. The phone's `pacman.conf` has `NoUpgrade` and `NoExtract` for
   `usr/lib/os-release etc/os-release`. Both are needed (pacman source at 54d9411).
   - An upgrade first removes the old package's files, skipping only `NoUpgrade`
     ones and backup files (`remove.c`, `should_skip_file`). It never checks
     `NoExtract`.
   - It then extracts the new package, skipping `NoExtract` files (`add.c`) before
     the `NoUpgrade` check that would write a `.pacnew`.
   - So `NoExtract` alone deletes the file on the next `filesystem` upgrade.
     `NoUpgrade` alone keeps ours but leaves an `os-release.pacnew` every time.
2. `/etc/pacman.d/hooks/90-sphenisca-os-release.hook` is a fallback. It is a
   PostTransaction `Path` hook on `usr/lib/os-release` that copies back
   `/usr/share/sphenisca/os-release`, a file no package owns. This covers a
   `pacman.conf` that lost the two lines (for example after a `.pacnew` merge).
   pacman ignores the exit status of PostTransaction hooks (`trans.c`), so the hook
   cannot fail an upgrade.
3. `/etc/pacman.d/hooks/10-sphenisca-pacman-conf.hook` warns. It is a
   PreTransaction `Path` hook on the same path and operations. When `/etc/pacman.conf`
   lacks either line, pacman's output says which one is missing, that the hook above
   puts `os-release` back anyway, and the two exact lines to add back. It never
   aborts (no `AbortOnFail`, and the command always exits 0): holding back upgrades
   would be worse than the drift. It reads `/etc/pacman.conf` even when pacman runs
   with `--config`.
   - `Exec` runs without a shell, split on whitespace with quoted values kept whole
     (alpm-hooks(5)). So the check is one single-quoted `/usr/bin/sh -c` argument with
     no single quotes or backslashes inside.
   - Which operation fires (real pacman 7.1.0 in a temporary root, the tests below):
     with the lines, a `filesystem` upgrade counts as a Remove of the path; without
     them, as an Upgrade. Both are listed, so the warning shows whenever the owner of
     `usr/lib/os-release` is upgraded or reinstalled.
4. `make-rootfs.sh` stops if the image's `os-release` is not `ID=sphenisca` or its
   `pacman.conf` lacks the `NoExtract` line.

**Merging a `pacman.conf.pacnew`.** pacman keeps our `pacman.conf` and writes its own
as `pacman.conf.pacnew`. Whoever merges the two must keep these lines under
`[options]`:

```
NoUpgrade = usr/lib/os-release etc/os-release
NoExtract = usr/lib/os-release etc/os-release
```

Without them the next `filesystem` upgrade writes Arch Linux ARM's `os-release`, and
only the restore hook puts ours back (see "How it is kept" for why both are needed).
The warning hook prints the same two lines in pacman's output when they are missing.

**The logo.** `LOGO=sphenisca-logo` is an icon name (os-release(5), freedesktop icon
theme spec). The icons are the owner's crowned penguin, in
`branding/sphenisca-logo/` (source `mark.png` and the commands that made the icons in
its README: padded to a square on black, scaled with Lanczos; nothing drawn or added).
`make-rootfs.sh` installs `hicolor/<N>x<N>/apps/sphenisca-logo.png` for N = 16, 24,
32, 48, 64, 128, 256 and 512 into `/usr/share/icons/hicolor/`, unowned like
`os-release`, and stops if any is missing. Settings › About phone shows it at the top
of its group, 64 px, with "SpheniscaOS" under it (`settings_device.os_logo()` reads
`LOGO`; on any OS, nothing shows when the icon theme lacks the icon).

- **No package owns those paths** (*verified* 2026-12-09): none of the 591 packages in
  snapshot 2026-12-05's signed `sphenisca-alarm.files` database lists a
  `sphenisca-logo` path. hicolor's `apps` directories are owned by
  `hicolor-icon-theme` 0.18-1 (whose `index.theme` has all eight sizes), and also by
  `foot`, `modemmanager` and `v4l-utils` for their own icons.
- **The icon cache.** The image's `gtk-update-icon-cache` 1:4.24.2-1 is aarch64 and
  the tool root has none, so the build writes no cache (the image has no
  `icon-theme.cache` at all). `sphenisca-firstboot` runs `gtk-update-icon-cache -q -t
  -f` over every theme with an `index.theme`, which builds hicolor's cache with our
  icons in it. Later, gtk's own `gtk-update-icon-cache.hook` (PostTransaction,
  `Target = usr/share/icons/*/`) rebuilds a theme's cache whenever a package that owns
  the theme directory is installed, upgraded or removed. It scans the directory, so
  our unowned icons stay in the cache.

**Not chosen:**

- **A `sphenisca-release` package owning `usr/lib/os-release`.** It conflicts with
  `filesystem` on every install (`NoExtract` does not exempt conflict checks), and
  `--overwrite` is ruled out.
  - A package owning only `etc/os-release` as a file would leave `/usr/lib` saying
    Arch Linux ARM, against os-release(5).
  - Any future upstream owner of `etc/os-release` would then make upgrades fail on
    a conflict.
- **Our own `filesystem` build** (ALARM does this: its `filesystem` differs from
  Arch's only in `os-release` and the x86 `lib64` links). It is sound once we have a
  package pipeline, but today:
  - It must be rebuilt for every ALARM `filesystem` bump, or the next snapshot
    silently reverts `os-release` or holds back ALARM's change.
  - It owns `/etc/passwd`, `shadow` and `group`, so a mistake in its `backup` list
    loses the user's accounts.
  - Nothing gets our own packages into the snapshot yet (`snapshot.sh` locks ALARM
    packages only).
- **A hook alone**, rewriting the file after each `filesystem` transaction (what
  EndeavourOS does on Arch, `eos-hooks`). Between the extraction and the hook, the
  file says Arch Linux ARM, and a missed or failed hook leaves it so. Here it is only
  the fallback.

**Known costs:**

- `pacman -Qo /usr/lib/os-release` still names `filesystem`, and `pacman -Qkk
  filesystem` reports the file as modified.
- A new `os-release` or logo reaches phones only with a new image, or when we move
  to our own package.
- The warning hook matches the two lines exactly (`grep -x`). The same paths written
  another way (other spacing, or one path per line) still work for pacman but get
  the warning.

**Own packages later** (owner, 2026-12-09: yes, later). `os-release` moves into our
own `filesystem` build when our own packages can go into the held repository: then
`snapshot.sh` adds them to the repository and locks them alongside ALARM's. That build
`provides`/`conflicts` `filesystem` (`replaces` only if it is renamed). In the same
image:

- the two `pacman.conf` lines and both hooks are dropped;
- the logo icons move into a package of ours (the `filesystem` build or a separate
  branding package), so pacman owns them and a new logo reaches phones as an update.

No work on it until then.

**How far it ran** (*verified*, 2026-12-05):

- Snapshot 2026-12-05 built end to end, both on valkyrie and on main-rig: 531
  packages, each at its locked version.
- Tree 2805 MiB; tarball 675 MiB (sha256 `a08fda67…`).
- On valkyrie: `/srv/valkyrie-data/sphenisca/alarm/rootfs/2026-12-05/`.

Not done:

- The tarball has not been turned into the ext4 image that stage B streams.
- Nothing has booted it, so `sphenisca-firstboot` has never run.
- Reproducibility was not checked. Expect timestamps, the generated hwdb and the
  user's files to differ between runs.

### 4.2 What qemu would add

With `qemu-aarch64` registered through binfmt (with the F flag, so it works inside the
chroot), pacman could run the real scriptlets and hooks in the image. That changes
three things:

- **Exactness.** The image gets each package's own post-install steps instead of
  our list of equivalents. A new package with a new scriptlet would be handled, not
  reported as "NOT COVERED".
- **A ready image.** The caches, `ldconfig`, the keyring population and so on would
  be done at build time, so the first boot does less work. For a phone, it also has
  fewer ways to fail.
- **Tests.** We could run the busybox applet check in `make-initramfs.sh` (it already
  uses `qemu-aarch64-static` when present), and smoke-test binaries from the image.

For the owner to install on a build host (not done here):

- **Arch (main-rig):** `qemu-user-static` and `qemu-user-static-binfmt`.
- **Debian (valkyrie):** `qemu-user-binfmt` (trixie candidate 1:10.0.13+ds-0+deb13u1)
  and `qemu-user-static`. Without binfmt, `qemu-aarch64-static` alone helps only the
  applet check.

Then `make-rootfs.sh` needs a small change: drop `--noscriptlet` and the hook mask
when binfmt for aarch64 is registered, and keep the host-side steps as a cross-check.
Omamobile builds this way (survey §1.4).

## 5. Initramfs from the snapshot

`scripts/pixel/make-initramfs.sh` has a source switch, set in `scripts/pixel/config.sh`:
`XXOS_DISTRO=debian|alarm`, default `debian`. With `alarm` it calls
`scripts/alarm/initramfs-packages.sh STAGE`, which works as follows.

1. **Checks.** It checks the lock and the files database against the repository key.
   Each package is checked against the lock's SHA-256 and the build-key signature. It
   never contacts a mirror.
2. **Unpack the set.** It unpacks the snapshot's `initramfs` set:
   - the set is `busybox`, `glibc`, `libdrm` and `evtest`, plus `EXTRA_PACKAGES`;
   - headers, static libraries, locales, docs and glibc's programs are left out;
   - the test tools for other GPUs are removed.
3. **Add the shared libraries.** ALARM's `modetest` links cairo, so the closure is
   resolved through the signed files database and only the needed library files are
   copied. That is 19 libraries from 16 packages (cairo, libpciaccess, fontconfig,
   freetype2, pixman, libpng, libx11, libxcb, libxext, libxrender, zlib, brotli, bzip2,
   expat, libxau, libxdmcp), not whole packages.

ALARM's busybox (1.36.1-4) is a static aarch64 executable. The rest of
`make-initramfs.sh` (init, modules, firmware, the library check, cpio) is shared with
the Debian path.

Measured on main-rig, 2026-12-05, `grapheneos` track, no modules and no firmware:

| Source | Initramfs |
|---|---|
| ALARM | 7.2 MiB lz4 (staging tree 14 MiB) |
| Debian | 7.9 MiB (8134 KiB) |

The Debian path was re-run after the change.

valkyrie lacks `bsdtar` and `lz4`, so `make-initramfs.sh` runs on main-rig only.

## 6. Refresh cadence

**Proposal: a weekly snapshot**, plus one on demand when a fix we need lands. This is
the same rhythm the survey priced.

**Owner decision, 2026-12-05: SpheniscaOS is a rolling release that stays one week
behind upstream on purpose**, to let bleeding-edge breakage show up and be fixed
upstream before it reaches a phone. A snapshot is taken weekly, then held for at
least 7 days (watching upstream for reverts and bug reports against what it pulled)
before it is promoted to our repository. A security fix we need may skip the hold,
only by an explicit, reviewed exception.

Promotion policy (owner, 2026-12-05). A snapshot is promoted only when all four hold:

1. **Default hold: 7 days** from the snapshot date, for every package.
2. **Longer hold for high-risk packages.** For a major version change of glibc, Mesa,
   systemd, linux-firmware, wlroots, river, Hyprland or PipeWire, the snapshot waits for
   that package's first point release (`x.y.1`) or 14 days, whichever is later. Until
   then, promote the snapshot with that package held at its previous version.
   - **Hyprland** (added 2026-12-09, as the compositor that replaces river; river stays
     on the list while it is frozen). Hyprland is versioned `0.x`, so a change of the
     second number (0.57 to 0.58) counts as a major change, and its first point release
     is then 0.58.1.
   - **Hyprland's libraries count with it.** A soname change of aquamarine, hyprutils,
     hyprgraphics, hyprlang, hyprcursor, hyprwire or hyprtoolkit is held as a Hyprland
     change, because Hyprland, and later our rebuild, must be rebuilt against it. Such a
     bump broke Omamobile's build once (section 2.1.1).
   - **Our rebuild** (once it exists) is held the same way when it moves to a new
     upstream base, and it passes the gate (3) before it is promoted, like the river
     build did.
3. **Gate on test-pixel.** The held snapshot boots on the test phone and passes the
   reliability checklist: boot, calls and SMS, sleep and wake, graphics and the shell,
   charging, and battery drain against the last baseline. Any failure blocks promotion,
   however long the snapshot has waited.
4. **Rollback stays possible.** The A/B root keeps the previous promoted image bootable,
   and promoted snapshots are never deleted (section 8).

The promotion tooling enforces 1 and 2 and records the result of 3 in the snapshot's
directory. Delay alone is not the safety. The gate is.

- `snapshot.sh` takes today's date as the id. It refuses to overwrite a complete
  snapshot.
- Each refresh adds a new directory, about 0.8 GiB today. The 2026-12-05 run took
  about 2.5 minutes on valkyrie, from start to `DONE`.
- **Review.** Copy the new lock into `scripts/alarm/locks/` and read the diff.
  - Look for: Mesa, the kernel-facing packages (firmware, systemd), and Hyprland with
    the sonames of its libraries (aquamarine, hyprutils, hyprgraphics, hyprlang,
    hyprwire): a soname bump there broke Omamobile's build once.
  - Look for any change to the keyring or the signer column.
  - A new build-key fingerprint always stops the job (section 3.2).
- `packages.tsv` changes go through review like code. The snapshot keeps its own copy
  of the set, so it can be rebuilt later.

## 7. Keeping a rolling base safe for phones

ALARM is rolling, and a phone must not be broken by an upstream push. These rules
follow from that. The rules marked *proposed* are not scripted yet.

- **Images come from a locked snapshot only.** `make-rootfs.sh` and the ALARM
  initramfs source both refuse to run without a complete, signed snapshot, and pacman
  runs with no network. Nothing reads a live mirror after `snapshot.sh`.
- **Snapshots are immutable and kept.** Each is a dated directory with its own signed
  database. Keep at least the last eight (two months), and every snapshot that was
  ever promoted.
- **Staged promotion** (*proposed*):
  - **candidate:** a new snapshot, the lock diff reviewed;
  - **built:** `make-rootfs.sh` reports nothing as "NOT COVERED";
  - **booted:** Boot 2 of `pixel-9-bringup.md` passes on a test phone (systemd, the
    Hyprland session on the panel, touch);
  - **promoted:** the stable channel's pointer (a `current` link served at the
    repository URL) is moved to the snapshot.

  Phones only follow the promoted pointer.
- **Rollback.**
  - **Packages** (*proposed*): move the pointer back to the previous snapshot. On the
    phone, `pacman -Syuu` downgrades to it. Both snapshots are signed by the same key,
    so nothing on the phone changes trust.
  - **Whole image:** keep the previous rootfs tarball, and its ext4 image, beside each
    promoted snapshot.
  - **Boot side:** the A/B slots and stock Android on the other slot stay the way
    back, as in the bring-up plan.
- **Keep the Debian path.** Do not remove it until Boot 2 passes on ALARM:
  `XXOS_DISTRO=debian` stays the default, and the Debian ext4 plan stays documented.
  This is the survey's cost (d).
- **Watch upstream.** A rejected keyring change, or a database that stops resolving,
  stops the refresh. The phone stays on the last promoted snapshot, so a stalled ALARM
  costs freshness, not working phones.

## 8. Open questions for the owner

**Owner answers, 2026-12-05** (orchestrator's reading where the owner left it open):

1. **Keys:** we hold a release key pair (public and private) ourselves; the development
   key is a separate key named `-dev` and never signs a release. Hosting is still open;
   `Server =` stays a placeholder until then.
2. **Modem:** "whichever is more reliable". The oFono binder plugin needs an Android
   radio HAL over binder, which a mainline system without a container does not run, so
   it does not apply here. The front end is **ModemManager** (in ALARM, what the shell
   and apps speak); behind it a bridge to the phone's own modem daemons (Samsung's modem
   protocol), late work after the NV backup (P5; research §14, T19).
3. **"We should just make our own distro":** SpheniscaOS becomes its own distribution
   on the ALARM base, with its own signed repository, PKGBUILDs for our software
   (lisgd, patched river, `xxwm`, XX-WM, `xx-keyboard`), a keyring package and its own
   `os-release`.
4. **qemu-user binfmt:** yes, on valkyrie (the build host; nothing is built on main-rig).
5. **Mali CSF firmware** (orchestrator): linux-firmware's `arch11.8/mali_csffw.bin`,
   redistributable and pinned. Google's r54p2 only as a test fallback, taken from the
   user's own phone and never redistributed.
6. **First boot** (orchestrator): as proposed. Password locked until first boot sets
   one; sshd installed, not enabled; the HTTPS mirror; weekly cadence; keep 8 snapshots
   plus every promoted one.
7. **Kernel modules** (orchestrator): the kernel becomes a package in our repository
   (kernel, modules, `depmod`), owned by the kernel lane's follow-up; the rootfs installs
   it from the repository. Vendor firmware is never in the repository.
8. **ALARM is the official base.** Apply section 9; keep the Debian path until Boot 2
   passes on ALARM.

1. **The release repository key.** Who holds it, where it lives (offline, a hardware
   token), and where the repository is hosted. This decides the `Server =` line
   (a placeholder today) and how the key reaches the phone's pacman keyring.
2. **The modem stack.** Package oFono with the binder plugin for ALARM, or move the
   design to ModemManager (already locked in `later`)?
3. **Our packages.** lisgd, our patched river, `xxwm`, XX-WM and `xx-keyboard` as
   PKGBUILDs in our repository. Until then the session needs them installed by hand.
4. **qemu-user binfmt** on main-rig and/or valkyrie (section 4.2), for exact images.
5. **Mali CSF firmware.** Use linux-firmware-other's `arch11.8/mali_csffw.bin`, or
   keep Google's r54p2 file (`MALI_CSF_FW_SRC`)? It is not known whether ALARM's file
   works with Panthor on the G4.
6. **First-boot policy.**
   - Password: locked, or set at build time?
   - sshd: off by default?
   - Mirror: this one, or another HTTPS mirror?
   - Cadence: weekly?
7. **Kernel modules in the image.** The mainline `make-kernel` output, plus a
   `depmod -b` at image build time. Which lane owns the hand-off?

## 9. Proposed design-doc edits (not applied)

Apply these only once the owner accepts the decision. They are line references as of
this branch.

**`docs/pixel-9-pro-design.md`**

- **:40** "7. **Base: Debian.**" becomes
  "7. **Base: Arch Linux ARM** (aarch64), from our own pinned, signed snapshot
  repository (`docs/alarm-base.md`)."
- **:95** "userspace Debian stable, own package archive" becomes
  "userspace Arch Linux ARM, own signed snapshot repository".
- **:236-241** Replace "Base: Debian stable … package-compatible with Droidian and
  FuriOS" with:
  - ALARM, chosen for Mesa ≥ 26.3, river 0.5, zig and wlroots 0.20 as stock packages
    (owner preference 2026-12-05);
  - glibc, as before.

  Drop the Droidian and FuriOS package compatibility, which does not carry over; the
  shell and apps stay portable. Keep the postmarketOS (Nura) sentence.
- **:220** The modem row: "oFono's binder plugin, presented as ModemManager". Either
  note that oFono must be packaged for ALARM, or change it to ModemManager, depending
  on owner question 2.

**`docs/pixel-9-bringup.md`**

- **:13 and §4.1 (:393-398)** The initramfs "from Debian 13 … arm64 packages"
  becomes:
  - "from the locked ALARM snapshot (`XXOS_DISTRO=alarm`) or Debian 13";
  - add the ALARM size, 7.2 MiB.
- **:443** Stage B, "a Debian ext4 image", becomes "an ext4 image of the ALARM rootfs
  (`scripts/alarm/make-rootfs.sh`)".
- **:446-448** Replace `mmdebstrap` with `make-rootfs.sh`, which needs no binfmt.
  Note the tarball-to-ext4 step, which is still to be written.
- **:151, :167, :246** `xxos-debian.config` is independent of the distribution.
  Rename it, for example to `xxos-userland.config`, in the same change as the script
  that reads it. The text stays.
- **:531-532** `DEBIAN_KEYRING` is needed only for `XXOS_DISTRO=debian`. For ALARM, the
  trust is the pinned build-key fingerprint in `scripts/alarm/lib.sh` plus the
  repository key.
- **:616-620** "Boot 2. Mainline, Debian root in RAM" becomes "Boot 2. Mainline, ALARM
  root in RAM". The go/no-go criteria are unchanged. Boot 2 passing is also the gate
  for retiring the Debian scripts (section 7).
- **:730** "Install on the desk: `debian-archive-keyring`" becomes "keep
  `debian-archive-keyring` while the Debian path stays; optionally
  `qemu-user-static-binfmt` (section 4.2)".
