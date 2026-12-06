#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Build the bring-up initramfs (busybox, modetest, evtest, the xx-os init)
# from signed Debian arm64 packages. No package scripts run and no emulator
# is needed: packages are verified against the archive's signed index and
# unpacked.
#
#   make-initramfs.sh grapheneos|aosp|mainline
#
# Optional environment:
#   XXOS_DISTRO      debian (default): the packages below from the Debian
#                    archive; alarm: from the locked Arch Linux ARM snapshot
#                    (scripts/alarm/initramfs-packages.sh, docs/alarm-base.md)
#   EXTRA_PACKAGES   more packages to unpack (space separated)
#   FIRMWARE_DIR     a local copy of the phone's /vendor/firmware ...
#   FIRMWARE_FILES   ... and what to take from it, space separated. Each
#                    entry is GLOB (copied to /lib/firmware/) or FILE:PATH
#                    (copied to /lib/firmware/PATH). The phone's firmware
#                    is Google's: it stays in the work area, never in git.
#
# On mainline the Mali CSF firmware Panthor requests ($MALI_CSF_FW_PATH) is
# added for you. By default (MALI_CSF_FW_SRC=linux-firmware, config.sh) it
# is fetched from linux-firmware at a pinned commit into the work area and
# checked against its recorded SHA-256; any other MALI_CSF_FW_SRC is a file
# name in FIRMWARE_DIR, as before.
#
# Output: $XXOS_PIXEL_WORK/out/<device>/<track>/initramfs.cpio.lz4
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source-path=SCRIPTDIR source=config.sh
. "$HERE/config.sh"
need curl gpgv xz sha256sum cpio lz4 readelf awk

# A .deb's files, unpacked into DIR. bsdtar reads the ar archive directly;
# without it dpkg-deb does the same job.
unpack_deb() { # unpack_deb DEB DIR
    if command -v bsdtar >/dev/null 2>&1; then
        bsdtar -xOf "$1" 'data.tar.*' | bsdtar -xf - -C "$2"
    else
        need dpkg-deb tar
        dpkg-deb --fsys-tarfile "$1" | tar -xf - -C "$2"
    fi
}
command -v bsdtar >/dev/null 2>&1 || command -v dpkg-deb >/dev/null 2>&1 ||
    die "missing host tool: bsdtar (or dpkg-deb)"

# The Mali CSF firmware from linux-firmware (redistributable, see its
# WHENCE), cached in the work area by commit and checked against the
# SHA-256 config.sh records. Prints the cached file.
fetch_mali_csf() {
    _dir=$XXOS_PIXEL_WORK/firmware/linux-firmware-$LINUX_FIRMWARE_REF
    _f=$_dir/$MALI_CSF_FW_PATH
    if ! echo "$MALI_CSF_FW_SHA256  $_f" | sha256sum -c --quiet - >/dev/null 2>&1; then
        mkdir -p "$(dirname "$_f")"
        curl -fsSL -o "$_f.part" "$LINUX_FIRMWARE_URL/$MALI_CSF_FW_PATH?id=$LINUX_FIRMWARE_REF" ||
            die "could not fetch $MALI_CSF_FW_PATH from linux-firmware"
        echo "$MALI_CSF_FW_SHA256  $_f.part" | sha256sum -c --quiet - ||
            die "$MALI_CSF_FW_PATH: SHA-256 differs from config.sh's MALI_CSF_FW_SHA256"
        mv "$_f.part" "$_f"
    fi
    echo "$_f"
}

track=${1:-grapheneos}
out=$(build_out "$track")
cache=$XXOS_PIXEL_WORK/cache/debian-$DEBIAN_SUITE-arm64
stage=$out/initramfs.d
mkdir -p "$out" "$cache"

if [ "$XXOS_DISTRO" = alarm ]; then
    rm -rf "$stage"
    mkdir -p "$stage/usr/bin" "$stage/usr/sbin" "$stage/usr/lib" "$stage/bin" "$stage/lib"
    sh "$HERE/../alarm/initramfs-packages.sh" "$stage"
else
[ "$XXOS_DISTRO" = debian ] || die "unknown XXOS_DISTRO '$XXOS_DISTRO' (debian or alarm)"
PACKAGES="busybox-static libc6 libdrm2 libdrm-common libdrm-tests evtest ${EXTRA_PACKAGES:-}"

# --- Signed index -----------------------------------------------------------
[ -f "$DEBIAN_KEYRING" ] || die "no Debian keyring at $DEBIAN_KEYRING (install debian-archive-keyring or set DEBIAN_KEYRING)"
dist=$DEBIAN_MIRROR/dists/$DEBIAN_SUITE
curl -fsSL -o "$cache/InRelease" "$dist/InRelease"
gpgv --keyring "$DEBIAN_KEYRING" "$cache/InRelease" 2>"$cache/gpgv.log" ||
    die "InRelease signature check failed (see $cache/gpgv.log)"
