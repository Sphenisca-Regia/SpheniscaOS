#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Sign the slot-B boot images for a locked bootloader with our own key in
# avb_custom_key (docs/verified-boot-plan.md). It only reads and writes
# files: nothing here talks to a phone, and no key is ever written inside
# the repository.
#
#   avb.sh test-keys DIR          throwaway RSA-4096 keys (root.pem, boot.pem)
#   avb.sh keys KEYDIR            check a key directory, print fingerprints
#   avb.sh pkmd KEYDIR OUT        avb_custom_key blob from the root key
#   avb.sh sign IMGDIR KEYDIR     hash footers on the five slot-B images,
#                                 signed by the boot key
#   avb.sh vbmeta IMGDIR KEYDIR   IMGDIR/vbmeta.img (flashed as vbmeta_b),
#                                 signed by the root key
#   avb.sh hashtree IMAGE         dm-verity hashtree footer on a root image
#   avb.sh verify IMGDIR KEYDIR   verify everything against the keys
#
# Rollback index locations. The secure element keeps 8 and stock Android
# uses 0-4, so 5, 6 and 7 are ours: vbmeta_b itself at 5, and in chain
# mode boot at 6 and vendor_kernel_boot at 7 (XXOS_AVB_CHAINS). avbtool
# allows one chain per location, so the other three images (init_boot,
# vendor_boot, dtbo: an empty ramdisk, an empty fragment, the board id)
# are always hash descriptors in vbmeta_b.
#
# Options:
#   --rollback R        sign, vbmeta, hashtree: rollback index, a number or
#                       YYYY-MM-DD (that day 00:00 UTC in seconds, stock's
#                       own scheme). sign: of the images; vbmeta: of vbmeta_b
#   --location L        vbmeta: vbmeta_b's own location (default 5)
#   --mode chain|hash   vbmeta: chain boot and vendor_kernel_boot to the boot
#                       key (default), or hash descriptors for all five
#   --stock VBMETA --stock-parts a,b,..
#                       vbmeta: copy these hash descriptors from a stock
#                       vbmeta (firmware partitions we never build); verify:
#                       compare them against VBMETA
#   --root IMAGE        vbmeta, verify: include IMAGE's hashtree descriptor
#   --key PEM           hashtree: sign the footer (default: unsigned)
#   --name NAME --size BYTES
#                       hashtree: partition name (root) and size (image
#                       size plus room for the tree, by default)
#
# A key directory holds root.pem (its public half goes into avb_custom_key)
# and boot.pem (signs the images vbmeta_b chains to). verify also accepts
# root.pub.pem and boot.pub.pem instead, so it runs without private keys.
#
# avbtool: the AOSP copy in the work area, pinned by commit and by SHA-256
# (docs/pixel-9-pro-stock-dt.md section 1). Run with python3 -I.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source-path=SCRIPTDIR source=../config.sh
. "$HERE/../config.sh"
need openssl python3 sha256sum cmp date

AVBTOOL_PY=${AVBTOOL_PY:-$XXOS_PIXEL_WORK/tools/aosp/avb/avbtool.py}
# platform/external/avb commit 761178607206f4cb2af79ed9eec52d8cbd814adb
# (2025-03-13), avbtool.py.
AVBTOOL_SHA256=e5a664a38db623da00f080219bc0ee60a640a9dc4a872803616fae4938ac749b
# The rollback index locations stock Android uses on caiman (CP1A.260505.005:
# vbmeta 0, vbmeta_system 1, boot 2, vbmeta_vendor 3, init_boot 4). Ours
# must stay clear of them, so that stock on slot A keeps its own.
STOCK_LOCATIONS="0 1 2 3 4"
# libavb allows 32 locations, but the Titan AVB app stores 8 (AVB_NUM_SLOTS
# in external/nos/host/generic nugget/include/avb.h). That leaves 5, 6, 7.
SECURE_SLOTS=8
DEF_VBMETA_LOCATION=5
# PARTITION:LOCATION for the images vbmeta_b chains to in chain mode.
XXOS_AVB_CHAINS=${XXOS_AVB_CHAINS:-boot:6 vendor_kernel_boot:7}
SLOT_B_PARTS="boot init_boot vendor_boot vendor_kernel_boot dtbo"
# Pixel vbmeta partitions are 64 KiB (assumed from the stock image, 12 KiB
# used; not read from a partition table).
VBMETA_MAX=65536

[ -f "$AVBTOOL_PY" ] || die "no avbtool at $AVBTOOL_PY (fetch platform/external/avb at the pinned commit)"
have=$(sha256sum "$AVBTOOL_PY" | cut -d' ' -f1)
[ "$have" = "$AVBTOOL_SHA256" ] || die "$AVBTOOL_PY is not the pinned avbtool ($have)"

