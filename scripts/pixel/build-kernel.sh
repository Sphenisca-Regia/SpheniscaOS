#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Build a kernel for the Pixel 9 Pro (caiman) or Pixel 9 (tokay, with
# XXOS_DEVICE=tokay) bring-up from a tree fetched by fetch-kernel.sh, with
# xxos-debian.config applied (and xxos-mainline.config on mainline), and
# check the result.
#
#   build-kernel.sh grapheneos|aosp   Kleaf (Bazel) build of the caimito
#                                     kernel: GKI built from source, Pixel
#                                     modules, dtb, dtbo, vendor_kernel_boot
#   build-kernel.sh mainline          make build: Image.gz, our device tree
#                                     (scripts/pixel/dts/) with the boot
#                                     profile's command line, modules
#   build-kernel.sh mainline ramboot  after make-initramfs.sh: relink the
#                                     same build with our device tree and
#                                     the initramfs built in, for `fastboot
#                                     boot` (Image-ramboot.gz)
#
# On mainline it first applies scripts/pixel/kernel-patches/ (MAINLINE_PATCHES)
# and copies scripts/pixel/dts/ into the tree. The boot profile
# (XXOS_BOOT_PROFILE, XXOS_CONSOLE, XXOS_ROOT, XXOS_PANEL, ...; config.sh) is
# compiled into the device tree, so rebuild after changing it.
#
# Output: $XXOS_PIXEL_WORK/out/<device>/<track>/. Never touches a phone.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source-path=SCRIPTDIR source=config.sh
. "$HERE/config.sh"

track=${1:-grapheneos}
stage=${2:-}
src=${XXOS_KERNEL_SRC:-$XXOS_PIXEL_WORK/src/$track}
out=$(build_out "$track")
fragment=$HERE/xxos-debian.config
mainline_fragment=$HERE/xxos-mainline.config
hardening_fragment=$HERE/xxos-hardening.config
[ -d "$src" ] || die "no source at $src; run fetch-kernel.sh $track first"
mkdir -p "$out"

# Every CONFIG_X=y line of the fragment must be =y in the built config, and
# every "is not set" line must not be =y.
check_config() { # check_config CONFIG [FRAGMENT], default xxos-debian.config
    cfg=$1 frag=${2:-$fragment} bad=0
    grep -E '^CONFIG_[A-Z0-9_]+=y$' "$frag" | while read -r line; do
        grep -qx "$line" "$cfg" && continue
        # The watchdog and friends must be running before any module loads.
        if grep -qx "${line%=y}=m" "$cfg"; then
            echo "built as a module, must be built in: $line" >&2
        else
            echo "missing: $line" >&2
        fi
        exit 1
    done || bad=1
    grep -E '^# CONFIG_[A-Z0-9_]+ is not set$' "$frag" |
        sed 's/^# \(CONFIG_[A-Z0-9_]*\) is not set$/\1/' | while read -r sym; do
        ! grep -qx "$sym=y" "$cfg" || { echo "still set: $sym" >&2; exit 1; }
    done || bad=1
    [ "$bad" = 0 ] || die "$cfg does not carry $(basename "$frag")"
    echo "config check passed: $cfg ($(basename "$frag"))"
}

