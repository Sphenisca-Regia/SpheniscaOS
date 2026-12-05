#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Tests for avb.sh on files only: sign a copy of the slot-B images with
# throwaway test keys, check that everything verifies, that one changed byte
# anywhere makes it fail, that the rollback indexes, locations and
# descriptors are what the plan says (avbtool info_image), and that the
# refusals hold. Nothing here talks to a phone.
#
#   test-avb.sh [SLOT_B_DIR]
#
# SLOT_B_DIR: the five unsigned or dev-signed slot-B images, by default
# $XXOS_OUT/mainline/images/slot-b from make-boot-images.sh (a dummy-kernel
# run is enough). They are copied first; the originals are never changed.
# Test keys: $XXOS_AVB_TEST_KEYS (default $XXOS_PIXEL_WORK/avb-test-keys),
# made with avb.sh test-keys when missing. Stock metadata for the --stock
# tests: $XXOS_PIXEL_WORK/factory/stock/vbmeta.img, skipped if absent.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source-path=SCRIPTDIR source=../config.sh
. "$HERE/../config.sh"
need python3 od dd cmp

AVB=$HERE/avb.sh
SRC=${1:-$(build_out mainline)/images/slot-b}
KEYS=${XXOS_AVB_TEST_KEYS:-$XXOS_PIXEL_WORK/avb-test-keys}
STOCK=$XXOS_PIXEL_WORK/factory/stock/vbmeta.img
AVBTOOL_PY=${AVBTOOL_PY:-$XXOS_PIXEL_WORK/tools/aosp/avb/avbtool.py}
PARTS="boot init_boot vendor_boot vendor_kernel_boot dtbo"

for p in $PARTS; do
    [ -f "$SRC/$p.img" ] || die "no $SRC/$p.img (run make-boot-images.sh, a dummy kernel is enough)"
done
[ -f "$KEYS/root.pem" ] || "$AVB" test-keys "$KEYS"

mkdir -p "$XXOS_PIXEL_WORK/avb-tests"
T=$(mktemp -d "$XXOS_PIXEL_WORK/avb-tests/run.XXXXXX")
trap 'rm -rf "$T"' EXIT
LOG=$T/log
pass=0 fail=0

ok() { # ok NAME CMD...: CMD must succeed
    _n=$1
    shift
    if "$@" >"$LOG" 2>&1; then
        pass=$((pass + 1))
        echo "PASS $_n"
    else
        fail=$((fail + 1))
        echo "FAIL $_n (exit $?):"
        sed 's/^/    /' "$LOG" | tail -n 15
    fi
}

refused() { # refused NAME PATTERN CMD...: CMD must fail, PATTERN in its last lines
    _n=$1 _p=$2
    shift 2
    if "$@" >"$LOG" 2>&1; then
        fail=$((fail + 1))
        echo "FAIL $_n: succeeded, should have failed"
    elif tail -n 3 "$LOG" | grep -qE -- "$_p"; then
        # The reason must be in the last lines, where the failure is.
        pass=$((pass + 1))
        echo "PASS $_n (refused: $(tail -n 3 "$LOG" | grep -E -m1 -- "$_p" | cut -c1-120))"
    else
        fail=$((fail + 1))
        echo "FAIL $_n: failed, but without /$_p/:"
        sed 's/^/    /' "$LOG" | tail -n 15
    fi
}

info() { # info IMAGE: avbtool info_image
    python3 -I "$AVBTOOL_PY" info_image --image "$1"
}

has() { # has IMAGE EXTENDED-REGEX...: info_image shows every line
    _i=$1
    shift
    info "$_i" >"$T/info" || return 1
    for _re in "$@"; do
        grep -qE -- "$_re" "$T/info" || {
            echo "info_image $_i lacks /$_re/"
            return 1
        }
    done
}

summary_is() { # summary_is IMAGE EXPECTED: avbhelper summary, in any order
    python3 -I "$HERE/avbhelper.py" --avbtool "$AVBTOOL_PY" \
        --avbtool-sha256 "$(sed -n 's/^AVBTOOL_SHA256=//p' "$AVB")" \
        summary "$1" | sort >"$T/summary"
    printf '%s\n' "$2" | sort | diff -u - "$T/summary"
}

data_size() { # data_size IMAGE: the image's size before its footer
    info "$1" | sed -n 's/^Original image size: *\([0-9]*\) bytes/\1/p'
}

key_sha1() { # key_sha1 FILE
    python3 -I -c 'import hashlib,sys; print(hashlib.sha1(open(sys.argv[1],"rb").read()).hexdigest())' "$1"
}