avbtool() {
    python3 -I "$AVBTOOL_PY" "$@"
}
helper() {
    python3 -I "$HERE/avbhelper.py" --avbtool "$AVBTOOL_PY" \
        --avbtool-sha256 "$AVBTOOL_SHA256" "$@"
}

part_size() { # part_size PARTITION: its size on caiman/tokay (config.sh)
    case $1 in
    boot) echo "$BOOT_SIZE" ;;
    init_boot) echo "$INIT_BOOT_SIZE" ;;
    vendor_boot) echo "$VENDOR_BOOT_SIZE" ;;
    vendor_kernel_boot) echo "$VENDOR_KERNEL_BOOT_SIZE" ;;
    dtbo) echo "$DTBO_SIZE" ;;
    *) die "unknown partition $1" ;;
    esac
}

chain_loc() { # chain_loc PARTITION: its chain location, or nothing
    for _c in $XXOS_AVB_CHAINS; do
        [ "${_c%%:*}" != "$1" ] || echo "${_c#*:}"
    done
}

rollback_value() { # rollback_value N|YYYY-MM-DD: the index as a number
    case $1 in
    *[!0-9]*)
        echo "$1" | grep -qE '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' ||
            die "rollback index '$1': a number or YYYY-MM-DD"
        date -u -d "$1 00:00:00" +%s
        ;;
    '') die "empty rollback index" ;;
    *) echo "$1" ;;
    esac
}

check_location() { # check_location L: ours, in range, not stock's
    case $1 in
    '' | *[!0-9]*) die "rollback index location '$1' is not a number" ;;
    esac
    [ "$1" -lt "$SECURE_SLOTS" ] || die "rollback index location $1: the secure element keeps $SECURE_SLOTS (0-$((SECURE_SLOTS - 1)))"
    for s in $STOCK_LOCATIONS; do
        [ "$1" != "$s" ] || [ "${XXOS_AVB_SHARE_STOCK_LOCATION:-}" = yes ] ||
            die "rollback index location $1 is stock Android's (it uses $STOCK_LOCATIONS); see docs/verified-boot-plan.md"
    done
}

# --- Keys ---------------------------------------------------------------------------
pubkey_of() { # pubkey_of DIR NAME: the PEM to verify against (private or public)
    if [ -f "$1/$2.pem" ]; then
        echo "$1/$2.pem"
    elif [ -f "$1/$2.pub.pem" ]; then
        echo "$1/$2.pub.pem"
    else
        die "no $2.pem or $2.pub.pem in $1"
    fi
}

inside_git() { # inside_git DIR: true if DIR is in a git work tree
    git -C "$1" rev-parse --is-inside-work-tree >/dev/null 2>&1
}

key_bits() { # key_bits PEM: modulus size, private or public
    if grep -q 'PUBLIC KEY' "$1"; then
        openssl rsa -pubin -in "$1" -noout -text 2>/dev/null
    else
        openssl rsa -in "$1" -noout -text 2>/dev/null
    fi | sed -n 's/.*Private-Key: (\([0-9]*\) bit.*/\1/p; s/.*Public-Key: (\([0-9]*\) bit.*/\1/p' | head -n1
}

# AOSP publishes its test keys; a phone must never trust one. The stock
# bootloader also has its own test-key rejection ("contains testkey
# signature, rejected", from its strings), whose list is not public.
check_not_test_key() { # check_not_test_key PEM
    _t=$(mktemp -d)
    avbtool extract_public_key --key "$1" --output "$_t/k.bin"
    for _tk in "$(dirname "$AVBTOOL_PY")"/test/data/testkey_*.pem; do
        [ -f "$_tk" ] || continue
        avbtool extract_public_key --key "$_tk" --output "$_t/tk.bin" 2>/dev/null || continue
        if cmp -s "$_t/k.bin" "$_t/tk.bin"; then
            rm -rf "$_t"
            die "$1 is the public AOSP test key $(basename "$_tk")"
        fi
    done
    rm -rf "$_t"
}

check_key() { # check_key PEM: RSA-4096, not a test key, private files 0600
    [ "$(key_bits "$1")" = 4096 ] || die "$1 is not an RSA-4096 key (the owner-key size is assumed fixed at 4096; see the plan)"
    check_not_test_key "$1"
    if ! grep -q 'PUBLIC KEY' "$1"; then
        _mode=$(stat -c %a "$1")
        case $_mode in
        600 | 400) ;;
        *) die "$1 has mode $_mode; private keys must be 0600 or 0400" ;;
        esac
    fi
}