want=$(awk '/^SHA256:/ { s = 1; next } /^[A-Za-z]/ { s = 0 }
            s && $3 == "main/binary-arm64/Packages.xz" { print $1 }' "$cache/InRelease")
[ -n "$want" ] || die "Packages.xz not listed in InRelease"
curl -fsSL -o "$cache/Packages.xz" "$dist/main/binary-arm64/Packages.xz"
echo "$want  $cache/Packages.xz" | sha256sum -c --quiet - || die "Packages.xz hash mismatch"
xz -dc "$cache/Packages.xz" >"$cache/Packages"

# --- Packages -----------------------------------------------------------------
rm -rf "$stage"
mkdir -p "$stage/usr/bin" "$stage/usr/sbin" "$stage/usr/lib" "$stage/bin" "$stage/lib"
for pkg in $PACKAGES; do
    # shellcheck disable=SC2046 # two words: path and hash
    set -- $(awk -v p="$pkg" 'BEGIN { RS = ""; FS = "\n" }
        { name = ""; file = ""; sum = ""
          for (i = 1; i <= NF; i++) {
            if ($i ~ /^Package: /) name = substr($i, 10)
            if ($i ~ /^Filename: /) file = substr($i, 11)
            if ($i ~ /^SHA256: /) sum = substr($i, 9) }
          if (name == p) { print file, sum; exit } }' "$cache/Packages")
    [ $# -eq 2 ] || die "package $pkg not in $DEBIAN_SUITE arm64"
    deb=$cache/$(basename "$1")
    [ -f "$deb" ] || curl -fsSL -o "$deb" "$DEBIAN_MIRROR/$1"
    echo "$2  $deb" | sha256sum -c --quiet - || die "$deb hash mismatch"
    tmp=$out/unpack.$pkg
    rm -rf "$tmp" && mkdir -p "$tmp"
    unpack_deb "$deb" "$tmp"
    # Fold everything into /usr (merged-usr), whatever the package used.
    for d in bin sbin lib; do
        if [ -d "$tmp/$d" ] && [ ! -L "$tmp/$d" ]; then
            mkdir -p "$tmp/usr/$d"
            cp -a "$tmp/$d/." "$tmp/usr/$d/"
        fi
    done
    [ -d "$tmp/usr" ] && cp -a "$tmp/usr/." "$stage/usr/"
    [ -d "$tmp/etc" ] && mkdir -p "$stage/etc" && cp -a "$tmp/etc/." "$stage/etc/"
    rm -rf "$tmp"
    echo "unpacked $pkg"
done
rm -rf "$stage/usr/share/doc" "$stage/usr/share/man" "$stage/usr/share/locale" \
    "$stage/usr/share/lintian" "$stage/usr/share/bug"
# libdrm-tests also ships tests for other GPUs, which want their own libdrm
# flavours. Only the generic KMS tools are wanted.
rm -f "$stage"/usr/bin/amdgpu_* "$stage"/usr/bin/etnaviv_* "$stage"/usr/bin/tegra-*
fi

# Real /lib and /bin with links into /usr, so a vendor ramdisk unpacked
# over this one can still add /lib/modules.
ln -sf /usr/lib/ld-linux-aarch64.so.1 "$stage/lib/ld-linux-aarch64.so.1"
ln -sf /usr/lib/aarch64-linux-gnu "$stage/lib/aarch64-linux-gnu"
bb=$stage/usr/bin/busybox
[ -f "$bb" ] || die "busybox-static did not provide usr/bin/busybox"
cp "$bb" "$stage/bin/busybox"
install -m 0755 "$HERE/initramfs/init" "$stage/init"
install -m 0755 "$HERE/initramfs/xxos-probe" "$stage/usr/bin/xxos-probe"
install -m 0755 "$HERE/initramfs/dp-hpd-bridge" "$stage/usr/bin/dp-hpd-bridge"

# --- Modules ------------------------------------------------------------------
case $track in
grapheneos | aosp)
    # First-stage modules ride in our vendor_kernel_boot. The rest (touch,
    # Wi-Fi, GPU, ...) normally live on vendor_dlkm; take them from dist.
    dist=$out/dist
    list=$dist/vendor_dlkm.modules.load
    if [ -f "$list" ]; then
        mkdir -p "$stage/usr/lib/modules/stage2"
        : >"$stage/usr/lib/modules/stage2/modules.load"
        while read -r ko; do
            f=$dist/$(basename "$ko")
            [ -f "$f" ] || { echo "warning: $ko not in dist" >&2; continue; }
            cp "$f" "$stage/usr/lib/modules/stage2/"
            basename "$ko" >>"$stage/usr/lib/modules/stage2/modules.load"
        done <"$list"
    else
        echo "warning: no $list; second-stage modules (touch) left out" >&2
    fi
    ;;
mainline)
    [ -d "$out/modules/lib/modules" ] || die "no mainline modules; run build-kernel.sh mainline"
    mkdir -p "$stage/usr/lib/modules"
    cp -a "$out/modules/lib/modules/." "$stage/usr/lib/modules/"
    find "$stage/usr/lib/modules" -name build -type l -delete
    ;;
*) die "unknown track '$track'" ;;
esac

