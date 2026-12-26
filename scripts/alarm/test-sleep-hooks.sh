#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Tests for the sleep hooks in sleep/, in a scratch root. No root, no phone.
#   sh scripts/alarm/test-sleep-hooks.sh
set -eu
here=$(cd "$(dirname "$0")" && pwd)
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
SPHENISCA_ROOT=$t
export SPHENISCA_ROOT
fail() { echo "FAIL: $*" >&2; exit 1; }
is() { [ "$(cat "$1")" = "$2" ] || fail "$3: $1 is $(cat "$1"), not $2"; }

cpuidle() { sh "$here/sleep/sphenisca-cpuidle" "$@" 2>/dev/null; }
c=$t/sys/devices/system/cpu
for n in 0 1 10; do
    for s in 0 1; do
        mkdir -p "$c/cpu$n/cpuidle/state$s"
        echo 0 >"$c/cpu$n/cpuidle/state$s/disable"
    done
done
echo 1 >"$c/cpu1/cpuidle/state1/disable" # off by hand
c2=$c/cpu0/cpuidle/state1/disable
note=$t/run/sphenisca/cpuidle-disabled-for-sleep

cpuidle pre suspend
is "$c2" 1 "C2 is off for the sleep"
is "$c/cpu10/cpuidle/state1/disable" 1 "two-digit cores too"
is "$c/cpu0/cpuidle/state0/disable" 0 "WFI stays on"
cpuidle post suspend
is "$c2" 0 "C2 is back after the wake"
is "$c/cpu1/cpuidle/state1/disable" 1 "a state off by hand stays off"
[ ! -e "$note" ] || fail "the note is gone after the wake"

cpuidle pre suspend # post never runs
cpuidle pre suspend
cpuidle post suspend
is "$c2" 0 "a lost post pass does not leave C2 off for good"

mkdir -p "$t/etc/sphenisca"
: >"$t/etc/sphenisca/cpuidle-keep-across-sleep"
cpuidle pre suspend
is "$c2" 0 "the keep file leaves the states alone"

rm -rf "$c"
cpuidle pre suspend || fail "no idle states is not an error"
echo "ok: sphenisca-cpuidle"

# Fake module tools: they edit the scratch /proc/modules and log.
mkdir -p "$t/bin" "$t/proc"
cat >"$t/bin/rmmod" <<'SH'
#!/bin/sh
echo "rmmod $1" >>"$SPHENISCA_ROOT/calls"
[ -e "$SPHENISCA_ROOT/busy" ] && exit 1
grep -v "^$1 " "$SPHENISCA_ROOT/proc/modules" >"$SPHENISCA_ROOT/m" || :
mv "$SPHENISCA_ROOT/m" "$SPHENISCA_ROOT/proc/modules"
SH
cat >"$t/bin/modprobe" <<'SH'
#!/bin/sh
echo "modprobe $1" >>"$SPHENISCA_ROOT/calls"
SH
chmod +x "$t/bin/rmmod" "$t/bin/modprobe"
wifi() { PATH="$t/bin:$PATH" sh "$here/sleep/sphenisca-wifi" "$@" 2>/dev/null; }
calls() { tr '\n' ',' <"$t/calls"; }

: >"$t/calls"
echo 'cfg80211 1 0 - Live 0x0' >"$t/proc/modules"
wifi pre suspend
wifi post suspend
[ -z "$(calls)" ] || fail "a built-in brcmfmac is left alone: $(calls)"

printf 'brcmfmac_wcc 1 0 - Live 0x0\nbrcmfmac 1 1 brcmfmac_wcc, Live 0x0\n' >"$t/proc/modules"
wifi pre suspend
[ "$(calls)" = "rmmod brcmfmac_wcc,rmmod brcmfmac," ] || fail "unload order: $(calls)"
: >"$t/calls"
wifi post suspend
[ "$(calls)" = "modprobe brcmfmac," ] || fail "loaded after the sleep: $(calls)"
: >"$t/calls"
wifi post suspend
[ -z "$(calls)" ] || fail "only once: $(calls)"

echo 'brcmfmac 1 1 - Live 0x0' >"$t/proc/modules"
: >"$t/busy"
wifi pre suspend
: >"$t/calls"
wifi post suspend
[ -z "$(calls)" ] || fail "a module that stayed is not loaded again: $(calls)"
echo "ok: sphenisca-wifi"
