#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Pack the images for the Pixel 9 Pro (caiman; XXOS_DEVICE=tokay for the
# Pixel 9) and write FLASH-PLAN.txt, the fastboot steps an owner may take
# with them. It only writes files: nothing here talks to a phone. Every step
# of the plan is the owner's decision at the bench (docs/pixel-9-bringup.md
# section 7 and the brick-risk register there).
#
#   make-boot-images.sh mainline         both paths below
#   make-boot-images.sh grapheneos|aosp  slot-B layout with Google's DTB
#
# Two ways to boot, both on the inactive slot B only (slot A keeps the
# stock system; there is no option for slot A):
#
#   ramboot/boot.img  RAM boot (mainline): Image-ramboot.gz from
#       `build-kernel.sh mainline ramboot`, which carries our device tree and
#       the initramfs, so `fastboot boot` needs nothing from the phone's own
#       partitions. Writes nothing to the phone.
#   slot-b/*.img      ABL-native slot-B layout: boot (kernel), init_boot
#       (empty ramdisk), vendor_boot (empty ramdisk fragment),
#       vendor_kernel_boot (our DTB and the initramfs; Google's bootloader
#       reads the base DTB from here) and dtbo (one entry with the board's
#       id/rev, so the bootloader finds a match).
#
# The kernel command line is in the device tree (/chosen/bootargs), built
# from the boot profile (config.sh); this script refuses a kernel built for
# another profile. Images carry AVB hash footers signed by a local
# development key (doc section 3.2) and are checked against their
# partition sizes.
#
# Output: $XXOS_PIXEL_WORK/out/<device>/<track>/images (see build_out in
# config.sh). Nothing is flashed.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source-path=SCRIPTDIR source=config.sh
. "$HERE/config.sh"
need avbtool openssl dtc cpio lz4 gzip sha256sum python3

track=${1:-mainline}
# Linux lives on slot B and nowhere else (brick-risk register N5).
case ${LINUX_SLOT:-b} in
b) ;;
*) die "Linux goes on slot b only; slot a keeps the stock system" ;;
esac
out=$(build_out "$track")
img=$out/images
rm -rf "$img"
mkdir -p "$img/slot-b"

# mkbootimg: the host's, else the copy in tools/aosp or a downstream tree.
# Not "python3 -I": isolated mode leaves the script's own directory off
# sys.path, and AOSP's mkbootimg.py imports its gki package from there.
# -E -s still ignore PYTHON* variables and the user's site-packages.
MKBOOTIMG=${MKBOOTIMG:-$(command -v mkbootimg || true)}
for f in "$XXOS_PIXEL_WORK/tools/aosp/mkbootimg/mkbootimg.py" \
    "$XXOS_PIXEL_WORK/src/grapheneos/tools/mkbootimg/mkbootimg.py" \
    "$XXOS_PIXEL_WORK/src/aosp/tools/mkbootimg/mkbootimg.py"; do
    [ -n "$MKBOOTIMG" ] && break
    [ -f "$f" ] && MKBOOTIMG="python3 -E -s $f"
done
[ -n "$MKBOOTIMG" ] || die "no mkbootimg (android-tools, or fetch tools/aosp/mkbootimg)"
MKDTBOIMG=${MKDTBOIMG:-$XXOS_PIXEL_WORK/tools/aosp/libufdt/utils/src/mkdtboimg.py}

mkboot() { # mkbootimg with the shared arguments
    # shellcheck disable=SC2086 # MKBOOTIMG may be "python3 -E -s path"
    $MKBOOTIMG --header_version 4 "$@"
}

# Google's boot.img carries an LZ4 legacy-frame kernel (the magic of the
# stock caiman kernel, docs/pixel-9-pro-stock-dt.md section 2); repack ours
# the same way.
kernel_lz4() { # kernel_lz4 IMAGE.gz OUT
    gzip -dc "$1" | lz4 -l -12 -q - "$2"
}

