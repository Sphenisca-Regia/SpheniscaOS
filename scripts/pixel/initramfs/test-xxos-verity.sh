#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Tests for initramfs/xxos-verity on the build host. No phone, no device
# mapper, no root: a random root image gets a dm-verity tree from the
# pinned avbtool (avb.sh hashtree); xxos-verity must accept the parameters,
# veritysetup must find every block good through them, one changed byte
# must be caught, and `open` must hand veritysetup or dmsetup (stubs here)
# exactly the right mapping. Bad parameter files must be refused.
#
#   initramfs/test-xxos-verity.sh
#
# Runs xxos-verity under the host's sh, and under busybox sh as well (the
# phone runs busybox): the host's busybox if there is one, else the one in
# TEST_BUSYBOX, for example the initramfs's own arm64 busybox with
# TEST_BUSYBOX_RUNNER=qemu-aarch64 (user-mode emulation; nothing is
# installed or registered).
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
PIXEL=$(dirname "$HERE")
# shellcheck source-path=SCRIPTDIR source=../config.sh
. "$PIXEL/config.sh"
XV=$HERE/xxos-verity
AVB=$PIXEL/avb/avb.sh
mkdir -p "$XXOS_PIXEL_WORK/avb-tests"
T=$(mktemp -d "$XXOS_PIXEL_WORK/avb-tests/verity.XXXXXX")
trap 'rm -rf "$T"' EXIT INT TERM
pass=0 fail=0

ok() { # ok NAME CMD...: CMD must succeed
    name=$1 && shift
    if out=$("$@" 2>&1); then
        echo "PASS $name"; pass=$((pass + 1))
    else
        echo "FAIL $name:"; echo "$out" | sed 's/^/    /'; fail=$((fail + 1))
    fi
}

refused() { # refused NAME PATTERN CMD...: CMD must fail, saying PATTERN
    name=$1 pat=$2 && shift 2
    if out=$("$@" 2>&1); then
        echo "FAIL $name: accepted:"; echo "$out" | sed 's/^/    /'; fail=$((fail + 1))
    elif echo "$out" | tail -n 2 | grep -qE -- "$pat"; then
        echo "PASS $name (refused: $(echo "$out" | tail -n 1))"; pass=$((pass + 1))
    else
        echo "FAIL $name: refused, but without /$pat/:"; echo "$out" | sed 's/^/    /'
        fail=$((fail + 1))
    fi
}

same() { # same NAME WANT GOT
    if [ "$2" = "$3" ]; then
        echo "PASS $1"; pass=$((pass + 1))
    else
        printf 'FAIL %s:\n    want: %s\n    got:  %s\n' "$1" "$2" "$3"; fail=$((fail + 1))
    fi
}

value() { sed -n "s/^$1=//p" "$P"; }

# --- A root image with a tree from avbtool ---------------------------------------
IMG=$T/root.img
P=$IMG.verity
head -c $((4 * 1024 * 1024)) /dev/urandom >"$IMG"
"$AVB" hashtree "$IMG" --name root >"$T/hashtree.log" 2>&1 ||
    { cat "$T/hashtree.log"; die "avb.sh hashtree failed"; }
ROOT=$(value VERITY_ROOT_HASH)
SALT=$(value VERITY_SALT)

# The shells to run under. A busybox is reached through a wrapper in $T/bb,
# so it still runs with PATH cut down to the stub directories below.
SHELLS="sh"
BB=''
if command -v busybox >/dev/null 2>&1; then
    BB=$(command -v busybox)
elif [ -n "${TEST_BUSYBOX:-}" ]; then
    [ -f "$TEST_BUSYBOX" ] || die "no busybox at $TEST_BUSYBOX"
    runner=''
    if [ -n "${TEST_BUSYBOX_RUNNER:-}" ]; then
        runner=$(command -v "$TEST_BUSYBOX_RUNNER") || die "no $TEST_BUSYBOX_RUNNER"
    fi
    mkdir -p "$T/bb"
    printf '#!/bin/sh\nexec %s "%s" "$@"\n' "$runner" "$TEST_BUSYBOX" >"$T/bb/busybox"
    chmod +x "$T/bb/busybox"
    BB=$T/bb/busybox
