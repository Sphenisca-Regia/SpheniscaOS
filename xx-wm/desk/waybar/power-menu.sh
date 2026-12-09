#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
#
# The desk bar's power button: pick lock, suspend, restart or power off in
# fuzzel, then ask logind, the way the XX-WM power menu and the desk binds do
# (no sudo, no wlogout). Lock is a logind lock request, which the XX-WM lock
# answers (C2). Closing the picker does nothing.
set -u

LOGIN1_DEST=org.freedesktop.login1
LOGIN1_PATH=/org/freedesktop/login1
LOGIN1_IFACE=org.freedesktop.login1.Manager

choice=$(printf 'Lock\nSuspend\nRestart\nPower off\n' |
    fuzzel --dmenu --prompt 'Power: ' --lines 4 --width 20) || exit 0

case $choice in
    Lock) exec loginctl lock-session ;;
    Suspend) method=Suspend ;;
    Restart) method=Reboot ;;
    'Power off') method=PowerOff ;;
    *) exit 0 ;;
esac

exec busctl call "$LOGIN1_DEST" "$LOGIN1_PATH" "$LOGIN1_IFACE" "$method" b false