# An empty initramfs (one directory, so the archive is not zero bytes) for
# init_boot and the vendor_boot fragment: the real one is in
# vendor_kernel_boot, which the kernel unpacks after these.
empty=$img/empty.cpio.lz4
mkdir -p "$img/empty.d/xxos"
(cd "$img/empty.d" && find . | cpio -o -H newc -R 0:0 --quiet) | lz4 -l -9 -q >"$empty"
rm -rf "$img/empty.d"

# --- Track inputs ---------------------------------------------------------------
case $track in
mainline)
    dtb=$out/$(basename "$MAINLINE_DTB")
    initramfs=$out/initramfs.cpio.lz4
    for f in "$out/Image.gz" "$dtb" "$out/build.info"; do
        [ -f "$f" ] || die "missing $f; run build-kernel.sh mainline"
    done
    [ -f "$initramfs" ] || die "no $initramfs; run make-initramfs.sh mainline"
    # The device tree carries the command line of the profile it was built
    # with; refuse to pack one built for another profile.
    want=$(xxos_bootargs)
    have=$(sed -n 's/^bootargs=//p' "$out/build.info")
    [ "$have" = "$want" ] || die "the kernel was built for another boot profile:
  built:   $have
  current: $want
rebuild with build-kernel.sh mainline (same XXOS_* settings as now)"
    kernel_lz4 "$out/Image.gz" "$img/Image.lz4"
    kernel=$img/Image.lz4
    # A one-entry dtbo with the board's id/rev. Its overlay only adds a
    # property at the root and refers to no label, so it applies to any
    # base. The stock table's entries carry board_id/board_rev at their
    # root too (stock DT doc section 4).
    cat >"$img/board.dts" <<EOF
/dts-v1/;
/plugin/;

/ {
	board_id = <$BOARD_ID>;
	board_rev = <$BOARD_REV>;

	fragment@0 {
		target-path = "/";
		__overlay__ {
			xxos,board = "$DEVICE";
		};
	};
};
EOF
    dtc -@ -q -I dts -O dtb -o "$img/board.dtbo" "$img/board.dts"
    [ -f "$MKDTBOIMG" ] || die "no mkdtboimg.py at $MKDTBOIMG (AOSP libufdt, docs/pixel-9-pro-stock-dt.md section 1)"
    python3 -I "$MKDTBOIMG" create "$img/slot-b/dtbo.img" --page_size=4096 \
        --id="$BOARD_ID" --rev="$BOARD_REV" "$img/board.dtbo" >/dev/null
    python3 -I "$MKDTBOIMG" dump "$img/slot-b/dtbo.img" >"$img/dtbo.dump"
    grep -q "id = $(printf '%08x' "$BOARD_ID")" "$img/dtbo.dump" ||
        die "dtbo.img does not carry board id $BOARD_ID (see $img/dtbo.dump)"
    grep -q "rev = $(printf '%08x' "$BOARD_REV")" "$img/dtbo.dump" ||
        die "dtbo.img does not carry board rev $BOARD_REV (see $img/dtbo.dump)"
    # The base device tree and the initramfs. mkbootimg's default load
    # addresses are the stock ones (kernel 0x10008000, ramdisk 0x11000000,
    # tags 0x10000100, dtb 0x11f00000).
    mkboot --pagesize 2048 --dtb "$dtb" \
        --ramdisk_type platform --ramdisk_name xxos \
        --vendor_ramdisk_fragment "$initramfs" \
        --vendor_boot "$img/slot-b/vendor_kernel_boot.img"
    # Empty vendor_boot: on zumapro the bootloader ignores its command line
    # (survey 3.2), so it carries none.
    mkboot --pagesize 2048 \
        --ramdisk_type platform --ramdisk_name xxos-empty \
        --vendor_ramdisk_fragment "$empty" \
        --vendor_boot "$img/slot-b/vendor_boot.img"
    ;;
