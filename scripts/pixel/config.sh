# SPDX-License-Identifier: MPL-2.0
# shellcheck shell=sh disable=SC2034 # read by the scripts that source it
# Pinned inputs for the Pixel 9 Pro (caiman) bring-up, with the Pixel 9
# (tokay) kept as the alternative. Sourced by the other scripts in this
# directory; see docs/pixel-9-bringup.md for where each value comes from.
# Nothing here talks to a phone.
#
#   XXOS_DEVICE=caiman (default) | tokay

die() {
    echo "error: $*" >&2
    exit 1
}

need() {
    for tool in "$@"; do
        command -v "$tool" >/dev/null 2>&1 || die "missing host tool: $tool"
    done
}

# Work area for sources, builds and images. Outside the repository on purpose:
# kernel trees are tens of GB and images may hold vendor firmware.
XXOS_PIXEL_WORK=${XXOS_PIXEL_WORK:-$HOME/xxos-pixel}

# --- Device -------------------------------------------------------------------
# Board values are the retail (MP) ones from Google's caimito kernel device
# tree: https://android.googlesource.com/kernel/devices/google/caimito,
# branch android-gs-caimito-6.1-android16, commit
# 38a058681d6cefbb95200dc8a5348939773eb9d6 (2025-06-07), files
# dts/zumapro-caiman-mp.dts and dts/zumapro-tokay-mp.dts. The stock caiman
# dtbo.img of CP1A.260505.005 carries both id/rev pairs.
#
# Header defaults: set them to the values of the build on the other slot
# (unpack_bootimg on its init_boot, avbtool info_image on its boot). Unlocked,
# the bootloader does not enforce them, but a 9a refused images without AVB
# footers carrying them (see the doc, section 3.2).
DEVICE=${XXOS_DEVICE:-caiman}
case $DEVICE in
caiman)
    DEVICE_NAME="Pixel 9 Pro"
    BOARD_ID=0x60906
    BOARD_REV=0x10000
    # Google CM4-A0C-00 (panel_gs_cm4), native mode; Android scales to 960x2142.
    PANEL_SIZE=1280x2856
    # The Android build the phone shipped to us with, kept on the other slot.
    FALLBACK_OS="stock Android 16 (CP1A.260505.005)"
    # From the factory image caiman-cp1a.260505.005-factory-28248db3.zip
    # (SHA-256 verified against developers.google.com/android/images,
    # 2026-12-05): init_boot header os_version 16.0.0, os_patch_level
    # 2026-05; boot and init_boot AVB props os_version 16, security_patch
    # 2026-05-05.
    DEF_OS_VERSION=16.0.0
    DEF_OS_PATCH_LEVEL=2026-05
    DEF_SECURITY_PATCH=2026-05-05
    # AVB rollback index of the stock boot and init_boot footers (the SPL
    # date as Unix time, 2026-05-05 00:00 UTC). Stock vendor_boot,
    # vendor_kernel_boot and dtbo carry 0. Never set it higher (N2, N6).
    DEF_BOOT_ROLLBACK_INDEX=1777939200
    ;;
tokay)
    DEVICE_NAME="Pixel 9"
    BOARD_ID=0x60a06
    BOARD_REV=0x10000
    PANEL_SIZE=1080x2424
    FALLBACK_OS="GrapheneOS"
    # Not read from an image; set them from the build on the other slot.
    DEF_OS_VERSION=16.0.0
    DEF_OS_PATCH_LEVEL=2025-09
    DEF_SECURITY_PATCH=2025-09-05
    # Not read from an image either: 0 is never above anything.
    DEF_BOOT_ROLLBACK_INDEX=0
    ;;
*) die "unknown XXOS_DEVICE '$DEVICE' (caiman or tokay)" ;;
esac
OS_VERSION=${OS_VERSION:-$DEF_OS_VERSION}
OS_PATCH_LEVEL=${OS_PATCH_LEVEL:-$DEF_OS_PATCH_LEVEL}
SECURITY_PATCH=${SECURITY_PATCH:-$DEF_SECURITY_PATCH}
BOOT_ROLLBACK_INDEX=${BOOT_ROLLBACK_INDEX:-$DEF_BOOT_ROLLBACK_INDEX}

# Builds and images per device: the mainline DTB and the board id differ.
# Each track's output goes to $XXOS_OUT/<track>, or $XXOS_OUT/$XXOS_BUILD_NAME
# to keep several builds of one track apart (see build_out).
XXOS_OUT=$XXOS_PIXEL_WORK/out/$DEVICE
build_out() { # build_out TRACK: the output directory of a track's build
    echo "$XXOS_OUT/${XXOS_BUILD_NAME:-$1}"
}