check_keydir() { # check_keydir DIR [private]: the keys a step needs
    _d=$1
    [ -d "$_d" ] || die "no key directory $_d"
    inside_git "$_d" && die "$_d is inside a git work tree; keys never go into a repository"
    if [ "${2:-}" = private ]; then
        for _k in root boot; do
            [ -f "$_d/$_k.pem" ] || die "no $_d/$_k.pem"
        done
    fi
    _r=$(pubkey_of "$_d" root)
    _b=$(pubkey_of "$_d" boot)
    check_key "$_r"
    check_key "$_b"
    _t=$(mktemp -d)
    avbtool extract_public_key --key "$_r" --output "$_t/r"
    avbtool extract_public_key --key "$_b" --output "$_t/b"
    if cmp -s "$_t/r" "$_t/b"; then
        rm -rf "$_t"
        die "root and boot are the same key; the hierarchy needs two"
    fi
    rm -rf "$_t"
}

fingerprint() { # fingerprint PEM: SHA-256 of the AVB public-key blob
    _t=$(mktemp)
    avbtool extract_public_key --key "$1" --output "$_t"
    sha256sum "$_t" | cut -d' ' -f1
    rm -f "$_t"
}

cmd_test_keys() {
    d=${1:?usage: avb.sh test-keys DIR}
    mkdir -p "$d"
    inside_git "$d" && die "$d is inside a git work tree; test keys stay in the work area"
    for k in root boot; do
        [ ! -e "$d/$k.pem" ] || die "$d/$k.pem exists; not overwriting a key"
    done
    for k in root boot; do
        (umask 077 && openssl genpkey -quiet -algorithm RSA \
            -pkeyopt rsa_keygen_bits:4096 -out "$d/$k.pem")
    done
    cat >"$d/README" <<EOF
THROWAWAY TEST KEYS, generated $(date -u +%Y-%m-%dT%H:%MZ) by avb.sh test-keys.
Never put root.pem's public half into a phone's avb_custom_key.
Never commit them.
EOF
    cmd_keys "$d"
}

cmd_keys() {
    d=${1:?usage: avb.sh keys KEYDIR}
    check_keydir "$d"
    for k in root boot; do
        p=$(pubkey_of "$d" $k)
        echo "$k: $(basename "$p") RSA-$(key_bits "$p") sha256 $(fingerprint "$p")"
    done
    echo "keys OK (root goes into avb_custom_key; boot signs the chained images)"
}

cmd_pkmd() {
    d=${1:?usage: avb.sh pkmd KEYDIR OUT} out=${2:?usage: avb.sh pkmd KEYDIR OUT}
    check_keydir "$d"
    avbtool extract_public_key --key "$(pubkey_of "$d" root)" --output "$out"
    n=$(wc -c <"$out")
    # RSA-4096: 8-byte header, modulus and R^2 mod N of 512 bytes each.
    [ "$n" = 1032 ] || die "$out is $n bytes, not the 1032 of an RSA-4096 key"
    echo "pkmd: $out ($n bytes) sha256 $(sha256sum "$out" | cut -d' ' -f1)"
}

# --- Images -------------------------------------------------------------------------
cmd_sign() {
    imgdir=${1:?usage: avb.sh sign IMGDIR KEYDIR} keydir=${2:?usage: avb.sh sign IMGDIR KEYDIR}
    shift 2
    rb=0
    while [ $# -gt 0 ]; do
        case $1 in
        --rollback) rb=$2 && shift 2 ;;
        *) die "sign: unknown option $1" ;;
        esac
    done
    rb=$(rollback_value "$rb")
    check_keydir "$keydir" private
    for p in $SLOT_B_PARTS; do
        f=$imgdir/$p.img size=$(part_size "$p")
        # A chained image's location counts (libavb takes the chain
        # descriptor's, which must match); the others are hashed into
        # vbmeta_b and their footer's location is only a label.
        loc=$(chain_loc "$p")
        loc=${loc:-$DEF_VBMETA_LOCATION}
        check_location "$loc"
        [ -f "$f" ] || die "no $f"
        avbtool erase_footer --image "$f" 2>/dev/null || true
        [ "$(wc -c <"$f")" -lt "$size" ] || die "$f does not fit $p ($size bytes)"
        set --
        case $p in
        boot | init_boot)
            set -- --prop "com.android.build.$p.os_version:${OS_VERSION%%.*}" \
                --prop "com.android.build.$p.security_patch:$SECURITY_PATCH"
            ;;
        esac
        avbtool add_hash_footer --image "$f" --partition_name "$p" \
            --partition_size "$size" --key "$keydir/boot.pem" \
            --algorithm SHA256_RSA4096 --rollback_index "$rb" \
            --rollback_index_location "$loc" "$@"
        [ "$(wc -c <"$f")" -le "$size" ] || die "$f is over $p ($size bytes)"
        echo "signed $p: rollback $rb, location $loc"
    done
}