part_size() { # part_size PARTITION (config.sh)
    case $1 in
    boot) echo "$BOOT_SIZE" ;;
    init_boot) echo "$INIT_BOOT_SIZE" ;;
    vendor_boot) echo "$VENDOR_BOOT_SIZE" ;;
    vendor_kernel_boot) echo "$VENDOR_KERNEL_BOOT_SIZE" ;;
    dtbo) echo "$DTBO_SIZE" ;;
    esac
}

flip() { # flip FILE OFFSET: change one byte
    _b=$(od -An -tu1 -j "$2" -N1 "$1" | tr -d ' ')
    # shellcheck disable=SC2059 # the format is the octal escape
    printf "\\$(printf %o $(((_b + 1) % 256)))" |
        dd of="$1" bs=1 seek="$2" conv=notrunc 2>/dev/null
    [ "$(od -An -tu1 -j "$2" -N1 "$1" | tr -d ' ')" != "$_b" ]
}

vbmeta_offset() { # vbmeta_offset IMAGE: where the footer says vbmeta starts
    info "$1" | sed -n 's/^ *VBMeta offset: *//p'
}

fresh() { # fresh: $T/img back to the signed set
    rm -rf "$T/img"
    cp -R "$T/signed" "$T/img"
}

# What a verification failure says (avbtool, avbhelper).
TAMPERED='does not match|does not verify|[Ss]ignature check failed|not signed by|Error verifying|[Ii]nvalid|[Mm]ismatch'
# Rollback indexes in the stock scheme: the security patch day, 00:00 UTC.
RB_IMG=1796083200 # 2026-12-01
RB_VB=1777939200  # 2026-05-05

echo "== keys"
ok "keys: the test keys pass the checks" "$AVB" keys "$KEYS"
ok "pkmd: 1032-byte avb_custom_key blob" "$AVB" pkmd "$KEYS" "$T/pkmd.bin"
ok "pkmd: its sha256 is the root key fingerprint" sh -c \
    "\"$AVB\" keys \"$KEYS\" | grep '^root:' | grep -q \"\$(sha256sum \"$T/pkmd.bin\" | cut -d' ' -f1)\""

echo "== chain mode (boot:6, vendor_kernel_boot:7; vbmeta_b at 5)"
mkdir -p "$T/signed"
for p in $PARTS; do cp "$SRC/$p.img" "$T/signed/"; done
ok "sign the five images (rollback 2026-12-01)" "$AVB" sign "$T/signed" "$KEYS" --rollback 2026-12-01
ok "vbmeta_b (rollback 2026-05-05)" "$AVB" vbmeta "$T/signed" "$KEYS" --rollback 2026-05-05
ok "verify the signed set" "$AVB" verify "$T/signed" "$KEYS"
ok "vbmeta.digest written" grep -qE '^[0-9a-f]{64}$' "$T/signed/avb/vbmeta.digest.sha256"
ok "info_image vbmeta: RSA-4096, rollback $RB_VB at 5, flags 0, two chains" has "$T/signed/vbmeta.img" \
    "^Algorithm: +SHA256_RSA4096" "^Rollback Index: +$RB_VB\$" "^Rollback Index Location: +5\$" \
    "^Flags: +0\$" "Partition Name: +boot" "Rollback Index Location: +6" \
    "Partition Name: +vendor_kernel_boot" "Rollback Index Location: +7"
bk=$(key_sha1 "$T/signed/avb/boot-key.bin")
ok "descriptors of vbmeta_b" summary_is "$T/signed/vbmeta.img" "header alg=SHA256_RSA4096 rollback=$RB_VB location=5 flags=0 footer=no
ChainPartition boot location=6 key_sha1=$bk
ChainPartition vendor_kernel_boot location=7 key_sha1=$bk
Hash init_boot size=$(data_size "$T/signed/init_boot.img")
Hash vendor_boot size=$(data_size "$T/signed/vendor_boot.img")
Hash dtbo size=$(data_size "$T/signed/dtbo.img")
Property - com.android.build.init_boot.os_version=${OS_VERSION%%.*}
Property - com.android.build.init_boot.security_patch=$SECURITY_PATCH"
ok "info_image boot: rollback $RB_IMG at 6, props" has "$T/signed/boot.img" \
    "^Rollback Index: +$RB_IMG\$" "^Rollback Index Location: +6\$" "^Flags: +0\$" \
    "Prop: com.android.build.boot.security_patch -> '$SECURITY_PATCH'" "Partition Name: +boot"
ok "info_image vendor_kernel_boot: rollback $RB_IMG at 7" has "$T/signed/vendor_kernel_boot.img" \
    "^Rollback Index: +$RB_IMG\$" "^Rollback Index Location: +7\$"
ok "info_image dtbo: footer at location 5 (a label: hashed into vbmeta_b)" has "$T/signed/dtbo.img" \
    "^Rollback Index Location: +5\$" "Partition Name: +dtbo"
