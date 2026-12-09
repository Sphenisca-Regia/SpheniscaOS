#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Install the "XX-WM (Hyprland)" greeter session: the entry file and the
# handset profile under the profile root, the session scripts and the
# xx-hypr-ipc helper under $PREFIX/libexec, and the session's systemd user
# target under $PREFIX/lib/systemd/user. Hyprland itself comes from the
# distro (0.57 or later: the config is Lua).
#   PREFIX          prefix of the session scripts and the target
#                   (default: /usr/local)
#   XX_WM_USER_UNITS_DIR  user unit directory
#                   (default: $PREFIX/lib/systemd/user)
#   XX_OS_HYPR_DIR  profile root (default: /usr/share/xx-os/hypr)
#   HYPR_IPC_BIN    helper binary (default: hypr-ipc/target/release/xx-hypr-ipc;
#                   skipped with a warning when it is not built)
#   DESTDIR         staging root; with it set, nothing runs as root
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
prefix=${PREFIX:-/usr/local}
root=${XX_OS_HYPR_DIR:-/usr/share/xx-os/hypr}
ipc=${HYPR_IPC_BIN:-$here/../hypr-ipc/target/release/xx-hypr-ipc}
sessions=${XX_WM_SESSIONS_DIR:-/usr/share/wayland-sessions}
units=${XX_WM_USER_UNITS_DIR:-$prefix/lib/systemd/user}
dest=${DESTDIR:-}

if [ -n "$dest" ] || [ "$(id -u)" = 0 ]; then
    sudo=
elif command -v sudo >/dev/null 2>&1; then
    sudo=sudo
else
    sudo=doas
fi

$sudo install -Dm644 "$here/hyprland.lua" "$dest$root/hyprland.lua"
for f in "$here"/handset/*.lua; do
    $sudo install -Dm644 "$f" "$dest$root/handset/${f##*/}"
done
$sudo install -Dm755 "$here/session/xx-wm-hyprland-session" \
    "$dest$prefix/libexec/xx-wm-hyprland-session"
$sudo install -Dm755 "$here/session/xx-wm-hyprland-init" \
    "$dest$prefix/libexec/xx-wm-hyprland-init"
$sudo install -Dm644 "$here/session/xx-wm-hyprland-session.target" \
    "$dest$units/xx-wm-hyprland-session.target"
if [ -x "$ipc" ]; then
    $sudo install -Dm755 "$ipc" "$dest$prefix/libexec/xx-hypr-ipc"
else
    echo "warn: no xx-hypr-ipc at $ipc (cargo build --release in hypr-ipc/);" \
        "the shell's window list stays empty on Hyprland" >&2
fi

tmp=$(mktemp)
trap 'command rm -f "$tmp"' EXIT
sed -e "s|^Exec=.*|Exec=$prefix/libexec/xx-wm-hyprland-session|" \
    "$here/session/xx-wm-hyprland.desktop" >"$tmp"
$sudo install -Dm644 "$tmp" "$dest$sessions/xx-wm-hyprland.desktop"

if [ "$root" != /usr/share/xx-os/hypr ]; then
    echo "note: the session finds the profiles through XX_OS_HYPR_DIR=$root;" \
        "export it for the greeter or install to the default root" >&2
fi
command -v Hyprland >/dev/null 2>&1 || [ -n "$dest" ] || \
    echo "warn: Hyprland not found on PATH" >&2
echo "installed: pick \"XX-WM (Hyprland)\" in the greeter"