# Partition sizes, the same on caiman and tokay: both BoardConfig.mk files in
# device/google/caimito (commit 6f455bcfcb5ee238424fc3b4099d88f66606e0de)
# include device/google/zumapro BoardConfig-common.mk (commit
# 0c136391ead2cfe48c25a18f2f3e96d1e1d989b5). The stock caiman AVB footers
# of CP1A.260505.005 give the same sizes.
BOOT_SIZE=$((64 * 1024 * 1024))
VENDOR_BOOT_SIZE=$((64 * 1024 * 1024))
VENDOR_KERNEL_BOOT_SIZE=$((64 * 1024 * 1024))
INIT_BOOT_SIZE=$((8 * 1024 * 1024))
DTBO_SIZE=$((16 * 1024 * 1024))

# What `fastboot stage` + `fastboot boot` may carry before we warn. On a
# Pixel 8a (Tensor G3) a ~155 MB boot image hung the bootloader and ~77 MB
# worked (reported by the macos-pixel8a port; not measured on a G4).
RAMBOOT_WARN_SIZE=$((64 * 1024 * 1024))

# --- Downstream track ----------------------------------------------------------
# Default source: GrapheneOS's combined Pixel 6.1 tree, maintained through
# Android 17 (branch 17, commit of 2026-11-11). One build covers caiman and
# tokay (caimito).
GOS_KERNEL_URL=https://gitlab.com/grapheneos/kernel_pixel_6.1.git
GOS_KERNEL_BRANCH=17
GOS_KERNEL_REF=a0576fe5557bf1e735317a28fac3319f9d035306

# Alternative source: Google's own kernel manifest. The caimito branch was
# last updated 2025-06-10 and has not moved since.
AOSP_MANIFEST_URL=https://android.googlesource.com/kernel/manifest
AOSP_MANIFEST_BRANCH=android-gs-caimito-6.1-android16
AOSP_MANIFEST_REF=cdef6011c8645d62360c08c557291cf54d930596

# --- Mainline track -------------------------------------------------------------
# The community Tensor G4 tree. It carries zumapro-caiman.dts (DECON panel
# hand-off and the DP output enabled) and zumapro-tokay.dts. Head of the
# branch as read on 2026-12-26. The previous pin was 9b8a7eeda5a2
# (2026-11-30). The branch gets rewritten, so keep the source tree of a
# build that worked.
MAINLINE_URL=https://github.com/Trijal08/kernel-mainline.git
MAINLINE_BRANCH=zumapro-google-caimito
MAINLINE_REF=c3ce4bf6ee24ed794931e76ecd45973909e6f5bf
MAINLINE_DEFCONFIG=zumapro_defconfig
# Our board tree (scripts/pixel/dts/): the mainline one plus what Google's
# bootloader needs. build-kernel.sh copies it into MAINLINE_DTS_DIR.
MAINLINE_DTS_DIR=arch/arm64/boot/dts/exynos/google
MAINLINE_DTB=exynos/google/xxos-zumapro-$DEVICE.dtb
# The kernel patches build-kernel.sh applies (scripts/pixel/kernel-patches/),
# in order: 0001 the built-in device tree for RAM boots. There was a 0002 that
# kept the PERIC0 GPIO and HSI0 USI2/3 clock gates open; from c3ce4bf6ee24 on
# the tree runs both clock units in automatic gating mode, where the clock
# framework no longer opens or closes those gates.
MAINLINE_PATCHES="0001-arm64-boot-with-a-built-in-device-tree.patch"

# Reference pin, not fetched by default: the caiman DisplayPort branch, head
# of 2026-09-17 (read 2026-12-05). Its DT change is also in the main tree
# above (commit 89cb104f84); kept to compare against if DP misbehaves.
MAINLINE_DP_URL=https://github.com/marcusramberg/linux-mainline.git
MAINLINE_DP_BRANCH=marcus/caiman-dp
MAINLINE_DP_REF=11dc6858fc26a76ae010203259598df6bdeeda5e