for p in $PARTS; do
    ok "info_image $p: footer for a $(part_size "$p")-byte partition" has "$T/signed/$p.img" \
        "^Image size: +$(part_size "$p") bytes" "^Original image size: " "^Footer version: "
    [ "$(wc -c <"$T/signed/$p.img")" -le "$(part_size "$p")" ] || {
        fail=$((fail + 1))
        echo "FAIL $p.img is larger than its partition"
    }
done

echo "== one changed byte must fail"
for p in $PARTS; do
    fresh
    # The middle of the image data, well before the footer (dtbo is tiny).
    flip "$T/img/$p.img" $(($(data_size "$T/img/$p.img") / 2))
    refused "tamper $p data" "$TAMPERED" "$AVB" verify "$T/img" "$KEYS"
done
for p in boot vendor_kernel_boot; do
    fresh
    # Inside the chained image's own signed vbmeta: byte 8 of the hash in
    # its authentication block (after the 256-byte header).
    off=$(vbmeta_offset "$T/img/$p.img")
    flip "$T/img/$p.img" $((off + 256 + 8))
    refused "tamper $p vbmeta block" "$TAMPERED" "$AVB" verify "$T/img" "$KEYS"
done
for at in 300 1000 2000; do
    fresh
    flip "$T/img/vbmeta.img" "$at"
    refused "tamper vbmeta_b byte $at" "$TAMPERED" "$AVB" verify "$T/img" "$KEYS"
done
fresh
mkdir -p "$T/swapped"
python3 -I "$AVBTOOL_PY" extract_public_key --key "$KEYS/root.pem" --output "$T/r.bin"
openssl rsa -in "$KEYS/root.pem" -pubout -out "$T/swapped/boot.pub.pem" 2>/dev/null
openssl rsa -in "$KEYS/boot.pem" -pubout -out "$T/swapped/root.pub.pem" 2>/dev/null
refused "verify against the swapped keys" "$TAMPERED" "$AVB" verify "$T/img" "$T/swapped"
mkdir -p "$T/pub"
openssl rsa -in "$KEYS/root.pem" -pubout -out "$T/pub/root.pub.pem" 2>/dev/null
openssl rsa -in "$KEYS/boot.pem" -pubout -out "$T/pub/boot.pub.pem" 2>/dev/null
ok "verify with public keys only" "$AVB" verify "$T/img" "$T/pub"

echo "== hash mode (all five as hash descriptors in vbmeta_b)"
fresh
ok "vbmeta_b, hash mode" "$AVB" vbmeta "$T/img" "$KEYS" --mode hash --rollback 2026-05-05
ok "verify, hash mode" "$AVB" verify "$T/img" "$KEYS"
ok "no chain descriptors in hash mode" sh -c \
    "! python3 -I \"$AVBTOOL_PY\" info_image --image \"$T/img/vbmeta.img\" | grep -q 'Chain Partition'"
ok "five hash descriptors in hash mode" sh -c \
    "[ \$(python3 -I \"$AVBTOOL_PY\" info_image --image \"$T/img/vbmeta.img\" | grep -c 'Hash descriptor:') = 5 ]"
flip "$T/img/init_boot.img" 4096
refused "hash mode: tamper init_boot" "$TAMPERED" "$AVB" verify "$T/img" "$KEYS"

echo "== rollback values"
fresh
ok "a plain number" "$AVB" vbmeta "$T/img" "$KEYS" --rollback 7
ok "info_image shows 7" has "$T/img/vbmeta.img" "^Rollback Index: +7\$"
refused "a bad date" "a number or YYYY-MM-DD" "$AVB" vbmeta "$T/img" "$KEYS" --rollback 2026-5-5