cmd_vbmeta() {
    imgdir=${1:?usage: avb.sh vbmeta IMGDIR KEYDIR} keydir=${2:?usage: avb.sh vbmeta IMGDIR KEYDIR}
    shift 2
    rb=0 loc=$DEF_VBMETA_LOCATION mode=chain
    stock='' stock_parts='' root=''
    while [ $# -gt 0 ]; do
        case $1 in
        --rollback) rb=$2 && shift 2 ;;
        --location) loc=$2 && shift 2 ;;
        --mode) mode=$2 && shift 2 ;;
        --stock) stock=$2 && shift 2 ;;
        --stock-parts) stock_parts=$2 && shift 2 ;;
        --root) root=$2 && shift 2 ;;
        *) die "vbmeta: unknown option $1" ;;
        esac
    done
    rb=$(rollback_value "$rb")
    stock_parts=$(echo "$stock_parts" | tr ',' ' ')
    check_location "$loc"
    check_keydir "$keydir" private
    [ -z "$stock" ] || [ -n "$stock_parts" ] || die "--stock needs --stock-parts"
    [ -n "$stock" ] || [ -z "$stock_parts" ] || die "--stock-parts needs --stock"
    for p in $stock_parts; do
        for q in $SLOT_B_PARTS; do
            [ "$p" != "$q" ] || die "$p is ours; only firmware we never build comes from stock"
        done
    done
    work=$imgdir/avb
    mkdir -p "$work"
    rm -f "$imgdir/vbmeta.img"
    set --
    case $mode in
    chain | hash) ;;
    *) die "vbmeta: --mode chain or hash" ;;
    esac
    avbtool extract_public_key --key "$keydir/boot.pem" --output "$work/boot-key.bin"
    used=$loc
    for p in $SLOT_B_PARTS; do
        cl=$(chain_loc "$p")
        if [ "$mode" = chain ] && [ -n "$cl" ]; then
            check_location "$cl"
            case " $used " in
            *" $cl "*) die "location $cl is used twice (XXOS_AVB_CHAINS, --location)" ;;
            esac
            used="$used $cl"
            set -- "$@" --chain_partition "$p:$cl:$work/boot-key.bin"
        else
            [ -f "$imgdir/$p.img" ] || die "no $imgdir/$p.img"
            set -- "$@" --include_descriptors_from_image "$imgdir/$p.img"
        fi
    done
    if [ -n "$stock" ]; then
        # shellcheck disable=SC2086 # one word per partition
        helper stock-descs "$stock" "$work/stock-descs.img" $stock_parts
        set -- "$@" --include_descriptors_from_image "$work/stock-descs.img"
    fi
    if [ -n "$root" ]; then
        set -- "$@" --include_descriptors_from_image "$root"
    fi
    # Flags stay 0: a locked bootloader must verify everything (never
    # --set_hashtree_disabled_flag or the verification-disabled flag).
    avbtool make_vbmeta_image --output "$imgdir/vbmeta.img" \
        --key "$keydir/root.pem" --algorithm SHA256_RSA4096 \
        --rollback_index "$rb" --rollback_index_location "$loc" \
        --padding_size 4096 "$@"
    n=$(wc -c <"$imgdir/vbmeta.img")
    [ "$n" -le "$VBMETA_MAX" ] || die "vbmeta.img is $n bytes, over $VBMETA_MAX"
    echo "vbmeta: $imgdir/vbmeta.img ($n bytes, $mode mode), rollback $rb at location $loc"
}

