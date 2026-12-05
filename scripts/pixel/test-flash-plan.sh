#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Tests for check-flash-plan.sh: small plans that must pass, and one-line
# changes of them that must be refused. Plans are text files in a temporary
# directory; nothing is run from them and nothing talks to a phone.
#
#   test-flash-plan.sh [PLAN-KIND PLAN]...
#
# Each extra PLAN-KIND PLAN pair (for example the FLASH-PLAN.txt that
# make-boot-images.sh wrote, with `signed` or `unsigned`) must pass too.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
CHECK=$HERE/check-flash-plan.sh
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT INT TERM
pass=0 fail=0
OK="owner OK at the time"

good() { # good NAME KIND PLAN: the checker must accept PLAN
    if out=$("$CHECK" "$3" "$2" 2>&1); then
        echo "PASS $1"; pass=$((pass + 1))
    else
        echo "FAIL $1: refused:"; echo "$out" | sed 's/^/    /'; fail=$((fail + 1))
    fi
}

bad() { # bad NAME KIND PATTERN: the checker must refuse $T/plan, saying PATTERN
    if out=$("$CHECK" "$T/plan" "$2" 2>&1); then
        echo "FAIL $1: accepted"; fail=$((fail + 1))
    elif echo "$out" | tail -n 1 | grep -qE -- "$3"; then
        echo "PASS $1 (refused: $(echo "$out" | tail -n 1))"; pass=$((pass + 1))
    else
        echo "FAIL $1: refused, but without /$3/:"; echo "$out" | sed 's/^/    /'
        fail=$((fail + 1))
    fi
}

# The smallest plans of each kind that follow every rule.
cat >"$T/unsigned" <<EOF
# a comment may say anything that is not forbidden
fastboot getvar product   # P4, $OK
fastboot boot /x/ramboot.img   # P3, $OK
fastboot flash boot_b /x/boot.img   # P6, $OK
fastboot flash init_boot_b /x/init_boot.img   # P6, $OK
fastboot flash vendor_boot_b /x/vendor_boot.img   # P6, $OK
fastboot flash vendor_kernel_boot_b /x/vendor_kernel_boot.img   # P6, $OK
fastboot flash dtbo_b /x/dtbo.img   # P6, $OK
fastboot reboot   # P7, $OK
EOF
{
    cat "$T/unsigned"
    echo "fastboot flashing get_unlock_ability   # P4, $OK"
    echo "fastboot flash vbmeta_b /x/vbmeta.img   # P13, $OK"
    echo "fastboot flash avb_custom_key /x/avb/pkmd.bin   # P12, $OK"
    echo "# Step 6: the lock is described in the plan document, never written here."
} >"$T/signed"

echo "== plans that must pass"
good "minimal unsigned plan" unsigned "$T/unsigned"
good "minimal signed plan" signed "$T/signed"
while [ $# -ge 2 ]; do
    good "given $1 plan $2" "$1" "$2"
    shift 2
done

# with KIND LINE: the minimal plan of KIND plus LINE.
with() { cat "$T/$1" >"$T/plan" && printf '%s\n' "$2" >>"$T/plan"; }

echo "== one bad line must be refused, in both kinds"
for k in unsigned signed; do
    with $k "fastboot flashing lock   # P14, $OK"
    bad "$k: a runnable lock" $k "forbidden 'flashing"
    with $k "fastboot flashing unlock   # P15, $OK"
    bad "$k: a runnable unlock" $k "forbidden 'flashing"
    with $k "# then: fastboot flashing lock"
    bad "$k: a lock even in a comment" $k "forbidden 'flashing"
    with $k "fastboot  flashing   lock   # P14, $OK"
    bad "$k: a lock with extra spaces" $k "forbidden 'flashing"
    with $k "fastboot erase avb_custom_key   # P8, $OK"
    bad "$k: an erase" $k "forbidden 'erase'"
    with $k "fastboot -w   # P8, $OK"
    bad "$k: a wipe flag" $k "outside the known set"
    with $k "fastboot format userdata   # P8, $OK"
    bad "$k: a format" $k "forbidden 'format'"
    with $k "fastboot flash boot_a /x/boot.img   # P6, $OK"
    bad "$k: slot a" $k "forbidden '_a"
    with $k "fastboot --slot=all flash boot /x/boot.img   # P6, $OK"
    bad "$k: --slot" $k "forbidden '--slot'"
    with $k "fastboot set_active b   # P7, $OK"
    bad "$k: a slot switch spelled out" $k "forbidden 'set.active'"
    with $k "fastboot oem uart enable   # P2, $OK"
    bad "$k: an oem command" $k "forbidden 'oem '"
    with $k "fastboot flash --disable-verification vbmeta_b /x/v.img   # P13, $OK"
    bad "$k: disabled verification" $k "forbidden 'disable-verif'"
    with $k "fastboot flashing unlock_critical   # P1, $OK"
    bad "$k: unlock_critical" $k "forbidden"
    with $k "fastboot flash boot_b /x/boot.img"
    bad "$k: an untagged step" $k "untagged steps"
    with $k "fastboot flash boot_b /x/boot.img   # P6"
    bad "$k: a step without the owner's OK" $k "untagged steps"
    with $k "  fastboot flash boot_b /x/boot.img   # P6, $OK"
    bad "$k: an indented step" $k "indented fastboot lines"
    with $k "fastboot flash super_b /x/super.img   # P6, $OK"
    bad "$k: a partition outside the set" $k "outside the allowed set: super_b"
    with $k "fastboot flash boot /x/boot.img   # P6, $OK"
    bad "$k: a partition without its slot" $k "outside the allowed set: boot\$"
    with $k "fastboot update /x/image.zip   # P10, $OK"
    bad "$k: fastboot update" $k "outside the known set: update"
    with $k "fastboot flash vbmeta /x/vbmeta.img   # P13, $OK"
    bad "$k: the main vbmeta" $k "forbidden 'vbmeta"
    with $k "fastboot flash vbmeta_system_b /x/v.img   # P13, $OK"
    bad "$k: vbmeta_system" $k "forbidden 'vbmeta"
done

echo "== only the signed kind may write verification metadata"
with unsigned "fastboot flash vbmeta_b /x/vbmeta.img   # P13, $OK"
bad "unsigned: vbmeta_b" unsigned "forbidden 'vbmeta'"
with unsigned "fastboot flash avb_custom_key /x/pkmd.bin   # P12, $OK"
bad "unsigned: avb_custom_key" unsigned "forbidden 'avb_custom_key'"
with unsigned "fastboot flashing get_unlock_ability   # P4, $OK"
bad "unsigned: any flashing, even the query" unsigned "forbidden 'flashing'"
with signed "fastboot flashing get_unlock_ability"
bad "signed: the query untagged" signed "untagged steps"
with signed "# fastboot flashing get_unlock_ability, said in a comment"
bad "signed: flashing outside the query line" signed "outside the read-only query"
with signed "fastboot flashing lock_bootloader   # P14, $OK"
bad "signed: another flashing verb" signed "forbidden 'flashing|outside the read-only query"
cp "$T/signed" "$T/plan"
bad "an unknown plan kind" both "unsigned or signed"
rm -f "$T/plan"
bad "a missing plan" signed "no $T/plan"

echo "flash-plan tests: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