echo "== refusals"
fresh
refused "location 0 (stock's vbmeta)" "stock Android's" "$AVB" vbmeta "$T/img" "$KEYS" --location 0
refused "location 4 (stock's init_boot)" "stock Android's" "$AVB" vbmeta "$T/img" "$KEYS" --location 4
refused "location 8 (past the secure element's 8)" "secure element keeps 8" "$AVB" vbmeta "$T/img" "$KEYS" --location 8
refused "vbmeta_b on a chain's location" "used twice" "$AVB" vbmeta "$T/img" "$KEYS" --location 6
refused "two chains on one location" "used twice" env XXOS_AVB_CHAINS="boot:6 vendor_kernel_boot:6" "$AVB" vbmeta "$T/img" "$KEYS"
refused "an unknown mode" "chain or hash" "$AVB" vbmeta "$T/img" "$KEYS" --mode none
refused "one of our images from stock" "is ours" "$AVB" vbmeta "$T/img" "$KEYS" --stock /dev/null --stock-parts boot
refused "a key directory inside git" "inside a git work tree" "$AVB" keys "$HERE"
mkdir -p "$T/k-aosp" "$T/k-same" "$T/k-2048" "$T/k-mode"
for d in k-aosp k-same k-2048 k-mode; do cp "$KEYS/boot.pem" "$T/$d/boot.pem"; done
cp "$(dirname "$AVBTOOL_PY")/test/data/testkey_rsa4096.pem" "$T/k-aosp/root.pem"
cp "$KEYS/boot.pem" "$T/k-same/root.pem"
openssl genpkey -quiet -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$T/k-2048/root.pem"
cp "$KEYS/root.pem" "$T/k-mode/root.pem"
chmod 600 "$T"/k-*/*.pem
chmod 644 "$T/k-mode/root.pem"
refused "the AOSP test key" "public AOSP test key" "$AVB" keys "$T/k-aosp"
refused "root and boot the same key" "the same key" "$AVB" keys "$T/k-same"
refused "an RSA-2048 key" "not an RSA-4096" "$AVB" keys "$T/k-2048"
refused "a readable private key" "mode 644" "$AVB" keys "$T/k-mode"
refused "test-keys inside git" "inside a git work tree" "$AVB" test-keys "$HERE/keys-must-not-exist"
[ ! -e "$HERE/keys-must-not-exist" ] || {
    rmdir "$HERE/keys-must-not-exist" 2>/dev/null || true
}
refused "test-keys over existing keys" "not overwriting" "$AVB" test-keys "$KEYS"

echo "== stock firmware descriptors (--stock)"
if [ -f "$STOCK" ]; then
    fresh
    ok "vbmeta_b with stock's pvmfw and abl descriptors" "$AVB" vbmeta "$T/img" "$KEYS" \
        --stock "$STOCK" --stock-parts pvmfw,abl
    ok "verify --stock: copies identical to stock" "$AVB" verify "$T/img" "$KEYS" --stock "$STOCK"
    refused "verify without --stock: no image for pvmfw" "no .*/abl.img, and not a copy" "$AVB" verify "$T/img" "$KEYS"
    refused "a partition stock does not hash" "no hash descriptor for: nosuch" "$AVB" vbmeta "$T/img" "$KEYS" \
        --stock "$STOCK" --stock-parts nosuch
else
    echo "SKIP no $STOCK"
fi

echo "== dm-verity hashtree for a root image"
fresh
head -c $((8 * 1024 * 1024)) /dev/urandom >"$T/img/root.img"
ok "hashtree footer" "$AVB" hashtree "$T/img/root.img" --name root
ok "parameters file" grep -qE '^VERITY_ROOT_HASH=[0-9a-f]{64}$' "$T/img/root.img.verity"
veritysetup_verify() {
    # shellcheck disable=SC1090,SC1091 # written by avb.sh hashtree
    . "$T/img/root.img.verity"
    veritysetup verify "$T/img/root.img" "$T/img/root.img" "$VERITY_ROOT_HASH" \
        --no-superblock --format="$VERITY_VERSION" --hash="$VERITY_HASH_ALG" \
        --data-block-size="$VERITY_DATA_BLOCK_SIZE" --hash-block-size="$VERITY_HASH_BLOCK_SIZE" \
        --data-blocks="$VERITY_DATA_BLOCKS" --hash-offset="$VERITY_HASH_OFFSET" --salt="$VERITY_SALT"
}
if command -v veritysetup >/dev/null 2>&1; then
    ok "veritysetup verify (userspace, no device mapper)" veritysetup_verify
else
    echo "SKIP no veritysetup"
fi
ok "vbmeta_b with the root hashtree descriptor" "$AVB" vbmeta "$T/img" "$KEYS" --root "$T/img/root.img"
ok "info_image vbmeta: hashtree descriptor for root" has "$T/img/vbmeta.img" \
    "Hashtree descriptor:" "Partition Name: +root" "Root Digest: +$(sed -n 's/^VERITY_ROOT_HASH=//p' "$T/img/root.img.verity")"
ok "verify --root" "$AVB" verify "$T/img" "$KEYS" --root "$T/img/root.img"
flip "$T/img/root.img" $((5 * 1024 * 1024 + 17))
refused "tamper root: avb.sh verify" "$TAMPERED" "$AVB" verify "$T/img" "$KEYS" --root "$T/img/root.img"
if command -v veritysetup >/dev/null 2>&1; then
    refused "tamper root: veritysetup verify" "fail|corrupt" veritysetup_verify
fi

echo "== the originals are untouched"
for p in $PARTS; do
    ok "$p.img in $SRC has no test-key signature" sh -c \
        "! python3 -I \"$AVBTOOL_PY\" verify_image --image \"$SRC/$p.img\" --key \"$KEYS/boot.pem\" >/dev/null 2>&1"
done

echo
echo "avb tests: $pass passed, $fail failed"
[ "$fail" = 0 ]