# --- Firmware (local only) ----------------------------------------------------
# The kernel looks in /lib/firmware (not /usr/lib/firmware), so link it.
mkdir -p "$stage/usr/lib/firmware"
ln -sfn /usr/lib/firmware "$stage/lib/firmware"
fw_files=${FIRMWARE_FILES:-}
if [ "$track" = mainline ]; then
    # Panthor is built in and loads its firmware as it probes, from the
    # initramfs. Without it the GPU stays off; the display does not need it.
    if [ "$MALI_CSF_FW_SRC" = linux-firmware ]; then
        csf=$(fetch_mali_csf)
        mkdir -p "$(dirname "$stage/usr/lib/firmware/$MALI_CSF_FW_PATH")"
        cp "$csf" "$stage/usr/lib/firmware/$MALI_CSF_FW_PATH"
        echo "$MALI_CSF_FW_SHA256  $MALI_CSF_FW_PATH linux-firmware@$LINUX_FIRMWARE_REF" >"$out/firmware.sha256"
        echo "firmware: linux-firmware@$(echo "$LINUX_FIRMWARE_REF" | cut -c1-12) $MALI_CSF_FW_PATH -> /lib/firmware/$MALI_CSF_FW_PATH"
    else
        rm -f "$out/firmware.sha256"
        fw_files="$MALI_CSF_FW_SRC:$MALI_CSF_FW_PATH $fw_files"
        [ -n "${FIRMWARE_DIR:-}" ] ||
            echo "warning: no FIRMWARE_DIR; Panthor will not find $MALI_CSF_FW_PATH (GPU off)" >&2
    fi
fi
if [ -n "${FIRMWARE_DIR:-}" ]; then
    [ -d "$FIRMWARE_DIR" ] || die "FIRMWARE_DIR $FIRMWARE_DIR is not a directory"
    for entry in $fw_files; do
        case $entry in
        *:*) src=${entry%%:*} dest=${entry#*:} ;;
        *) src=$entry dest= ;;
        esac
        n=0
        for f in "$FIRMWARE_DIR"/$src; do
            [ -f "$f" ] || continue
            n=$((n + 1))
            if [ -n "$dest" ]; then
                [ "$n" = 1 ] || die "firmware entry $entry matches more than one file"
                mkdir -p "$(dirname "$stage/usr/lib/firmware/$dest")"
                cp "$f" "$stage/usr/lib/firmware/$dest"
                echo "firmware: $(basename "$f") -> /lib/firmware/$dest"
            else
                cp "$f" "$stage/usr/lib/firmware/"
                echo "firmware: $(basename "$f")"
            fi
        done
        [ "$n" -gt 0 ] || echo "warning: firmware $src not in $FIRMWARE_DIR" >&2
    done
fi

# --- Every binary finds its libraries ------------------------------------------
missing=$(find "$stage/usr/bin" "$stage/usr/sbin" -type f -perm -u+x 2>/dev/null |
    while read -r f; do
        readelf -d "$f" 2>/dev/null | sed -n 's/.*Shared library: \[\(.*\)\]/\1/p'
    done | sort -u | while read -r lib; do
        [ -e "$stage/usr/lib/aarch64-linux-gnu/$lib" ] || [ -e "$stage/usr/lib/$lib" ] ||
            echo "$lib"
    done)
[ -z "$missing" ] || die "libraries missing (add their packages to EXTRA_PACKAGES): $missing"

# Busybox applets the init uses, checked when an arm64 emulator is around.
for q in qemu-aarch64-static qemu-aarch64; do
    command -v "$q" >/dev/null 2>&1 || continue
    applets=$("$q" "$bb" --list)
    for a in blockdev insmod modprobe mdev nc setsid switch_root telnetd udhcpd watchdog timeout; do
        echo "$applets" | grep -qx "$a" || echo "warning: busybox lacks $a" >&2
    done
    break
done

# --- Archive --------------------------------------------------------------------
img=$out/initramfs.cpio.lz4
(cd "$stage" && find . | LC_ALL=C sort | cpio -o -H newc -R 0:0 --quiet) | lz4 -l -9 -q >"$img"
size=$(wc -c <"$img")
echo "initramfs: $img ($((size / 1024)) KiB)"
[ "$size" -lt $((48 * 1024 * 1024)) ] ||
    echo "warning: over 48 MiB; vendor_boot is 64 MiB including the DTB, and a RAM boot wants the whole payload small (make-boot-images.sh)" >&2