fi
[ -z "$BB" ] || SHELLS="$SHELLS busybox"
SH=$(command -v sh)

# run_in DIR ARGS...: xxos-verity ARGS under $shell, with PATH=DIR (or the
# normal PATH when DIR is empty).
run_in() {
    d=$1 && shift
    [ -n "$d" ] || d=$PATH
    if [ "$shell" = busybox ]; then
        env PATH="$d" "$BB" sh "$XV" "$@"
    else
        env PATH="$d" "$SH" "$XV" "$@"
    fi
}
run() { run_in '' "$@"; }

for shell in $SHELLS; do
    echo "== under $shell"
    ok "$shell: the parameters avb.sh wrote are good" run check "$P"
    # 4 MiB of data: 8192 sectors, 1024 blocks of 4 KiB, tree from block 1024.
    same "$shell: table" \
        "0 8192 verity 1 /dev/sdz9 /dev/sdz9 4096 4096 1024 1024 sha256 $ROOT $SALT 1 restart_on_corruption" \
        "$(run table "$P" /dev/sdz9)"
    if command -v veritysetup >/dev/null 2>&1; then
        ok "$shell: veritysetup finds every block good" run verify "$P" "$IMG"
    else
        echo "SKIP $shell: no veritysetup on this host"
    fi
    refused "$shell: no such device" "no device" run verify "$P" "$T/nosuch"

    # open: the mapping handed over, with stand-ins for the two tools.
    mkdir -p "$T/vs" "$T/dm" "$T/none" "$T/vsbad"
    for d in vs dm none vsbad; do ln -sf "$(command -v tr)" "$T/$d/tr"; done
    printf '#!/bin/sh\nprintf "%%s\\n" "$*" >"%s"\n' "$T/vs.args" >"$T/vs/veritysetup"
    printf '#!/bin/sh\nprintf "%%s\\n" "$*" >"%s"\n' "$T/dm.args" >"$T/dm/dmsetup"
    printf '#!/bin/sh\nexit 1\n' >"$T/vsbad/veritysetup"
    chmod +x "$T/vs/veritysetup" "$T/dm/dmsetup" "$T/vsbad/veritysetup"
    rm -f "$T/vs.args" "$T/dm.args"
    ok "$shell: open with veritysetup" run_in "$T/vs" open "$P" "$IMG" xxos-root
    same "$shell: veritysetup arguments" \
        "open $IMG xxos-root $IMG $ROOT --no-superblock --format=1 --hash=sha256 --data-block-size=4096 --hash-block-size=4096 --data-blocks=1024 --hash-offset=4194304 --salt=$SALT --restart-on-corruption" \
        "$(cat "$T/vs.args" 2>/dev/null)"
    ok "$shell: open with dmsetup" run_in "$T/dm" open "$P" "$IMG" xxos-root
    same "$shell: dmsetup arguments" \
        "create xxos-root --readonly --table 0 8192 verity 1 $IMG $IMG 4096 4096 1024 1024 sha256 $ROOT $SALT 1 restart_on_corruption" \
        "$(cat "$T/dm.args" 2>/dev/null)"
    refused "$shell: open, neither tool" "neither veritysetup nor dmsetup" \
        run_in "$T/none" open "$P" "$IMG" xxos-root
    refused "$shell: open, the tool fails" "could not map" \
        run_in "$T/vsbad" open "$P" "$IMG" xxos-root
    refused "$shell: open, a bad mapping name" "bad mapping name" run open "$P" "$IMG" "../x"
done

echo "== on corruption"
sed 's/^VERITY_SALT=.*/&/' "$P" >"$T/panic.verity"
echo "VERITY_ON_CORRUPTION=panic" >>"$T/panic.verity"
same "panic instead of restart" "1 panic_on_corruption" \
    "$(sh "$XV" table "$T/panic.verity" /dev/x | awk '{ print $(NF - 1), $NF }')"