build_downstream() {
    need python3
    dev=$src/private/devices/google/caimito
    [ -f "$dev/BUILD.bazel" ] || die "no caimito device directory in $src"
    # Kleaf takes a fragment from the command line only as an exported
    # source-tree target. Copy it next to the caimito build and export it.
    cp "$fragment" "$dev/xxos_debian_defconfig"
    grep -q 'xxos_debian_defconfig' "$dev/BUILD.bazel" ||
        printf '\nexports_files(["xxos_debian_defconfig"])\n' >>"$dev/BUILD.bazel"

    # GrapheneOS's tree is one git repository, not a repo checkout; Kleaf
    # finds its project list through this variable.
    if [ -f "$src/aosp_manifest.xml" ]; then
        KLEAF_REPO_MANIFEST=aosp_manifest.xml
        export KLEAF_REPO_MANIFEST
    fi
    cd "$src"
    # The device bazelrc defaults to a downloaded, signed GKI. The core
    # kernel needs our options, so build it from source instead; the
    # prebuilt fips140.ko is signed for Google's GKI and cannot load.
    tools/bazel run \
        --config=stamp \
        --config=caimito \
        --kernel_package=@//aosp \
        --use_prebuilt_gki=false \
        --use_signed_prebuilts=false \
        --download_prebuilt_gki_fips140=false \
        --defconfig_fragment=//private/devices/google/caimito:xxos_debian_defconfig \
        //private/devices/google/caimito:zumapro_caimito_dist

    dist=$src/out/caimito/dist
    [ -d "$dist" ] || die "no dist directory at $dist"
    rm -rf "$out/dist"
    cp -a "$dist" "$out/dist"
    # The core kernel's own config, read out of the image (IKCONFIG=y),
    # is the one that matters for devtmpfs and friends.
    sh "$src/aosp/scripts/extract-ikconfig" "$out/dist/Image" >"$out/gki.config"
    check_config "$out/gki.config"
    [ -f "$out/dist/.config" ] && check_config "$out/dist/.config"
    for f in Image.lz4 dtb.img dtbo.img vendor_kernel_boot.img; do
        [ -f "$out/dist/$f" ] || echo "warning: $f not in dist" >&2
    done
}

# Apply our kernel patches once; a patch that reverses cleanly is in already.
apply_patches() {
    need git
    for p in $MAINLINE_PATCHES; do
        file=$HERE/kernel-patches/$p
        [ -f "$file" ] || die "no kernel patch $file"
        if git -C "$src" apply --check -R "$file" 2>/dev/null; then
            echo "kernel patch already applied: $p"
        else
            git -C "$src" apply "$file" || die "kernel patch does not apply: $p"
            echo "kernel patch applied: $p"
        fi
    done
}

# Copy our device trees in, list them in the dts Makefile with overlay
# symbols (-@: the bootloader merges the dtbo and dpm overlays into them) and
# write the profile's command line where they include it.
install_dts() {
    dts=$src/$MAINLINE_DTS_DIR
    [ -f "$dts/zumapro-$DEVICE.dts" ] || die "no zumapro-$DEVICE.dts in $dts"
    cp "$HERE"/dts/*.dts "$HERE"/dts/*.dtsi "$dts/"
    bootargs=$(xxos_bootargs)
    case $bootargs in
    *'"'* | *\\*) die "the command line may not contain quotes or backslashes" ;;
    esac
    {
        echo "/* Generated by scripts/pixel/build-kernel.sh; do not edit. */"
        echo "#define XXOS_BOOTARGS \"$bootargs\""
        [ "$XXOS_PANEL" = decon ] && echo "#define XXOS_PANEL_DECON"
        true
    } >"$dts/xxos-bootargs.h.new"
    # Only touch the header when it changes, so make does not rebuild for
    # nothing.
    if cmp -s "$dts/xxos-bootargs.h.new" "$dts/xxos-bootargs.h"; then
        rm -f "$dts/xxos-bootargs.h.new"
    else
        command mv -f "$dts/xxos-bootargs.h.new" "$dts/xxos-bootargs.h"
    fi
    if ! grep -q '^# xx-os device trees' "$dts/Makefile"; then
        {
            echo
            echo "# xx-os device trees (scripts/pixel/build-kernel.sh)"
            for d in caiman tokay; do
                echo "dtb-\$(CONFIG_ARCH_EXYNOS) += xxos-zumapro-$d.dtb"
                echo "DTC_FLAGS_xxos-zumapro-$d := -@"
            done
        } >>"$dts/Makefile"
    fi
    echo "device tree command line ($XXOS_BOOT_PROFILE): $bootargs"
}