# Mali-G715 CSF firmware for Panthor. Panthor asks for
# arm/mali/arch<major>.<minor>/mali_csffw.bin; G715 is arch 11 and the tree
# lists arch11.8 (assumed until a boot logs the request).
#   MALI_CSF_FW_SRC=linux-firmware (default)  the Panthor-ABI file from
#       linux-firmware, fetched at LINUX_FIRMWARE_REF into the work area by
#       make-initramfs.sh and checked against MALI_CSF_FW_SHA256. The commit
#       that added it ("panthor: Add firmware for more Mali GPUs",
#       2025-08-08; first tag 20250917); the same SHA-256 from
#       git.kernel.org, gitlab.com and a distribution package (2026-12-05).
#       Redistributable (WHENCE, LICENCE.mali_csffw), still never in git.
#   MALI_CSF_FW_SRC=<file name in FIRMWARE_DIR>  e.g. mali_csffw-r54p2.bin,
#       the phone's file for its own (kbase) driver: reported not to suit
#       Panthor, kept as an experiment.
# The default was the phone's file until 2026-12-05; set it back to undo.
MALI_CSF_FW_SRC=${MALI_CSF_FW_SRC:-linux-firmware}
MALI_CSF_FW_PATH=${MALI_CSF_FW_PATH:-arm/mali/arch11.8/mali_csffw.bin}
LINUX_FIRMWARE_URL=${LINUX_FIRMWARE_URL:-https://git.kernel.org/pub/scm/linux/kernel/git/firmware/linux-firmware.git/plain}
LINUX_FIRMWARE_REF=930ef9046e3848df688d98b7d5e68154b031dc66
MALI_CSF_FW_SHA256=98ef32f43f05d03711580fb78f44a5b24dcd1f8a2f3ab09a25410fb3d39d7e1d

# --- Boot profile and command line --------------------------------------------
# Google's bootloader ignores the vendor_boot command line on zumapro (reported
# for one zuma phone and contradicted for another: research T6 tests it), so the
# command line lives in our device tree's /chosen/bootargs; build-kernel.sh
# writes it there from xxos_bootargs below. Rebuild the kernel (DTB) after
# changing any of these.
#
# The USB-C SBU pair carries either the debug UART or the DisplayPort AUX
# channel, never both in one boot:
#   XXOS_BOOT_PROFILE=serial (default)  earlycon and a serial console; the
#                       Type-C driver leaves SBU on the UART, so no DP
#   XXOS_BOOT_PROFILE=dp                console on the screen only; SBU is
#                       free for DP AUX
# The serial profile also needs the UART routed to SBU by the bootloader
# (fastboot oem uart enable: risk P2, docs/pixel-9-bringup.md).
XXOS_BOOT_PROFILE=${XXOS_BOOT_PROFILE:-serial}
case $XXOS_BOOT_PROFILE in
serial | dp) ;;
*) die "unknown XXOS_BOOT_PROFILE '$XXOS_BOOT_PROFILE' (serial or dp)" ;;
esac
# USI0 UART, ttySAC0. The Samsung earlycon driver keeps the rate the
# bootloader set (3,000,000 after "fastboot oem uart config 3000000"); the
# kernel console reprograms it to XXOS_CONSOLE's rate. 921600 by default:
# WoodenWillis found 3 M unreliable on the host side.
XXOS_EARLYCON=exynos4210,mmio32,0x10870000
XXOS_CONSOLE=${XXOS_CONSOLE:-ttySAC0,921600n8}
# What the bring-up init does to the PMIC's reboot-mode cell at start:
# "bootloader" makes any later reset, watchdog included, come back to
# fastboot; "keep" leaves it alone.
XXOS_RESET_MODE=${XXOS_RESET_MODE:-bootloader}
# First picture: "splash" keeps the bootloader's splash buffer on the panel
# (simple-framebuffer); "decon" hands the panel to the DECON DRM driver.
XXOS_PANEL=${XXOS_PANEL:-splash}
case $XXOS_PANEL in
splash | decon) ;;
*) die "unknown XXOS_PANEL '$XXOS_PANEL' (splash or decon)" ;;
esac
# 1 adds xxos-hardening.config to the mainline build. Off until the plain
# kernel has booted on the phone.
XXOS_HARDENING=${XXOS_HARDENING:-0}
case $XXOS_HARDENING in
0 | 1) ;;
*) die "unknown XXOS_HARDENING '$XXOS_HARDENING' (0 or 1)" ;;
esac

xxos_bootargs() { # the kernel command line for the current profile
    # The last console= is /dev/console; tty0 also shows the log on screen.
    case $XXOS_BOOT_PROFILE in
    serial) _ba="earlycon=$XXOS_EARLYCON console=tty0 console=$XXOS_CONSOLE tcpci_maxim.conf_sbu=1" ;;
    dp) _ba="console=tty0 tcpci_maxim.conf_sbu=0" ;;
    esac
    _ba="$_ba clk_ignore_unused pd_ignore_unused printk.devkmsg=on bootconfig"
    # Suspend to idle only. Firmware advertises PSCI system suspend, but
    # mainline has no Tensor sleep sequence and "deep" was reported never to
    # wake on a Pixel 9a (tegu). Drop this line to undo.
    _ba="$_ba mem_sleep_default=s2idle"
    # A panic restarts after 10 s instead of hanging, so with
    # xxos.reset=bootloader it comes back to fastboot by itself.
    _ba="$_ba panic=10"
    _ba="$_ba xxos.root=${XXOS_ROOT:-ram} xxos.device=$DEVICE"
    _ba="$_ba xxos.profile=$XXOS_BOOT_PROFILE xxos.reset=$XXOS_RESET_MODE"
    echo "$_ba${EXTRA_CMDLINE:+ $EXTRA_CMDLINE}"
}

# --- Debian for the bring-up initramfs and the first root. Stable is trixie. ----
DEBIAN_MIRROR=${DEBIAN_MIRROR:-https://deb.debian.org/debian}
DEBIAN_SUITE=${DEBIAN_SUITE:-trixie}
DEBIAN_KEYRING=${DEBIAN_KEYRING:-/usr/share/keyrings/debian-archive-keyring.gpg}

# Where the initramfs userland comes from: debian (above) or alarm, the
# locked Arch Linux ARM snapshot of scripts/alarm (docs/alarm-base.md).
XXOS_DISTRO=${XXOS_DISTRO:-debian}