grapheneos | aosp)
    dist=$out/dist
    kernel=$dist/Image.lz4
    initramfs=$out/initramfs.cpio.lz4
    for f in "$kernel" "$dist/vendor_kernel_boot.img" "$dist/dtbo.img"; do
        [ -f "$f" ] || die "missing $f; run build-kernel.sh $track"
    done
    [ -f "$initramfs" ] || die "no $initramfs; run make-initramfs.sh $track"
    # Google's DTB and first-stage modules come in the dist
    # vendor_kernel_boot and dtbo; our initramfs rides in vendor_boot. The
    # command line is the one in Google's DTB; the vendor_boot one is kept
    # for bootloaders that read it.
    cp "$dist/vendor_kernel_boot.img" "$dist/dtbo.img" "$img/slot-b/"
    mkboot --pagesize 2048 \
        --vendor_cmdline "$(xxos_bootargs) swiotlb=noforce" \
        --ramdisk_type platform --ramdisk_name xxos \
        --vendor_ramdisk_fragment "$initramfs" \
        --vendor_boot "$img/slot-b/vendor_boot.img"
    ;;
*) die "unknown track '$track' (mainline, grapheneos or aosp)" ;;
esac

mkboot --kernel "$kernel" \
    --os_version "$OS_VERSION" --os_patch_level "$OS_PATCH_LEVEL" \
    --output "$img/slot-b/boot.img"
mkboot --ramdisk "$empty" \
    --os_version "$OS_VERSION" --os_patch_level "$OS_PATCH_LEVEL" \
    --output "$img/slot-b/init_boot.img"

# --- RAM boot (mainline) -----------------------------------------------------------
ramboot=
if [ "$track" = mainline ]; then
    if [ -f "$out/Image-ramboot.gz" ] && [ -f "$out/ramboot.info" ]; then
        have=$(sed -n 's/^bootargs=//p' "$out/ramboot.info")
        [ "$have" = "$want" ] || die "Image-ramboot.gz was built for another boot profile:
  built:   $have
  current: $want
rebuild with build-kernel.sh mainline ramboot"
        # The initramfs built in must be the current one.
        built=$(sed -n 's/^initramfs_sha256=//p' "$out/ramboot.info")
        now=$(lz4 -dc "$initramfs" | sha256sum | cut -d' ' -f1)
        [ "$built" = "$now" ] || die "Image-ramboot.gz carries an older initramfs; rebuild with build-kernel.sh mainline ramboot"
        mkdir -p "$img/ramboot"
        kernel_lz4 "$out/Image-ramboot.gz" "$img/Image-ramboot.lz4"
        mkboot --kernel "$img/Image-ramboot.lz4" \
            --os_version "$OS_VERSION" --os_patch_level "$OS_PATCH_LEVEL" \
            --output "$img/ramboot/boot.img"
        ramboot=$img/ramboot/boot.img
    else
        echo "note: no Image-ramboot.gz; run build-kernel.sh mainline ramboot for the RAM-boot image" >&2
    fi
fi

# --- AVB hash footers with a local development key ---------------------------------
# A Pixel 9a refused unfooted images and booted footed ones (doc 3.2). The
# key is generated here and stays in the work area; an unlocked bootloader
# does not check whose it is.
key=$XXOS_PIXEL_WORK/keys/avb-dev-rsa2048.pem
if [ ! -f "$key" ]; then
    mkdir -p "$(dirname "$key")"
    (umask 077 && openssl genrsa -out "$key" 2048 2>/dev/null)