build_mainline() {
    need make clang ld.lld cmp
    bld=$out/build
    mk() { make -C "$src" O="$bld" ARCH=arm64 LLVM=1 -j"$(nproc)" "$@"; }
    apply_patches
    install_dts
    # The RAM-boot kernel is the same build plus a third fragment: relinked
    # in the same directory it keeps the module signing key, so the modules
    # of the first build load into it.
    frags="$fragment $mainline_fragment"
    [ "$XXOS_HARDENING" = 1 ] && frags="$frags $hardening_fragment"
    if [ "$stage" = ramboot ]; then
        cpio=${XXOS_RAMBOOT_CPIO:-$out/initramfs.cpio}
        if [ -z "${XXOS_RAMBOOT_CPIO:-}" ]; then
            need lz4
            [ -f "$out/initramfs.cpio.lz4" ] || die "no $out/initramfs.cpio.lz4; run make-initramfs.sh mainline"
            lz4 -dc "$out/initramfs.cpio.lz4" >"$cpio"
        fi
        [ -f "$cpio" ] || die "no initramfs archive $cpio"
        ramboot_fragment=$out/xxos-ramboot.config
        {
            echo "CONFIG_BUILTIN_DTB=y"
            echo "CONFIG_BUILTIN_DTB_NAME=\"${MAINLINE_DTB%.dtb}\""
            echo "CONFIG_BLK_DEV_INITRD=y"
            echo "CONFIG_INITRAMFS_SOURCE=\"$cpio\""
            # Image.gz compresses the whole image already.
            echo "CONFIG_INITRAMFS_COMPRESSION_NONE=y"
        } >"$ramboot_fragment"
        frags="$frags $ramboot_fragment"
    fi
    mk "$MAINLINE_DEFCONFIG"
    # shellcheck disable=SC2086 # the fragment list is split on purpose
    "$src/scripts/kconfig/merge_config.sh" -m -O "$bld" "$bld/.config" $frags
    mk olddefconfig
    check_config "$bld/.config"
    check_config "$bld/.config" "$mainline_fragment"
    [ "$XXOS_HARDENING" = 1 ] && check_config "$bld/.config" "$hardening_fragment"
    dtb=$(basename "$MAINLINE_DTB")
    if [ "$stage" = ramboot ]; then
        check_config "$bld/.config" "$ramboot_fragment"
        grep -qx "CONFIG_BUILTIN_DTB_NAME=\"${MAINLINE_DTB%.dtb}\"" "$bld/.config" ||
            die "BUILTIN_DTB_NAME did not stick; is the kernel patch applied?"
        grep -qx "CONFIG_INITRAMFS_SOURCE=\"$cpio\"" "$bld/.config" ||
            die "INITRAMFS_SOURCE did not stick"
        mk Image.gz
        cp "$bld/arch/arm64/boot/Image.gz" "$out/Image-ramboot.gz"
        cp "$bld/.config" "$out/kernel-ramboot.config"
        {
            echo "profile=$XXOS_BOOT_PROFILE"
            echo "panel=$XXOS_PANEL"
            echo "bootargs=$(xxos_bootargs)"
            echo "dtb=$MAINLINE_DTB"
            echo "dtb_sha256=$(sha256sum <"$bld/arch/arm64/boot/dts/$MAINLINE_DTB" | cut -d' ' -f1)"
            echo "initramfs_sha256=$(sha256sum <"$cpio" | cut -d' ' -f1)"
        } >"$out/ramboot.info"
        cp "$bld/arch/arm64/boot/dts/$MAINLINE_DTB" "$out/ramboot-$dtb"
        return
    fi
    mk Image.gz dtbs modules
    rm -rf "$out/modules"
    mk modules_install INSTALL_MOD_PATH="$out/modules" INSTALL_MOD_STRIP=1
    cp "$bld/arch/arm64/boot/Image.gz" "$out/Image.gz"
    cp "$bld/arch/arm64/boot/dts/$MAINLINE_DTB" "$out/$dtb"
    # The unmodified mainline board tree, to compare against.
    cp "$bld/arch/arm64/boot/dts/exynos/google/zumapro-$DEVICE.dtb" "$out/"
    cp "$bld/.config" "$out/kernel.config"
    {
        echo "profile=$XXOS_BOOT_PROFILE"
        echo "panel=$XXOS_PANEL"
        echo "hardening=$XXOS_HARDENING"
        echo "bootargs=$(xxos_bootargs)"
        echo "dtb=$MAINLINE_DTB"
    } >"$out/build.info"
}

case $track in
grapheneos | aosp) build_downstream ;;
mainline) build_mainline ;;
*) die "unknown track '$track' (grapheneos, aosp or mainline)" ;;
esac

echo "kernel ready: $out"