cmd_hashtree() {
    image=${1:?usage: avb.sh hashtree IMAGE [--key PEM] [--name NAME] [--size BYTES] [--rollback R]}
    shift
    key='' name=root size='' rb=0
    while [ $# -gt 0 ]; do
        case $1 in
        --key) key=$2 && shift 2 ;;
        --name) name=$2 && shift 2 ;;
        --size) size=$2 && shift 2 ;;
        --rollback) rb=$2 && shift 2 ;;
        *) die "hashtree: unknown option $1" ;;
        esac
    done
    rb=$(rollback_value "$rb")
    [ -f "$image" ] || die "no $image"
    avbtool erase_footer --image "$image" 2>/dev/null || true
    set --
    if [ -n "$key" ]; then
        check_key "$key"
        set -- --key "$key" --algorithm SHA256_RSA4096 --rollback_index "$rb"
    fi
    # Without fec(1) on the host there are no error-correction codes; the
    # hashtree alone still catches every changed block.
    command -v fec >/dev/null 2>&1 || set -- "$@" --do_not_generate_fec
    # Without --size the image grows by exactly the tree and the footer
    # (avbtool's partition size 0), which suits a root image in a file.
    [ -z "$size" ] || set -- "$@" --partition_size "$size"
    avbtool add_hashtree_footer --image "$image" --partition_name "$name" \
        --hash_algorithm sha256 "$@"
    helper verity-params "$image" >"$image.verity"
    echo "hashtree: $image; parameters in $image.verity"
    cat "$image.verity"
}

cmd_verify() {
    imgdir=${1:?usage: avb.sh verify IMGDIR KEYDIR [--stock VBMETA] [--root IMAGE]}
    keydir=${2:?usage: avb.sh verify IMGDIR KEYDIR [--stock VBMETA] [--root IMAGE]}
    shift 2
    stock='' root=''
    while [ $# -gt 0 ]; do
        case $1 in
        --stock) stock=$2 && shift 2 ;;
        --root) root=$2 && shift 2 ;;
        *) die "verify: unknown option $1" ;;
        esac
    done
    check_keydir "$keydir"
    rkey=$(pubkey_of "$keydir" root)
    bkey=$(pubkey_of "$keydir" boot)
    for p in $SLOT_B_PARTS; do
        avbtool verify_image --image "$imgdir/$p.img" --key "$bkey"
    done
    vb=$imgdir/vbmeta.img
    [ -f "$vb" ] || die "no $vb; run avb.sh vbmeta"
    # A staging directory with every image vbmeta_b names, under the names
    # avbtool looks for (<partition>.img next to the vbmeta image).
    stage=$(mktemp -d)
    trap 'rm -rf "$stage"' EXIT
    for p in $SLOT_B_PARTS; do
        ln -s "$(cd "$imgdir" && pwd)/$p.img" "$stage/$p.img"
    done
    if [ -n "$root" ]; then
        rname=$(sed -n 's/^VERITY_PARTITION=//p' "$root.verity" 2>/dev/null || true)
        [ -n "$rname" ] || rname=$(helper verity-params "$root" | sed -n 's/^VERITY_PARTITION=//p')
        ln -s "$(cd "$(dirname "$root")" && pwd)/$(basename "$root")" "$stage/$rname.img"
    fi
    cp "$vb" "$stage/vbmeta.img"
    set --
    [ -z "$stock" ] || set -- --stock "$stock"
    helper check-vbmeta "$stage/vbmeta.img" "$rkey" "$stage" "$@"
    if [ -z "$stock" ]; then
        # avbtool's own check too. Not with --follow_chain_partitions: it
        # checks chained images against the root key, while ours are
        # signed by the boot key (checked image by image above and by
        # check-vbmeta).
        bk=$stage/boot-key.bin
        avbtool extract_public_key --key "$bkey" --output "$bk"
        set --
        for p in $SLOT_B_PARTS; do
            l=$(helper summary "$vb" | awk -v p="$p" '$1 == "ChainPartition" && $2 == p {
                sub("location=", "", $3); print $3 }')
            [ -z "$l" ] || set -- "$@" --expected_chain_partition "$p:$l:$bk"
        done
        avbtool verify_image --image "$stage/vbmeta.img" --key "$rkey" "$@"
    fi
    avbtool calculate_vbmeta_digest --image "$stage/vbmeta.img" \
        --hash_algorithm sha256 --output "$imgdir/avb/vbmeta.digest.sha256"
    echo "androidboot.vbmeta.digest to expect: $(cat "$imgdir/avb/vbmeta.digest.sha256")"
    echo "root key sha256 (avb_custom_key blob): $(fingerprint "$rkey")"
    echo "verify: all images verify against $keydir"
}

cmd=${1:-}
[ $# -gt 0 ] && shift
case $cmd in
test-keys) cmd_test_keys "$@" ;;
keys) cmd_keys "$@" ;;
pkmd) cmd_pkmd "$@" ;;
sign) cmd_sign "$@" ;;
vbmeta) cmd_vbmeta "$@" ;;
hashtree) cmd_hashtree "$@" ;;
verify) cmd_verify "$@" ;;
*) die "usage: avb.sh test-keys|keys|pkmd|sign|vbmeta|hashtree|verify ... (see the head of $0)" ;;
esac