fi
# Stock's AVB values, never higher (risk register N2, N6): the footers of
# our slot-B images carry the rollback index stock's image of the same
# partition carries (config.sh), and boot_props below stock's SPL. Equal
# values are the default; lower ones are allowed, higher ones refused.
avb_stock_check() {
    case $BOOT_ROLLBACK_INDEX in
    '' | *[!0-9]*) die "BOOT_ROLLBACK_INDEX '$BOOT_ROLLBACK_INDEX' is not a number" ;;
    esac
    [ "$BOOT_ROLLBACK_INDEX" -le "$DEF_BOOT_ROLLBACK_INDEX" ] ||
        die "BOOT_ROLLBACK_INDEX $BOOT_ROLLBACK_INDEX is above stock's $DEF_BOOT_ROLLBACK_INDEX (N2, N6)"
    [ "$(printf '%s\n%s\n' "$SECURITY_PATCH" "$DEF_SECURITY_PATCH" | sort | tail -n 1)" = "$DEF_SECURITY_PATCH" ] ||
        die "SECURITY_PATCH $SECURITY_PATCH is after stock's $DEF_SECURITY_PATCH (N2, N6)"
}
avb_rollback() { # avb_rollback PARTITION: the rollback index for its footer
    case $1 in
    boot | init_boot) echo "$BOOT_ROLLBACK_INDEX" ;;
    *) echo 0 ;;
    esac
}
avb_stock_check
# Slot b's own state, appended to the plan (docs/pixel-9-bringup.md 3.3).
# The same word rules as the plan apply: nothing here may trip its checks.
plan_slot_b_notes() {
    _ok="owner OK at the time"
    echo
    echo "## Before step 4 (P4, read-only): slot b's state"
    echo "fastboot getvar slot-unbootable:b    # P4, $_ok: yes on the owner's 9 Pro (2026-12-05)"
    echo "fastboot getvar slot-successful:b    # P4, $_ok"
    echo "fastboot getvar slot-retry-count:b   # P4, $_ok"
    echo "fastboot getvar version-bootloader   # P4, $_ok: the current slot's only"
    echo "# Slot b is marked unbootable (read before and after the unlock). Step 2"
    echo "# does not need slot b. Writing slot b (step 3) clears its successful"
    echo "# flag; making it the active slot (P7) gives it three tries; every boot"
    echo "# that does not mark itself successful spends one, and after three the"
    echo "# bootloader marks it unbootable again and falls back to the stock slot,"
    echo "# which on a Pixel 9a overwrote the start of userdata. Plan for that."
    echo "# T4: slot b's bootloader version must equal the stock slot's before the"
    echo "# first slot-b boot. getvar reports only the current slot's, so slot b's"
    echo "# is unknown. Equalising means installing the owner's own full OTA, no"
    echo "# older than the anti-rollback counters (N2), until both slots carry the"
    echo "# same bootloader (P9, $_ok). Until then step 4 does not run."
}
fits() { # fits IMAGE PARTITION SIZE: die unless IMAGE fits the partition
    n=$(wc -c <"$1")
    [ "$n" -le "$3" ] || die "$1 is $n bytes, over $2 ($3 bytes)"
}
footer() { # footer IMAGE PARTITION SIZE [extra avbtool args]
    f=$1 part=$2 size=$3
    shift 3
    avbtool erase_footer --image "$f" 2>/dev/null || true
    # The footer needs room after the image itself.
    [ "$(wc -c <"$f")" -lt "$size" ] || die "$f does not fit $part ($size bytes)"
    avbtool add_hash_footer --image "$f" --partition_name "$part" \
        --partition_size "$size" --key "$key" --algorithm SHA256_RSA2048 \
        --rollback_index "$(avb_rollback "$part")" "$@"
    fits "$f" "$part" "$size"
}
boot_props="--prop com.android.build.boot.os_version:${OS_VERSION%%.*}
    --prop com.android.build.boot.security_patch:$SECURITY_PATCH"

# The RAM-boot image is sent whole, so it is footed to its own size, not
# padded to the partition. Its payload is bounded: on a Pixel 8a a ~155 MB
# `fastboot boot` hung the bootloader and ~77 MB worked (reported by
# macos-pixel8a, not measured on a G4).
if [ -n "$ramboot" ]; then
    fits "$ramboot" boot "$BOOT_SIZE"
    # shellcheck disable=SC2086 # boot_props split on purpose (no spaces inside)
    avbtool add_hash_footer --image "$ramboot" --partition_name boot \
        --dynamic_partition_size --key "$key" --algorithm SHA256_RSA2048 \
        --rollback_index "$(avb_rollback boot)" $boot_props
    n=$(wc -c <"$ramboot")
    echo "RAM-boot image: $((n / 1024)) KiB (limit $((RAMBOOT_WARN_SIZE / 1048576)) MiB)"
    [ "$n" -le "$RAMBOOT_WARN_SIZE" ] ||
        die "the RAM-boot image is over $((RAMBOOT_WARN_SIZE / 1048576)) MiB; slim the initramfs"
fi