echo "== one changed byte"
if command -v veritysetup >/dev/null 2>&1; then
    cp "$IMG" "$T/bad.img"
    printf '\001' | dd of="$T/bad.img" bs=1 seek=$((3 * 1024 * 1024 + 5)) conv=notrunc 2>/dev/null
    refused "a changed data byte" "does not match root hash" sh "$XV" verify "$P" "$T/bad.img"
    cp "$IMG" "$T/bad.img"
    printf '\001' | dd of="$T/bad.img" bs=1 seek=$((4 * 1024 * 1024 + 100)) conv=notrunc 2>/dev/null
    refused "a changed tree byte" "does not match root hash" sh "$XV" verify "$P" "$T/bad.img"
    other=$(printf '%s' "$ROOT" | tr '0-9a-f' '1-9a-f0')
    sed "s/^VERITY_ROOT_HASH=.*/VERITY_ROOT_HASH=$other/" "$P" >"$T/other.verity"
    refused "another root hash" "does not match root hash" sh "$XV" verify "$T/other.verity" "$IMG"
fi

echo "== bad parameter files are refused"
# variant NAME PATTERN SED-EXPRESSION [EXTRA-LINE]: P edited must be refused
variant() {
    sed "$3" "$P" >"$T/v.verity"
    [ $# -lt 4 ] || printf '%s\n' "$4" >>"$T/v.verity"
    refused "$1" "$2" sh "$XV" check "$T/v.verity"
}
variant "a missing root hash" "VERITY_ROOT_HASH missing" '/^VERITY_ROOT_HASH=/d'
variant "a missing salt" "VERITY_SALT missing" '/^VERITY_SALT=/d'
variant "a name given twice" "given twice" '' "VERITY_ROOT_HASH=$ROOT"
variant "an unknown name" "unknown name" '' "VERITY_EXTRA=1"
variant "a line without =" "not NAME=VALUE" '' "reboot"
# shellcheck disable=SC2016 # the $(...) must reach the file unexpanded
variant "a command in a value" "not lower-case hex" 's/^VERITY_SALT=.*/VERITY_SALT=$(reboot)/'
variant "upper-case hex" "not lower-case hex" "s/^VERITY_ROOT_HASH=.*/VERITY_ROOT_HASH=$(printf '%s' "$ROOT" | tr a-f A-F)/"
variant "a short root hash" "needs 64" 's/^VERITY_ROOT_HASH=\(.*\)..$/VERITY_ROOT_HASH=\1/'
variant "an odd salt" "odd number" 's/^VERITY_SALT=\(.*\).$/VERITY_SALT=\1/'
variant "version 0" "only 1" 's/^VERITY_VERSION=.*/VERITY_VERSION=0/'
variant "md5" "sha256 or sha512" 's/^VERITY_HASH_ALG=.*/VERITY_HASH_ALG=md5/'
variant "a sha256 hash called sha512" "needs 128" 's/^VERITY_HASH_ALG=.*/VERITY_HASH_ALG=sha512/'
variant "8 KiB blocks" "block size" 's/^VERITY_DATA_BLOCK_SIZE=.*/VERITY_DATA_BLOCK_SIZE=8192/'
variant "no data blocks" "is 0" 's/^VERITY_DATA_BLOCKS=.*/VERITY_DATA_BLOCKS=0/'
variant "a leading zero" "not a number" 's/^VERITY_DATA_BLOCKS=/&0/'
variant "a negative offset" "not a number" 's/^VERITY_HASH_OFFSET=/&-/'
variant "a huge number" "too large" 's/^VERITY_DATA_BLOCKS=.*/VERITY_DATA_BLOCKS=1234567890123456789/'
variant "an offset off the block grid" "whole number" 's/^VERITY_HASH_OFFSET=.*/VERITY_HASH_OFFSET=4194305/'
variant "a tree inside the data" "inside the data" 's/^VERITY_HASH_OFFSET=.*/VERITY_HASH_OFFSET=4096/'
variant "a partition name with a slash" "bad VERITY_PARTITION" 's|^VERITY_PARTITION=.*|VERITY_PARTITION=../root|'
variant "ignore corruption" "restart or panic" '' "VERITY_ON_CORRUPTION=ignore"
refused "no parameters file" "no parameters file" sh "$XV" check "$T/nosuch.verity"
refused "an unknown command" "unknown command" sh "$XV" mount "$P"

echo
echo "xxos-verity tests: $pass passed, $fail failed"
[ "$fail" = 0 ]