s=$img/slot-b
# shellcheck disable=SC2086 # boot_props split on purpose (no spaces inside)
footer "$s/boot.img" boot "$BOOT_SIZE" $boot_props
footer "$s/init_boot.img" init_boot "$INIT_BOOT_SIZE" \
    --prop "com.android.build.init_boot.os_version:${OS_VERSION%%.*}" \
    --prop "com.android.build.init_boot.security_patch:$SECURITY_PATCH"
footer "$s/vendor_boot.img" vendor_boot "$VENDOR_BOOT_SIZE"
footer "$s/vendor_kernel_boot.img" vendor_kernel_boot "$VENDOR_KERNEL_BOOT_SIZE"
footer "$s/dtbo.img" dtbo "$DTBO_SIZE"

# --- The plan, as text -------------------------------------------------------------
# Words the plan must never contain are kept out of this text too, so the
# check at the end can be strict.
plan=$img/FLASH-PLAN.txt
ok="owner OK at the time"
{
    echo "# xx-os $DEVICE_NAME ($DEVICE), track $track. Linux on slot b only."
    echo "# Generated $(date -u +%Y-%m-%dT%H:%MZ); profile $XXOS_BOOT_PROFILE, panel $XXOS_PANEL."
    echo "# Nothing here runs by itself. Each step is tagged with its brick-risk"
    echo "# id (docs/pixel-9-bringup.md, risk register) and needs the owner's OK"
    echo "# at the time, every time. Slot b partitions only; nothing is wiped;"
    echo "# the other slot keeps $FALLBACK_OS."
    echo "# Phone in bootloader fastboot (Power + Volume Down), not fastbootd."
    echo
    echo "## Step 1 (P4, read-only)"
    echo "fastboot getvar product            # P4, $ok: must say $DEVICE (N8)"
    echo "fastboot getvar unlocked           # P4, $ok: must say yes"
    echo "fastboot getvar current-slot       # P4, $ok: must not be b"
    echo
    echo "## Step 2 (P3, writes nothing): RAM boot"
    if [ -n "$ramboot" ]; then
        echo "fastboot boot $ramboot   # P3, $ok"
        echo "# Back to fastboot: hold Power for 30 s, or Volume Down + Power ~20 s."
    else
        echo "# (no RAM-boot image in this build: build-kernel.sh mainline ramboot)"
    fi
    echo
    echo "## Step 3 (P6): write slot b"
    for p in boot init_boot vendor_boot vendor_kernel_boot dtbo; do
        echo "fastboot flash ${p}_b $s/$p.img   # P6, $ok"
    done
    echo
    echo "## Step 4 (P7): boot slot b"
    echo "# Making slot b the active slot is its own decision (P7, $ok)."
    echo "# It is not written out here: follow docs/pixel-9-bringup.md section 7."
    echo "fastboot reboot   # P7, $ok: only after that switch"
    echo
    echo "## Way back"
    echo "# Power + Volume Down into fastboot, make the stock slot active again"
    echo "# (P7, $ok, doc section 7), reboot."
} >"$plan"
plan_slot_b_notes >>"$plan"

# The plan's own rules: no wiping, nothing outside slot b, no verification
# metadata, no slot switch spelled out, and every command tagged.
for pat in 'erase' 'format' '_a([^a-z0-9]|$)' 'vbmeta' 'set.active' 'flashing' 'oem '; do
    ! grep -niE "$pat" "$plan" || die "FLASH-PLAN.txt matches forbidden '$pat'"
done
bad=$(grep -E '^fastboot ' "$plan" | grep -vE "# P[0-9]+, $ok" || true)
[ -z "$bad" ] || die "untagged steps in FLASH-PLAN.txt: $bad"
bad=$(grep -E '^fastboot flash ' "$plan" | awk '
    $3 !~ /^(boot|init_boot|vendor_boot|vendor_kernel_boot|dtbo)_b$/ { print $3 }')
[ -z "$bad" ] || die "plan writes partitions outside the slot-b set: $bad"

(cd "$img" && find . -name '*.img' -type f | sort | xargs sha256sum) >"$img/SHA256SUMS"
rm -f "$empty"
find "$img" -name '*.img' -type f -exec ls -l {} + | awk '{ print $5, $NF }'
echo "plan: $plan (nothing was flashed)"
