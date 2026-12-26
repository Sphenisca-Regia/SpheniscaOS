# Pixel 9 Pro (`caiman`) bring-up plan for M3

Written 2026-11-12 for a Pixel 9 (`tokay`). Moved to the Pixel 9 Pro on 2026-12-05,
when the bring-up phone changed (owner). Phone: Google Pixel 9 Pro, `caiman`, Tensor G4
(`zumapro`), board family `caimito` (shared with the 9 `tokay` and 9 Pro XL `komodo`).
The Pixel 9 stays the alternative: `XXOS_DEVICE=tokay` selects it in every script, and
where the two phones differ this document says so. Milestone: M3 in
`docs/pixel-9-pro-design.md` section 9 ("Gate: Linux graphics on the Pixel").

**Status of this document.** Desk work only. No phone was connected or touched while
writing it. The facts about the owner's 9 Pro in section 1 were read from it over adb,
read-only, on 2026-12-05 by whoever runs the phones, and handed to us (*reported*). The
scripts in `scripts/pixel/` were run on the desk (initramfs from real Debian packages,
boot images from a dummy kernel, for caiman and tokay), never against a device. Our
device trees were compiled from the real mainline tree on the build machine (2026-12-05);
the kernel itself was not built there yet, for want of host tools (section 6). Claims are
marked as in the design doc: *sourced* (a primary page, source file or repository was
read), *reported* (someone else's notes or a search summary, not checked), *assumed*
(background knowledge or inference) or *decision* (proposed here; section 9 lists
what needs the owner's sign-off).

Goal: when the 1.8 V serial adapter arrives, the first boot is a checklist. In fact
most of the checklist does not need the adapter (section 7.1).

---

## 0. What changed since the design doc

The design doc says no Linux port of any Pixel 9 was found (section 1) and plans on
Google's 6.1 kernel with the Android bridge for the modem (sections 6, 7). These
findings from this research change the picture:

1. **Mainline Linux already runs on Tensor G4.** postmarketOS (now Nura) lists the
   Pixel 9 `google-tokay` as booting with a 7.1-rc2 kernel: "Kernel compiles, boots,
   and simpledrm works", USB networking yes, touch and screen partial, edits from
   June 2026 (*sourced*, wiki page source and history). The kernel is a community tree,
   `Trijal08/kernel-mainline` branch `zumapro-google-caimito`, which carries
   `zumapro-tokay.dts`, a DSI display path through `drm/exynos`, a Panthor GPU node,
   touch over the AoC bus negotiator, the Exynos modem as a WWAN driver and AoC audio,
   with commits up to 2026-11-30 (*sourced*, tree read through GitHub). It also carries
   `zumapro-caiman.dts` for the 9 Pro, with the panel handed over from the bootloader to
   DECON (2026-09-05) and DisplayPort out enabled (2026-09-17, first on Marcus
   Ramberg's `marcus/caiman-dp` branch) (*sourced*, DT and commits; not run by anyone we
   can cite).
2. **The Pixel 9a, same SoC, is broadly working on mainline.** Omarchy Mobile's device
   table lists the 9a (`tegu`, zumapro) with display at 120 Hz, Panthor GPU rendering
   the desktop, Synaptics touch, USB NCM, Wi-Fi, Bluetooth, battery and charging,
   audio and sensors through the AoC, fingerprint, and calls and texts "testing"
   (*sourced*, `docs/DEVICES.md` and `device/tegu/NOTES.md`, 2026-10/11).
3. **Calls on Exynos modems work without Android.** A Pixel 6 port reports VoLTE calls,
   SMS and data on Verizon (via US Mobile) with a reverse-engineered modem stack
   (*sourced*, `TheNoswad/pixel6-mainline-nura` README); Omarchy Mobile reports calls,
   texts and data on a Verizon-network SIM on the Pixel 7 Pro, 2026-11-03 (*sourced*,
   device table). Not the G4 phones' Exynos 5400 and not proven by us, but it moves the
   design's top risk.
4. **Google's own kernel source for this phone has stopped moving.** The AOSP manifest
   branch `android-gs-caimito-6.1-android16` was last changed 2025-06-10 and there is
   no later caimito branch (*sourced*, `git ls-remote` and the manifest). GrapheneOS
   keeps a combined Pixel 6.1 tree current through Android 17, last commit 2026-11-11
   (*sourced*).

5. **A Tensor G3 port wrote down three traps** (`Rubanoxd/macos-pixel8a`, a Pixel 8a,
   XNU-based; *reported*, its own notes, not checked). We use the facts only: its code
   is GPL-3.0 and is not copied (*decision*).
   - A `fastboot boot` of a ~155 MB image hung the bootloader; ~77 MB worked. Our
     guard: `make-boot-images.sh` builds an unpadded RAM-boot image and refuses one over
     64 MiB (3.4).
   - The cluster-0 watchdog reset the phone until something fed it. Our guard: the
     Exynos watchdog driver in the mainline config, and an init that pets every
     watchdog (4.1).
   - The Mali CSF firmware from the phone's `/vendor/firmware` worked with a
     non-Android driver. Our guard: the initramfs carries it where Panthor looks
     (2.1, *Firmware*).
6. **Google's bootloader on zumapro takes its DTB from `vendor_kernel_boot`, and
   `fastboot boot` takes only the kernel** (*sourced*, Omarchy's 9a notes via our
   survey). Our first image layout (Linaro's Pixel 6 one: DTB in `vendor_boot`, three
   partitions erased) would not have worked, and carried tokay's board id on caiman.
   Replaced (2026-12-05) by a RAM boot with the DTB and initramfs built into the kernel
   (3.4) and ABL's own five-image layout on slot B (3.1), under a brick-risk register
   that every phone step follows (3.7).

7. **Someone else's Pixel 9 Pro runs Hyprland on mainline** (2026-12-17 to 2026-12-23;
   *sourced*, Omamobile PR #1581 by `voidetnox`, open, commit `78be360a`, its
   `device/caiman/NOTES.md`; that person's phone, not ours, and on Android 17 firmware
   CP4A where ours is CP1A). Working there: slot-B boot, console on the panel, touch,
   Panthor, Wi-Fi, Bluetooth, battery, sensors, LTE data. Not working: calls and SMS
   (IMS fails), sound, cameras. It settles several points that were *assumed* here; each
   is marked "measured on another caiman" below. Our own phone still has to repeat them.

**Proposed amendment (decision, needs sign-off):** run M3 on two kernels with one
userland and one set of boot tools. Boot first with the community mainline kernel
(others have USB and a picture on this exact phone), then with the Google 6.1 kernel
(GrapheneOS's tree) as the comparison and fallback. Whichever passes the M3 exit test
first carries M4. If mainline holds up, it also removes design risk 3 (the open GPU
driver on 6.1), because Panthor already runs on G4 there.

## 1. The device, as the source describes it

The owner's phone (*reported*, adb on 2026-12-05): `caiman`, hardware MP1.0, SKU
GEC77, stock Android 16 build CP1A.260505.005 (security patch 2026-05-05), bootloader
`ripcurrentpro-16.4-14791556`, baseband `g5400c-251201-260127-B-14784805`, kernel
6.1.145-android14-11, 16 GB RAM, 8 CPUs, running slot `_a`. The bootloader was locked
then and was **unlocked later that day** (*sourced*, `getvar unlocked` before and after,
in `device-state/` in the work area). The bootloader and radio versions match the file
names in Google's factory image for that build (*sourced*, 3.5).

What differs between the two phones:

| Item | Pixel 9 Pro `caiman` (bring-up) | Pixel 9 `tokay` (alternative) | Mark |
|---|---|---|---|
| Board id / rev (retail) | `0x60906` / `0x010000` (`zumapro-caiman-mp.dts`) | `0x60a06` / `0x010000` (`zumapro-tokay-mp.dts`) | sourced (caimito kernel DT, commit `38a058681d6c`; both pairs are entries of the stock caiman `dtbo.img`) |
| Panel | Google `CM4-A0C-00`, module `panel_gs_cm4`, native 1280x2856 (Android renders 960x2142) | 1080x2424, `panel-gs-tk4a/b/c` | caiman reported (adb), `panel-gs-cm4.ko` in the caimito module list sourced; tokay sourced. Chosen by the bootloader through `exynos_drm.panel_name` (sourced) |
| Splash | command-mode DSI streaming from `0xfac00000`, a8r8g8b8, 1280x2856 stride 5120 | same address, 1080x2424 stride 4320 | sourced (commented-out simple-framebuffer nodes in both mainline DTs) |
| Mainline DT | `zumapro-caiman.dts`: DECON0 + DSIM0 with a `google,caiman-panel` hand-off driver, DECON1 + DP + DP audio enabled | `zumapro-tokay.dts`, DP not enabled | sourced (tree at `c3ce4bf6`) |
| RAM | 16 GB | 12 GB | caiman reported; tokay assumed |
| Fallback OS on the other slot | stock Android 16 | GrapheneOS (the earlier plan) | caiman reported |

The same on both (one SoC, one board family):

| Item | Value | Mark |
|---|---|---|
| Display engine | Samsung DECON/DPP/DSIM, out-of-tree `exynos-drm.ko`; a full atomic KMS driver with dumb buffers, PRIME and XRGB8888 | sourced (`exynos_drm_drv.c`) |
| DisplayPort (downstream) | `drmdp@110F0000`, enabled for caimito; driver built with `CONFIG_DRM_SAMSUNG_DP=y` | sourced |
| Touch | Synaptics TCM over SPI (`syna_touch`, loaded as `synaptics_tcm_touch` on the 9 Pro), Google touch interface, touch bus negotiator in AoC-channel mode; firmware `synaptics.img` in `/vendor/firmware` | sourced (DT, BUILD.bazel, defconfig, stock vendor image); module names on the phone reported |
| GPU | Mali-G715 (Valhall CSF); the phone runs the vendor driver r54p2; `/vendor/firmware` has `mali_csffw-r51p0.bin` to `mali_csffw-r54p2.bin` | GPU and driver reported; firmware files sourced (stock vendor image) |
| Haptics, audio amps | `cs40l26` (haptics); `cs35l41` firmware present | reported; firmware sourced |
| Wi-Fi | BCM4390 (`bcmdhd4390`), firmware `fw_bcmdhd.bin_4390_*` | reported; firmware sourced |
| PMIC, charger | `s2mpg14`/`s2mpg15`, `max77779` | reported |
| USB | DWC3 at `0x11210000`, MAX77759-family TCPC with TCPM | sourced |
| Watchdogs | `watchdog_cl0@10060000`, `watchdog_cl1@10070000` (30 s), plus a downstream `google,hardlockup-watchdog`; `s3c2410_wdt` and the hardlockup watchdog are loaded under Android | DT sourced (stock base DTB, mainline `zumapro.dtsi`); loaded modules reported |
| Serial | `ttySAC0`, earlycon at `0x10870000`, enabled by `fastboot oem uart enable` | sourced (DT, stock cmdline, Linaro scripts) |
| pstore | ramoops at `0xfd3ff000`, 4 MiB | sourced (`zumapro-rmem.dtsi`) |
| Boot partitions per slot | `boot`, `init_boot`, `vendor_boot`, `vendor_kernel_boot`, `dtbo`, `vbmeta`, `vbmeta_system`, `vbmeta_vendor`, `pvmfw`, `modem` and the bootloader parts `abl bl1 bl2 bl31 dpm dram_train gcf gsa gsa_bl1 ldfw pbl tzsw` | reported (the 9 Pro's partition list); boot set sourced (BoardConfig) |
| Sizes | boot, vendor_boot, vendor_kernel_boot 64 MiB; init_boot 8 MiB; dtbo 16 MiB | sourced (zumapro `BoardConfig-common.mk` commit `0c136391`, included by both `caiman` and `tokay` BoardConfig.mk; the stock caiman AVB footers agree) |
| Per-phone partitions (unslotted) | `efs`, `efs_backup`, `modem_userdata`, `persist`, `devinfo`, `metadata`, `fips`, `frp`, `mfg_data`, `pinfo`, `trusty_persist`, `trusty_userdata`, `klog`, `misc`, `blenv`, then `super` and `userdata` | reported (the 9 Pro's list) |

## 2. Kernel

### 2.1 Downstream: Google's 6.1 kernel

*Sources.* Two ways to get the same code (*sourced*):

| | Google AOSP manifest | GrapheneOS tree |
|---|---|---|
| Where | `repo init -u https://android.googlesource.com/kernel/manifest -b android-gs-caimito-6.1-android16` | `git clone https://gitlab.com/grapheneos/kernel_pixel_6.1.git -b 17 --recurse-submodules` |
| Last change | 2025-06-10 (Android 16 release) | 2026-11-11 (Android 17 QPRs, GKI updates) |
| Build | `./build_caimito.sh` | `KLEAF_REPO_MANIFEST=aosp_manifest.xml ./build_caimito.sh` |
| Pinning | manifest names branches; record with `repo manifest -r` | one superproject commit pins everything |

**Decision:** use the GrapheneOS tree by default. It is current and one commit pins it.
One build serves both phones (the caimito build makes caiman and tokay). The AOSP
manifest stays as a cross-check. Pins are in `scripts/pixel/config.sh`. The 9 Pro's
other slot runs stock Android 16 (May 2026), not GrapheneOS. So the firmware our
downstream kernel meets (AoC, touch, Wi-Fi) comes from Google's build, not from the
tree's own release. Whether the two match closely enough is *assumed*. A mismatch
shows up as AoC or touch failing in Boot 4 (risk 3).

*What the build is* (*sourced*, `private/devices/google/caimito/BUILD.bazel`, Google's
"Build Pixel kernels" page): Kleaf (Bazel) with hermetic prebuilt clang, Bazel and
JDK from the tree. `build_caimito.sh` runs
`tools/bazel run --config=stamp --config=caimito //private/devices/google/caimito:zumapro_caimito_dist`
and writes `out/caimito/dist`: the GKI `Image`, the Pixel modules, `dtb.img`,
`dtbo.img`, `vendor_kernel_boot.img` (DTB + first-stage modules), `vendor_dlkm.img`,
`system_dlkm.img`. The core kernel is `//common:kernel_aarch64`, by default **downloaded
and signed by Google** (`--use_prebuilt_gki=true` in the device bazelrc); the device
part is a "mixed build" against it. Host: x86-64 Linux; GrapheneOS asks 32 GiB RAM
for its builds (*sourced*); the desk has 61 GiB and 32 cores.

*Why the GKI must be rebuilt.* The options a Debian userland needs live in the core
kernel, not in modules, and GKI leaves them out (*sourced*, `gki_defconfig` on the
caimito branch): `CONFIG_FHANDLE` is explicitly not set, `CONFIG_DEVTMPFS` and
`CONFIG_VT` are absent, `CONFIG_STATIC_USERMODEHELPER=y` disables usermode helpers.
systemd lists `DEVTMPFS` and `FHANDLE` as required (*sourced*, systemd README). So:
`--kernel_package=@//aosp --use_prebuilt_gki=false`, plus our fragment through Kleaf's
`--defconfig_fragment` flag, which this branch's Kleaf documents (*sourced*,
`kleaf/docs/kernel_config.md`). Building everything from one tree also means no
module has to match Google's signed KMI. The prebuilt `fips140.ko` is signed for
Google's GKI and is switched off (*assumed* that nothing on our path needs it).

`scripts/pixel/build-kernel.sh grapheneos` does this and then reads the config back
out of the built `Image` (`extract-ikconfig`) and fails if any option of the fragment
is missing. Whether `--defconfig_fragment` reaches the GKI target as well as the
device target is *assumed*; that check is how we find out on the first build.

*The fragment* (`scripts/pixel/xxos-debian.config`): `DEVTMPFS`, `DEVTMPFS_MOUNT`,
`FHANDLE`, `AUTOFS_FS`, `TMPFS_POSIX_ACL/XATTR`, `SECCOMP(_FILTER)`, `USER_NS`,
`STATIC_USERMODEHELPER` off, `DRM_SIMPLEDRM`, `DRM_FBDEV_EMULATION`, `VT`,
`VT_CONSOLE`, `FRAMEBUFFER_CONSOLE`, `IKCONFIG_PROC`. Already in GKI and needed
(*sourced*): `CGROUPS`, `MEMCG`, `CGROUP_BPF`, `BPF_SYSCALL`, `NAMESPACES`, `EXT4`,
`F2FS`, `EROFS`, `BLK_DEV_LOOP`, `DM_CRYPT`, `OVERLAY_FS`, `FUSE_FS`, `INPUT_EVDEV`,
`INPUT_UINPUT`, `PSTORE_RAM`, `BOOT_CONFIG`, and the USB gadget functions
`USB_CONFIGFS_ACM`, `_NCM`, `_ECM`, `_SERIAL`, `_MASS_STORAGE`, `_F_FS`. Command line:
`make-boot-images.sh` writes ours into the downstream `vendor_boot`, but zumapro's
bootloader ignores the `vendor_boot` command line and takes `/chosen/bootargs` from
the DTB (3.1, *reported*), here Kleaf's. **Open:** if that holds, the downstream boot
gets the stock DTB's command line and none of our `xxos.*` keys (the init then uses
its defaults: RAM root, reset mode on); putting ours there means
patching `bootargs` into Kleaf's DTB, not done yet. The stock caiman
CP1A.260505.005 vendor command line has no `cgroup_disable=memory` (an earlier version
of this document said it had, from the BoardConfig). It does carry `cgroup.memory=nokmem`,
`swiotlb=noforce` and the serial console (*sourced*, `unpack_bootimg` on the factory
`vendor_boot.img`). Either way systemd gets the memory controller. SELinux stays built in; with no
policy loaded it denies nothing (*assumed*).

*Out-of-tree modules M3 needs* (all source in the manifest, *sourced* from
BUILD.bazel and the module lists):

| Need | Modules | Stage |
|---|---|---|
| SoC base (clocks, pinctrl, PMIC, IOMMU, power domains, ACPM, UFS) | `google-modules/soc/gs`: `clk_exynos_gs`, `pinctrl-exynos-gs`, `s2mpg14/15-*`, `samsung_iommu_v9`, `exynos-pd`, `gs_acpm`, `ufs-exynos-gs`, ... (~200) | first (vendor_kernel_boot); Google notes SoC modules must load first or the device crashes |
| Display | `exynos-drm`, `gs-drm-connector`, `gs-panel`, `panel-gs-cm4` (9 Pro), `panel-gs-tk4a/b/c` (9), `panel-samsung-*`, `drm_display_helper` | first |
| Watchdog | `s3c2410_wdt` (Google's GS variant, `S3C2410_WATCHDOG_GS`; it stops the watchdog at probe unless `tmr_atboot` is set) | first (line 131 of the stock caiman `modules.load`) |
| USB and Type-C | `dwc3-exynos-usb`, `xhci-exynos`, `phy-exynos-usbdrd-eusb-super`, `eusb_repeater`, `tcpci_max77759`, `google_tcpci_shim`, `usb_psy`, `bc_max77759` | first |
| AoC (touch arbitration, later audio and sensors) | `aoc_core`, `aoc_tbn_service_dev`, `aoc_usb_driver` | first |
| Touch | `touch_bus_negotiator`, `touch_offload`, `goog_touch_interface` (touch.common), `syna_touch` | negotiator first; the rest second stage (`vendor_dlkm`) |
| GPU (not needed for M3) | `mali_kbase`, `mali_pixel` (Arm's proprietary userspace only) | first |

Order matters: Android loads them from `modules.load` in list order (*sourced* Google
comment in BUILD.bazel). The bring-up init does the same, passing each module its
`module.param=value` tokens from the command line, because `insmod` does not read it
(`scripts/pixel/initramfs/init`).

*Firmware.* Under Android the firmware lives in `/vendor/firmware`: AoC firmware,
touch firmware (`synaptics.img`, used if the controller needs a reflash, *sourced*
driver), Wi-Fi, the Mali CSF firmware. The stock caiman command line and bootconfig
name no `firmware_class.path` (*sourced*), so Android's ueventd presumably serves the
requests (*assumed*). Google's licence forbids redistribution (design doc 7). For M3:
copy the few files needed out of the `vendor.img` in the owner's factory image (3.5)
into the work area, and from there into the local initramfs (`FIRMWARE_DIR` and
`FIRMWARE_FILES` in `make-initramfs.sh`), never into git. Entries are a glob (copied to
`/lib/firmware/`) or `FILE:PATH` (copied to `/lib/firmware/PATH`); `/lib/firmware` is a
link to `/usr/lib/firmware`, where the kernel looks.

The **Mali CSF firmware** is an expected entry on mainline (*decision*). Panthor is
built in (`zumapro_defconfig`, and `xxos-mainline.config` checks it) and requests
`arm/mali/arch<major>.<minor>/mali_csffw.bin` while it probes, so the file must already
be in the initramfs (*sourced*, `panthor_fw.c` in the pinned tree). `config.sh` maps
`MALI_CSF_FW_SRC=mali_csffw-r54p2.bin` (the file for the r54p2 driver the phone runs) to
`MALI_CSF_FW_PATH=arm/mali/arch11.8/mali_csffw.bin`. G715 is arch major 11; minor 8 is
*assumed* from the tree's `MODULE_FIRMWARE` list. The init saves the kernel's firmware
lines to `/run/xxos/evidence/firmware`, so the first boot shows the real request. That
the vendor file works with Panthor is *reported* (macos-pixel8a used the 8a's vendor
file with its own driver), not shown on a G4. Without `FIRMWARE_DIR` the build warns
and the GPU stays off. Neither M3 test needs the GPU. Later, map
the phone's own `vendor` out of `super` read-only (`parse-android-dynparts` style
dm-linear tables, as postmarketOS initramfs does, *assumed*).

### 2.2 Mainline: the community Tensor G4 tree

- Tree: `https://github.com/Trijal08/kernel-mainline`, branch `zumapro-google-caimito`,
  pinned at `c3ce4bf6` (the head when read on 2026-12-26). The earlier pins were
  `9b8a7eed` (2026-11-30) and `5d095886` (2026-11-12); the branch gets rewritten, so an
  old pin can disappear from it (*sourced*, GitHub compare). Our clock patch 0002 (keep
  the GPIO and USI bus gates open) went with the new pin: every clock unit it touched
  now sets `.auto_clock_gate = true` (*sourced*, `clk-zuma.c`). It has
  `zumapro-caiman.dts` (model "Pixel 9 Pro", `google,caiman`; built as
  `exynos/google/zumapro-caiman.dtb`) and `zumapro-tokay.dts`, `zumapro_defconfig` with
  `DRM_EXYNOS`, `DRM_PANTHOR` (built in), `DRM_SIMPLEDRM`, `S3C2410_WATCHDOG`, DWC3,
  TCPM with the Maxim TCPC and the configfs gadget functions (*sourced*). `zumapro.dtsi`
  keeps both cluster watchdogs running (`google,zuma-wdt`, 30 s, comment "Keep both
  watchdogs running"), and the driver starts them at probe (*sourced*, `s3c2410_wdt.c`,
  zuma `QUIRK_START_AT_BOOT`).
- **Hardened kernel** (opt-in). `XXOS_HARDENING=1` merges `xxos-hardening.config` last:
  Clang's control-flow checks and shadow call stack, zeroed allocations, hardened slab
  and usercopy, and fewer ways in from userspace. The build fails if an option does not
  stick, and `build.info` records `hardening=`. It stays off until Boot 1 has passed
  with the plain kernel, so a first hang is never a hardening question (*decision*).
  Lockdown and enforced module signatures are left out: they belong to the locked phone
  (`verified-boot-plan.md` §7.3). Built, never booted (section 6).
- DisplayPort branch, a reference pin only: `marcusramberg/linux-mainline` branch
  `marcus/caiman-dp` at `11dc6858` (2026-09-17, "arm64: dts: exynos: caiman: enable the
  DP output"). It split from the main tree on 2026-08-30. The same DT change is in the
  main tree as `89cb104f84`, so it is kept only to compare against (*sourced*). Its chosen node notes "Bootloader
  expects bootargs specified otherwise it crashes" (*sourced*).
- Fork used by the postmarketOS page: `orgwithsomething/linux-zumapro` branch `tokay`
  (*sourced*). Reference for the 9a: `derekross/linux-omarchy-mobile` (mainline 7.3
  based, `zumapro-tegu.dts`, no tokay DT) (*sourced*).
- Build: plain `make ARCH=arm64 LLVM=1 zumapro_defconfig` + our fragments
  (`xxos-debian.config`, then `xxos-mainline.config`) through `merge_config.sh`,
  `Image.gz dtbs modules` (`build-kernel.sh mainline`). No out-of-tree modules; the AoC,
  touch, modem and audio drivers are in the tree.
  - `xxos-mainline.config` builds in what must run before any module loads: the Exynos
    watchdog, the Samsung serial console, the Maxim TCPC driver (its `conf_sbu`
    parameter routes SBU, 3.6), the MMIO init helper (the splash's DECON trigger), the
    MAX77779 nvmem and reboot mode (3.8), initrd support, and Panthor. The build fails
    if any of them comes out as a module or missing (*decision*).
  - Before building, the script applies our patches (`scripts/pixel/kernel-patches/`)
    and copies our device trees (`scripts/pixel/dts/`) into
    `arch/arm64/boot/dts/exynos/google/`, with a Makefile entry that builds them with
    overlay symbols (`-@`). The DTB used is `xxos-zumapro-<device>.dtb` (3.1).
  - `build-kernel.sh mainline ramboot`, after `make-initramfs.sh`, relinks the same build
    with our DTB and the initramfs inside the kernel image (3.4). Same build directory,
    so the module signing key matches the modules already in the initramfs.
  - The boot profile (3.6) is compiled into the DTB and recorded in `build.info`;
    `make-boot-images.sh` refuses a kernel built for another profile.
- Not from us: this tree is one or two people's work, largely generated with coding
  tools, and not upstream (*reported*; the Pixel 6 port says the same of its own code
  and that this is why none of it goes upstream, *sourced*). Track it, don't fork it,
  until M3 says which kernel we stand on.

## 3. Boot

### 3.1 Layout and how the bootloader assembles a boot (header v4)

**How Google's bootloader (ABL) builds a boot on zumapro** (*sourced*, Omarchy's tegu
notes, as summarised in our zumapro survey, section 3.2; the stock images in
`docs/pixel-9-pro-stock-dt.md` agree):

1. It takes the **base DTB from `vendor_kernel_boot`**, not from `vendor_boot`. The
   stock image holds four base DTBs; ABL picks the one whose `/soc_compatible` children
   (product id, major, minor, package mode) match the chip.
2. It applies the `dtbo` entry whose board id and rev match the phone: `0x60906` /
   `0x10000` on caiman, `0x60a06` / `0x10000` on tokay.
3. It applies its debug-policy (dpm) overlay, so the base DTB needs overlay symbols
   (`-@`) and the labels that overlay points at. It fills an empty `/ect` node, and it
   injects `/memory` and the splash carve-out.
4. It takes the command line from the DTB's `/chosen/bootargs` and **ignores** the
   `vendor_boot` command line. Without `bootargs` it crashes.
5. `fastboot boot <img>` uses only the image's kernel and rebuilds the rest from the
   phone's own `init_boot`, `vendor_boot`, `vendor_kernel_boot` and `dtbo` (*sourced*,
   the same notes and the Luma port's DTB-embedding patch notes).

So our mainline images follow ABL's own layout, on slot B only (3.3, 3.7):

| Partition | Holds (stock) | Ours, mainline | Ours, downstream |
|---|---|---|---|
| `boot_b` | kernel only, header v4, OS version and patch level | `Image.lz4` (legacy LZ4, as stock) | GKI `Image.lz4` |
| `init_boot_b` | the generic ramdisk, loaded last | an empty ramdisk | an empty ramdisk |
| `vendor_boot_b` | vendor ramdisk fragments, vendor cmdline, bootconfig | one empty fragment, no cmdline | our initramfs, cmdline |
| `vendor_kernel_boot_b` | base DTBs + first-stage module ramdisk | **our DTB** and our initramfs | Kleaf's, with our modules |
| `dtbo_b` | overlays chosen by board id/rev | one tiny overlay carrying the phone's board id/rev | Kleaf's |

Nothing is erased (*decision*; erasing is P8 in the register, and Omarchy's
working layout flashes all five). Our DTB is `scripts/pixel/dts/`: the mainline
`zumapro-<device>.dts` plus what ABL needs, written by us from the facts above and the
stock DT (`docs/pixel-9-pro-stock-dt.md`):

- `/soc_compatible` with the four children the stock DTBs carry (product id `0x9875`,
  A0/A1, FOPLP/IPOP), so ABL accepts one DTB on any of the four chip variants
  (*assumed*: that ABL takes the same DTB for all four; stock ships four).
- an empty `/ect`, `/chosen/bootargs` from the boot profile (3.6), an empty `/dpm` at
  the root and enabled, as in the stock base DTB (*sourced*, base 7), and stub nodes
  under the disabled `/xxos-abl-stubs` for the other labels the dpm overlay targets
  (`itmon`, `log_*`). Putting `dpm` at the root is a reversible default (*decision*):
  if ABL resolves it by path or skips disabled targets, a stub would fail the merge.
- a `simple-framebuffer` on the splash carve-out (`XXOS_PANEL=splash`, the default),
  with the DECON and DSI nodes disabled and the DECON auto-refresh bit set through
  the mainline MMIO-init helper, so the bootloader's picture stays on the panel. On
  tokay the carve-out size from the stock DT is not page-aligned (`0x9fc900`); left
  as stock (*assumed* harmless).

Compiled from the real mainline tree with `-@` on 2026-12-05 (caiman 165,687 bytes,
tokay 160,365): `fdtget`/`fdtdump` show all of the above. Whether ABL accepts it is
untested.

Our initramfs is the only vendor ramdisk fragment with content. Nothing else in the
assembled ramdisk has an `/init`, so ours runs; the downstream module ramdisk only adds
`/lib/modules`.

*Sourced:* header versions 4 for boot and init_boot, `BOARD_RAMDISK_USE_LZ4`, A/B
lists and sizes (zumapro BoardConfig); "the generic ramdisk must come last", vendor
ramdisk order is the bootloader's choice, both lz4 (AOSP vendor_boot page); the
9a's five-image slot-B layout with a minimal board dtbo and 2048-byte vendor page size
(Omarchy `device/tegu`); the stock `boot` kernel being legacy LZ4 (magic
`02 21 4c 18`) and the stock load addresses, which are mkbootimg's defaults (our read of
the factory image, `docs/pixel-9-pro-stock-dt.md`). The earlier plan (Linaro's gs101
layout: DTB in `vendor_boot`, `init_boot`, `vendor_kernel_boot` and `dtbo` erased) is
dropped: on zumapro the base DTB is read from `vendor_kernel_boot`.

### 3.2 AVB footers

Unlocked, the bootloader boots images that fail verification, but a Pixel 9a went
straight back to fastboot (`bootfailure`) with images that had **no** AVB footer, and
booted the same payloads once they had hash footers (AOSP test key, rollback index 0,
OS version 16, patch 2025-09-05) (*sourced*, Omarchy tegu notes, 2026-10-28). So every
image we flash gets `avbtool add_hash_footer`, signed with a development key generated
in the work area (*decision*).

Header values default to the build on the other slot (*decision*). For caiman they are
16.0.0 / 2026-05 / security patch 2026-05-05 (*sourced*), read from Google's factory
image for CP1A.260505.005 (3.5):

- `init_boot`: header v4, os_version 16.0.0, os_patch_level 2026-05.
- `boot`: header v4 with no OS version in the header. The values are in its AVB
  properties: `com.android.build.boot.os_version` 16, `security_patch` 2026-05-05.
- `boot` and `init_boot` are signed SHA256_RSA4096 with rollback index 1777939200,
  which is 2026-05-05 00:00 UTC.
- `vendor_boot` and `vendor_kernel_boot` carry hash footers with no signature
  (algorithm NONE) and rollback index 0.

Ours carry **stock's values, never higher** (*decision*, research T3; register N2 and
N6 stay untouched): `boot` and `init_boot` get rollback index 1777939200 and security
patch 2026-05-05, the other three 0, as stock (`DEF_BOOT_ROLLBACK_INDEX` in
`config.sh`, read with `avbtool info_image` from the factory image, *sourced*).
`make-boot-images.sh` refuses a `BOOT_ROLLBACK_INDEX` above stock's or a
`SECURITY_PATCH` after it; lower values are allowed. Earlier builds used 0, which the 9a
booted with (*sourced*); an unlocked bootloader enforcing rollback indexes is
*assumed* not to happen, and a footer equal to stock's costs nothing if it does. A
reversible default: `BOOT_ROLLBACK_INDEX=0` brings back the old footers. tokay keeps
16.0.0 / 2025-09 (the 9a's working values) and rollback index 0 until someone reads its
images.

`make-boot-images.sh` fails when any image, before or after its footer, is larger than
its partition (sizes in section 1).

### 3.3 A/B, retries and rollback

- Linux goes on slot **B** and nowhere else; slot A keeps stock Android
  (*decision*). `make-boot-images.sh` has no option for slot A (`LINUX_SLOT=a` is
  refused), and its `FLASH-PLAN.txt` only names the five `_b` partitions of 3.1. Never
  unsuffixed names, never `bootloader` or its parts, `radio`, `modem`, `efs*`,
  `persist`, `devinfo` (register N1, N4, N5 in 3.7; the rule both Tensor ports keep,
  *sourced*).
- **Slot B on the owner's phone is marked unbootable** (`slot-unbootable:b:yes`,
  `slot-fastboot-ok:b:no`, `slot-successful:b:yes`, retry count 2), read with `getvar`
  before and after the unlock on 2026-12-05 (*sourced*, the device-state notes in the
  work area). The 9a's slot B was in the same state before its unlock (*sourced*,
  Omamobile tegu notes). Nothing in a RAM boot (3.4) needs slot B. What makes it
  bootable again is making it the active slot (P7): the bootloader then gives it fresh
  tries (*sourced*, 9a notes); writing its images (P6) alone clears its successful mark
  and is not recorded to clear the unbootable one (*assumed*). Both stay words here:
  `FLASH-PLAN.txt` reads the three flags (P4) and does not spell the switch.
- Making slot B active (P7) gives it **three** tries; each boot that is not marked
  successful uses one, including good ones and a `reboot -f` from the initramfs shell;
  then the bootloader boots the other slot (*sourced*, 9a notes; measured on another
  caiman). A `fastboot flash` of the slot clears its
  successful mark (*sourced*). Marking it means writing one bit of `devinfo` (byte
  `0x35`, bit `0x02` on the 9a, and the same on another caiman, whose `devinfo` is
  version 3.19) (*sourced*); we do not do that in M3 (*decision*;
  Omarchy approved, then paused, the same step, *reported*).
- **The fallback is safe only while `userdata` belongs to Android.** On the 9a, stock
  Android on slot A, falling back from a Linux slot whose root was on `userdata`,
  overwrote `userdata` before anyone could choose anything, twice (*sourced*); it
  happened once on another caiman too, where stock formatted it (*sourced*). The
  9 Pro has the same layout: stock Android on `_a`. Our M3 boots keep the root in RAM
  and the init marks every block device read-only, so a fallback lands in an intact
  stock Android.
- Rollback by hand: Power + Volume Down into fastboot, make slot A active again (P7,
  owner OK at the time), reboot. A hung kernel: hold Power about 30 s, or Volume Down +
  Power about 20 s, to reach fastboot (*reported*, survey register P3); the Linaro
  README says about a minute of Power + Volume Down (*sourced*). Our init also sets
  the reboot mode so a reset lands in fastboot (3.8).
- **Slot firmware.** Bootloader components (`bl1`, `abl`, `bl31`, `tzsw`, `gsa`, ...)
  are slotted. The 9a's slot B carried older firmware than A, and Linux died on an
  `HCRX_EL2` access until the firmware was equalised (*sourced*). **T4: before the
  first slot-B boot, slot B's bootloader version must be read and equal slot A's**
  (P4) (*decision*). `getvar version-bootloader` reports only the current slot's
  (*sourced*, the owner's `getvar all`: `ripcurrentpro-16.4-14791556` for A), so B's is
  unknown today, and reading it needs B to be the current slot, which is a P7 switch
  into a slot whose firmware is the unknown. Omamobile's advice is to skip the read and
  sideload the full OTA instead (*reported*). If B differs or cannot be read, the **only** way we
  equalise it is Google's full OTA sideloaded twice (P9), never a flash of bootloader
  partitions (N1: zumapro has no USB rescue) and never an older build (N2: Pixel
  bootloaders have anti-rollback, *sourced*). The earlier plan to flash
  `bootloader.img` to slot B is withdrawn (*decision*).

### 3.4 Testing without flashing

`fastboot boot` (P3) writes nothing to the phone. On zumapro it uses **only the kernel**
of the image it is given; the DTB, ramdisks and overlays come from the phone's own
partitions, those of stock Android (3.1, point 5). So a plain kernel would boot with
Google's DTB and Android's ramdisk. Ours carries everything inside the kernel image
(*decision*, the survey's recommendation):

- **Our DTB, built in.** Patch `0001-arm64-boot-with-a-built-in-device-tree.patch`
  (`scripts/pixel/kernel-patches/`, our own, GPL-2.0 like the file it changes) makes
  arm64 honour `CONFIG_BUILTIN_DTB`: when set, the kernel unflattens its built-in DTB
  for everything except the KASLR seed and the `arm64.*` early overrides, which the
  early code still reads from the bootloader's tree. The DTB is the same
  `xxos-zumapro-<device>.dtb` as on slot B. What ABL injects into its own DTB is lost,
  so ours carries it statically: memory as the mainline tree lists it, the splash
  carve-out at the stock address and size (`docs/pixel-9-pro-stock-dt.md`) (*assumed*
  to match what ABL would inject).
- **The initramfs, built in** (`CONFIG_INITRAMFS_SOURCE`). The ramdisk ABL loads from
  the stock `init_boot` and `vendor_boot` is announced only in the bootloader's
  `/chosen`, which the kernel no longer reads, so Android's `/init` is never unpacked
  (follows from the patch; *assumed* until a boot log shows no initrd).
- **The command line, built in.** ABL ignores the `boot.img` command line on a RAM boot
  (measured on another caiman), so a one-off kernel argument cannot be passed that way.
  Ours comes from the DTB (3.6), and changing it means a relink.
- ABL still assembles its boot from the active slot's partitions before it jumps to
  our kernel. With slot A active those are stock and known to work, so a RAM boot needs
  nothing flashed and no slot switch.
- `build-kernel.sh mainline ramboot` relinks the normal build with both, and records
  the initramfs hash; `make-boot-images.sh` refuses a RAM-boot kernel whose initramfs
  or boot profile no longer matches, and writes `images/ramboot/boot.img`.

**Size.** On a Pixel 8a (Tensor G3), a `fastboot boot` of a ~155 MB image hung the
bootloader, and ~77 MB worked (*reported*, macos-pixel8a). Nobody has measured the
limit on a G4. `images/ramboot/boot.img` carries a hash footer sized to the image, not
padded to the partition, and `make-boot-images.sh` **refuses** one over 64 MiB
(`RAMBOOT_WARN_SIZE`, a hard limit despite the name), which leaves a margin under the
8a's working size (*decision*). The dummy-kernel build makes about 19 MiB (a 20 MB
random stand-in kernel that does not compress). Over the limit: slim the initramfs, or
use slot B.

Later iterations of kernel and initramfs repeat the RAM boot with no write; slot B
is flashed again only when the DTB or the layout changes.

### 3.5 Unlocking, and the way back to stock

The owner's 9 Pro has been **unlocked** since 2026-12-05 and keeps stock Android on slot
A (*sourced*, the device-state notes in the work area). Steps 1 and 2 are done; they stay
here for another phone.

1. In stock Android: Settings, About phone, tap Build number 7 times; then Developer
   options, enable **OEM unlocking** (*assumed*, the usual Pixel path). If it is greyed
   out, the phone is carrier-locked; stop there.
2. Power + Volume Down into fastboot, `fastboot flashing unlock` (P1, owner OK at the
   time), confirm on the phone. **This wipes userdata** (*sourced*). Use fastboot 35.0.1 or
   newer (*sourced*, GrapheneOS's install guide; *assumed* to apply to stock as well).
3. Consequences: every boot shows the unlocked-bootloader warning; stock Android still
   boots, unverified; attestation-based apps fail (*assumed*). Never relock with
   anything but a complete, unmodified OS image on the phone (*sourced*, Pixel 6 port).
4. **The way back to stock is already downloaded** (*sourced*). Google's factory image
   for the phone's build is `caiman-cp1a.260505.005-factory-28248db3.zip`
   (https://dl.google.com/dl/android/aosp/caiman-cp1a.260505.005-factory-28248db3.zip).
   - Its SHA-256 is `28248db36a623fc4713c2479e08f879be68fcf69e6d8bef3655caf6940c183d3`,
     verified against the "16.0.0 (CP1A.260505.005, May 2026)" row of
     developers.google.com/android/images on 2026-12-05.
   - It is kept in the work area under `factory/`.
   - Restore with `flash-all.sh` (P11, owner OK at the time; wipes; its
     `flash-base.sh` checks the board is `ripcurrentpro`, `caiman`, `tokay` or a
     sibling) or flash.android.com (build 15081906). Only for a build at or above the
     phone's anti-rollback floor: if the phone took an OTA since (P10), use the newer
     factory image, never this one (N2).
   - The page also lists a `.A1` variant of the same build for some carriers. The
     phone reports the plain CP1A.260505.005, so the plain one is right.
   - We never set an `avb_custom_key` (N6), so there is none to erase.
   - Relock (`fastboot flashing lock`) only after a full flash-all, with nothing of
     ours left on either slot (N3).

### 3.6 Serial console and the boot profile

The UART is USI0 at `0x10870000` (`ttySAC0`). There is no header: the debug UART comes
out on the USB-C **SBU1/SBU2** pins once the bootloader routes it there (*sourced*,
WoodenWillis's seL4 notes via the survey, section 4).

- **Adapter: 1.8 V only.** A USB-C serial adapter of the USB-Cereal kind (CP2102N)
  with its voltage switch on **1.8 V** (S1 in position a on the USB-Cereal; position b
  is 3.3 V) (*sourced*). **Never 3.3 V**: the SoC's pads are 1.8 V and a 3.3 V adapter
  risks them (*assumed*, and not worth testing).
- **Orientation.** The adapter works one way round only, and which SBU line is the
  phone's TX is not recorded (*sourced*). **Silent console: unplug, flip the plug,
  try again** before anything else.
- **Turning it on** (P2, owner OK at the time, needs an unlocked phone, 3.5):
  `fastboot oem uart enable` and `fastboot oem uart config 3000000`. Both are
  **persistent**: they survive reboots, reflashes and relocking, and `oem` commands are
  refused once the phone is locked, so turn them off again before any relock
  (*sourced*).
- **Host baud.** The bootloader and our earlycon run at **3,000,000** 8N1 (earlycon
  keeps the rate the bootloader set) (*sourced*). When the kernel console takes over it
  reprograms the UART to **921,600** (`XXOS_CONSOLE=ttySAC0,921600n8`), the rate
  WoodenWillis settled on after the host dropped data at 3 M (*sourced*, their commit
  `7553ceb94692`). So: open the host at 3,000,000 for the bootloader and the early
  log, and switch to 921,600 when the output turns to garbage after
  `printk: console [ttySAC0] enabled` (*decision*). The DT's
  `samsung,dbg-uart-baud = <115200>` does not reflect the real rate (*sourced*).
- **The owner's adapter cannot carry fastboot.** It is a CP2102N USB-Cereal variant
  whose USB-C pass-through port carries power only, no USB data (*reported*, owner,
  2026-12-05). So fastboot and the serial console never share a cable: send the
  image with `fastboot boot` over a direct USB-C cable, then move the phone onto the
  adapter while the kernel starts. The earliest lines (bootloader, earlycon) are lost
  in the move; the kernel log from the console takeover on is what the adapter shows,
  and ramoops (7.5) covers the rest. The USB gadget link (4.2) is not available
  through this adapter either.

**The SBU pair carries either the UART or DisplayPort AUX, never both in one boot.**
That is the boot profile (`config.sh`), compiled into the DTB's `/chosen/bootargs`, so
changing it means rebuilding the kernel:

| `XXOS_BOOT_PROFILE` | Command line | What works |
|---|---|---|
| `serial` (default) | `earlycon=exynos4210,mmio32,0x10870000 console=tty0 console=ttySAC0,921600n8 tcpci_maxim.conf_sbu=1` | serial console from the first instruction; the Type-C driver leaves SBU on the UART, so no DP |
| `dp` | `console=tty0 tcpci_maxim.conf_sbu=0` | log on the screen only; SBU free for DP AUX |

Both add `clk_ignore_unused pd_ignore_unused printk.devkmsg=on bootconfig
mem_sleep_default=s2idle` and the
`xxos.*` keys our init reads (`root`, `device`, `profile`, `reset`). That
`tcpci_maxim.conf_sbu` selects the SBU routing is *assumed* from the mainline driver's
parameter; it is the knob the mainline DP work uses. First boots use `serial`
(*decision*).
`mem_sleep_default=s2idle` keeps a suspend to suspend-to-idle: firmware advertises PSCI
system suspend, but mainline has no Tensor sleep sequence and `deep` never woke on a
Pixel 9a (*reported*, Omamobile tegu notes). A reversible default (*decision*).

### 3.7 Brick-risk register: the plan's rules

The register from our zumapro survey (section 6) is binding for every step in this
document and in `FLASH-PLAN.txt` (*decision*). **N** steps are never done. **P** steps
are done only with the owner's explicit OK **at the time, each time**: an OK for one
step or one session does not carry over. Every fastboot line in `FLASH-PLAN.txt` names
its P number and "owner OK at the time", and `make-boot-images.sh` refuses to write a
plan with an untagged fastboot line, an erase, a format, anything on slot A, vbmeta, a
slot switch, `flashing` or `oem` (the last two are owner steps described here, not
plan lines).

Recovery baseline (*sourced*, survey section 6): **no USB-bootable BL1 is published
for zumapro**, so a broken boot chain cannot be recovered by anything public; a newer
bootloader can raise the BL1 anti-rollback level; and the device-unique partitions
(devinfo, efs, efs_backup, persist, modem_userdata, frp, misc, metadata, fips,
dram_train, klog, mfg_data, userdata) are in no factory image.

**Never:**

| # | Step |
|---|---|
| N1 | Flash any bootloader partition: `bootloader`, `abl`, `bl1`, `bl2`, `bl31`, `pbl`, `gsa`, `gsa_bl1`, `tzsw`, `ldfw`, `dpm`, `gcf`, `dram_train`. |
| N2 | Flash or fall back to a build older than the phone's anti-rollback floor, including leaving an older bootloader in the inactive slot. |
| N3 | `fastboot flashing lock` while any non-stock image is on the phone. |
| N4 | Write or erase devinfo, efs*, persist, modem_userdata, frp, fips, mfg_data or the partition tables. |
| N5 | Write any partition without a `_b` suffix (`userdata` only under P6), or anything on slot A. |
| N6 | Flash `vbmeta` (verification disabled or not), or set an `avb_custom_key`; this includes pmbootstrap's default flasher, which writes `vbmeta`. |
| N7 | Read or write secure-only registers (PMU and the like) through `/dev/mem`. |
| N8 | Use tokay's board id (`0x60a06`) or a tokay image on caiman; check `getvar product` first. |

**Owner OK each time:**

| # | Step | Risk |
|---|---|---|
| P1 | `fastboot flashing unlock` | wipes userdata |
| P2 | `fastboot oem uart enable` / `oem uart config 3000000` | persistent; only reversible while unlocked |
| P3 | `fastboot boot <img>` | writes nothing; the preferred first step |
| P4 | read-only `getvar` (product, unlocked, current-slot, slot versions, anti-rollback counters) | none, but talks to the phone; before P6 |
| P5 | back up the NV partitions (efs, efs_backup, modem_userdata, persist, modem_a/b, devinfo) with checksums | read-only, but needs a privileged environment on the phone; before any write |
| P6 | flash `boot_b`, `init_boot_b`, `vendor_boot_b`, `vendor_kernel_boot_b`, `dtbo_b` (and `userdata`, which M3 does not need) | recoverable with a factory image of the same or a newer build |
| P7 | make slot B active, or mark it successful (and switching back to A) | writes slot metadata in devinfo |
| P8 | `fastboot erase` of `init_boot`, `vendor_kernel_boot` or `dtbo` | untested on zumapro's ABL; we flash real images instead |
| P9 | equalise bootloader firmware across slots | only by sideloading the full stock OTA twice; may raise the anti-rollback floor |
| P10 | take an OTA or flash a newer factory image | raises the anti-rollback floor for good; changes the stock DTB and dtbo |
| P11 | restore stock with `flash-all` | only for a build at or above the current floor (P4) |

The survey's sources for each line are in its section 6. Where this document says
"owner OK at the time" it means this register.

### 3.8 Getting back to fastboot

A bring-up boot that hangs or resets must not leave the phone in a loop, or in stock
Android with our half-written state (*decision*):

- **Watchdogs.** ABL leaves the cluster watchdogs running; they reset the phone after
  about 60 s unless something pets them (*reported*, survey 3.2). Our mainline fragment
  builds the Exynos watchdog driver in (the build fails otherwise, 2.2), and the init
  pets every watchdog (4.1, step 5).
- **Reset mode.** The first thing our init does (4.1, step 0) is write the bootloader
  value `0x800000fc` to the reboot-mode cell of the MAX77779 PMIC's nvmem, through the
  kernel's nvmem sysfs file, and read it back. The mainline DT describes that cell as
  the `nvmem-reboot-mode` used for `reboot bootloader` (*sourced*,
  `zumapro-pixel-common.dtsi`). Any later reset, a watchdog bite or a panic included,
  should then land in fastboot (*assumed*: that ABL reads the cell after a watchdog
  reset as it does after `reboot bootloader`). The nvmem driver is built in so this can
  run before any module loads. `xxos.reset=keep` (`XXOS_RESET_MODE=keep`) leaves the
  cell alone. The secure reboot-mode register is never touched (N7).
- **By hand.** Hold Power about 30 s, or Volume Down + Power about 20 s (3.3). Wild OS
  Mobile found that a Pixel 6 only resets this way with the USB cable **unplugged** and
  Power held well over 30 s (*reported*). Try it once in stock Android before Boot 1.
- **Not over SSH.** `reboot bootloader` from an SSH shell hung another caiman; after a
  long black screen it fell back to stock on slot A (*sourced*, PR #1581). Reset by hand
  when fastboot is what you want.
- **A panic** restarts after 10 s (`panic=10` in our bootargs), so the log on the panel
  can be read or photographed first.

### 3.9 Sleep

The caiman images sleep in s2idle and nothing else. `make-rootfs.sh` installs four
files from `scripts/alarm/sleep/`, adapted from Omamobile's caiman package (MIT). None
has run on our phone; `scripts/alarm/test-sleep-hooks.sh` tests the hooks on the desk.

| File | What it does | Why |
|---|---|---|
| `10-sphenisca-sleep.conf` | s2idle only; no `deep`, no hibernation | `deep` never woke on a 9a (3.6), and systemd otherwise tries a refused sleep again in another mode |
| `sphenisca-cpuidle` | keeps the cores out of C2 during the sleep, then restores what it changed | on a 9a, C2 across s2idle sometimes never woke; 300 of 300 did without it (*reported*). Opt out: `/etc/sphenisca/cpuidle-keep-across-sleep` |
| `sphenisca-wifi` | unloads `brcmfmac` for the sleep | on another caiman the BCM4390's firmware could come back from D3 mute (*reported*) |
| `10-sphenisca-reboot-watchdog.conf` | a hung shutdown is reset after 1 min, not 10 | the hang above |

- **The Wi-Fi hook does nothing today**: our kernel has `CONFIG_BRCMFMAC=y`, and a
  built-in driver cannot be unloaded. If Wi-Fi is mute after a wake, build it as a module
  and the hook takes over.
- **Sleeping with the modem up is not proven.** Omamobile keeps automatic suspend off on
  the 9 Pro XL, where a sleep can lose the modem (*reported*, issue #1039). Test s2idle
  first without the modem, then with it, before the shell suspends by itself.
- **Drain to compare with.** Another caiman idled awake at about 500 mA: panel 30 to
  100 mA, modem about 50 mA (*reported*, 2026-12-21).

## 4. Minimal first-boot userland

### 4.1 The bring-up initramfs

`scripts/pixel/make-initramfs.sh` builds it from Debian 13 (trixie, the stable release
the design picks) arm64 packages, verified against the archive's signed `InRelease`
and unpacked without running package scripts or an emulator: static busybox, `modetest`
and `evtest` with their libraries, the xx-os `init`, `xxos-probe` and
`dp-hpd-bridge`, plus local firmware (2.1). Size on the desk (2026-12-05, without
real modules): 7.9 MiB lz4, 8.0 MiB with the Mali CSF firmware. The init
(`scripts/pixel/initramfs/init`):

1. mounts proc, sys, a RAM `/run`, devtmpfs (or tmpfs + `mdev` on a kernel without
   it), configfs, pstore;
   - then, before anything else (step 0 in the script): sets the PMIC reboot-mode cell
     to "bootloader" so a later reset lands in fastboot (3.8); if the nvmem device is
     not there yet it retries after the modules load;
2. sets every block device read-only unless the command line names it as root;
3. saves what the bootloader handed over (`/proc/cmdline`, `/proc/bootconfig`, DT
   model, `chosen` and `reserved-memory` nodes, pstore from the last boot);
4. loads modules: `/lib/modules/modules.load` then our second-stage list in order
   (downstream), or a modalias coldplug (mainline);
5. pets **every** watchdog (`/dev/watchdogN`, busybox `watchdog -T 30 -t 5`) and logs
   which ones. Stock Android pets them from `gs_watchdogd` (*sourced*, gs-common).
   - Mainline: the driver starts both cluster watchdogs at probe. The kernel pets them
     only until the device is opened (`WATCHDOG_HANDLE_BOOT_ENABLED`), and their sysfs
     `state` reads `inactive` meanwhile. So "pet only what is active", the earlier
     rule, would have let them bite (*sourced*, `s3c2410_wdt.c` and the watchdog
     core).
   - Downstream: Google's module stops the watchdog at probe; opening it starts it,
     and the init keeps it fed.
   - On the 8a, the cluster-0 watchdog reset the phone until something fed it
     (*reported*, macos-pixel8a).
   - If PID 1 or busybox dies, the phone resets after 30 s (*decision*: better than a
     silent hang).
6. brings up the gadget and the debug channel (4.2) and records which firmware the
   drivers asked for (`evidence/firmware`);
7. stays in RAM, or switches root per `xxos.root=` (4.3).

### 4.2 The debug channel before serial: USB gadget ACM + NCM

configfs gadget, Linux Foundation multifunction id `1d6b:0104`, functions `acm.usb0`
and `ncm.usb0`, bound to the first UDC. The phone is `172.16.42.1`, `udhcpd` hands
the desk `172.16.42.2`; a shell on the desk's `/dev/ttyACM0` and on telnet. Telnet
is unauthenticated, acceptable on a point-to-point USB link for M3 only (*decision*).
If the UDC is not `configured` after 20 s the init forces the USB role to device once.

Known risk (*sourced*): on the 9a, Google's own 6.1 kernel with a RAM-only userland
and a static PID 1 "never brought up USB"; the cause was not found. Others' mainline
boots of the 9a and the 9 do bring up USB NCM (*sourced*). That is why mainline boots
first.

### 4.3 Where the root lives

| Stage | Root | Touches storage | Use |
|---|---|---|---|
| A | the initramfs itself (`xxos.root=ram`) | nothing | M3 probes |
| B | a Debian ext4 image streamed over NCM into RAM (`xxos.root=usb`; on the desk `nc 172.16.42.1 5555 < root.img`), loop-mounted, `switch_root` to systemd | nothing | first systemd, compositor test in software |
| C | `userdata` formatted ext4 (`xxos.root=PARTLABEL=userdata`) | wipes stock Android's data; a fallback to slot A then wipes ours | M4 and later, owner's call (section 9) |

The 9 Pro has 16 GB RAM (*reported*; the 9 has 12 GB); a minimal Debian with river or sway and pixman is a few
hundred MB (*assumed*). Build the image on the desk with `mmdebstrap` (needs an
arm64 binfmt or `--variant=extract` plus a first-boot configure step).

### 4.4 What "a picture through normal Linux graphics" needs

Two levels, both count as Linux graphics for M3 only at level 2:

1. **Splash handoff (simpledrm).** The bootloader leaves the panel running from a
   framebuffer at `0xfac00000`. A `simple-framebuffer` node plus `CONFIG_DRM_SIMPLEDRM`
   gives a DRM device and, with `FRAMEBUFFER_CONSOLE`, the kernel log on the panel: a
   debug channel without serial or USB. Caveat: the 9, 9 Pro and 9a panels run in
   command mode, so writes show only when the DECON is triggered. Omarchy's 9a needed
   "ABL's simple framebuffer with a DECON trigger write" (*sourced*). On another
   caiman, DECON0's `TRIG_CON` (0x19470030) read `0x3070` after ABL, and writing
   `0x3061` made simpledrm show at 1280x2856, stride 5120, from 0xfac00000 (*sourced*,
   PR #1581). Our `decon_autorefresh_bit` makes the same change. The tokay
   mainline DT has the matching nodes commented out because enabling DECON0 resets the
   splash (*sourced*). The caiman DT has its simple-framebuffer (1280x2856) commented
   out too and instead enables DECON0 and DSIM0 with a `google,caiman-panel` driver
   that takes the panel over from the bootloader (*sourced*, commit `18cc4fa896`,
   2026-09-05). So on the 9 Pro, level 2 is the first picture. Still open: whether the
   bootloader adds a splash `reserved-memory` node to the downstream DT: the downstream driver supports a handover region found through
   `memory-region` (*sourced*, `exynos_drm_fb.c`), but no source DT names one, so the
   bootloader probably adds it at boot (*assumed*); the init records
   `reserved-memory` so the first boot answers this.
2. **The real display driver (KMS).** Mainline: `drm/exynos` DECON + DSIM + the
   panel driver, as the caiman DT (and the tokay DT, with the tk4 panel) already wire
   up (*sourced*). Downstream:
   `exynos-drm.ko` is a complete atomic KMS driver with dumb buffers, which is all a
   software-rendered wlroots compositor needs (*sourced* driver features; *assumed*
   that its Android-specific properties do not trip wlroots). Probe: `xxos-probe
   display` lists connectors with `modetest` and draws a pattern on the first
   connected one.

**Touch** does not need the AoC. On another caiman the controller (Synaptics S3908,
TouchComm v1) answered on `spi0.0` in the initramfs on 2026-12-17, five days before that
port could start the AoC at all (*sourced*, PR #1581). Our pinned driver agrees: a
missing negotiator is "not fatal" (*sourced*, `syna_tcm.c`). This page said the opposite
until 2026-12-26, from the stock design: there the bus negotiator hands the SPI bus
between the AoC and the AP over an AoC service (`tbn,mode = 2`, *sourced* mainline DT
and downstream defconfig `TOUCHSCREEN_TBN_AOC_CHANNEL_MODE=y`). With the AoC off, the AP
simply has the bus. The negotiation matters again once AoC firmware runs for audio and
sensors. The 9a also needed the touch rails sequenced through the PMIC before the
controller answered (*sourced*). Probe: `xxos-probe touch`.

**The monitor.** Two different mechanisms:
- Downstream: the DP driver ignores Type-C. Android's USB HAL copies `hpd`,
  `pin_assignment` and `orientation` from the Type-C DisplayPort alt mode in sysfs into
  the driver's `drm-displayport` sysfs group, and the driver drops notifications unless
  `exynos_drm.dp_enabled=1` (*sourced*, `UsbDpUtils.cpp` and `exynos_drm_dp.c`).
  `dp-hpd-bridge` does the HAL's job in 50 lines of shell. This answers the design
  doc's open question "whether the monitor appears as a connector without Android's USB
  service": it can, with that bridge (*sourced* mechanism, untested).
- Mainline: HPD is driven from the Type-C notification inside the kernel, DECON1 and
  DPP1 drive the second output. For the 9 Pro this is enabled in the pinned tree
  (`decon1`, `dp`, `dp_audio`; commits `89cb104f84`, 2026-09-17, and `4825ad5b46`,
  2026-10-18, DP audio), first written on `marcus/caiman-dp` (*sourced*, DT and
  commits). The 9 needs the same DT change (*assumed* small: same SoC nodes, same
  caimito display wiring).
- Debugging while docked: the dock takes the only USB-C port, so the gadget link is
  gone. Start the bridge and a delayed `xxos-probe dp` from the shell, unplug the desk,
  plug the dock, look at the monitor (the test pattern is the proof), plug the desk
  back and read `/run/xxos/evidence`. Needs a dock that powers the phone (PD
  pass-through).

## 5. Prior art on Tensor phones

| Project | Devices | Kernel | Status (date) | What it teaches | Mark |
|---|---|---|---|---|---|
| postmarketOS / Nura `google-tokay` | Pixel 9 | community mainline 7.1-rc2 | boots, simpledrm, USB net, touch and battery partial-to-yes (2026-06) | this exact phone boots mainline with USB | sourced |
| `Trijal08/kernel-mainline` | 9, 9 Pro, 9 Pro XL, 9a, Fold | mainline, zumapro | very active (2026-11-30): AoC audio, modem, camera, BT; caiman DT with DECON panel hand-off and DP | the tree to start from | sourced |
| `Rubanoxd/macos-pixel8a` | Pixel 8a (Tensor G3) | its own XNU-based kernel, not Linux | self-reported bring-up notes | a ~155 MB `fastboot boot` hung the bootloader, ~77 MB worked; the cluster-0 watchdog resets the phone until fed; the Mali CSF firmware from `/vendor/firmware` works with a non-Android driver. Facts only: its code is GPL-3.0 and none of it is used here | reported |
| Omamobile PR #1581 (open) | **9 Pro `caiman`** | mainline 7.3-rc6 with its own overlays | Hyprland session, touch, Panthor, Wi-Fi, BT, battery, sensors, LTE data; no sound, cameras, calls or SMS (2026-12-23) | our exact model: slot tries, `devinfo` 3.19, the splash trigger, touch without the AoC, the panel's brightness range | sourced |
| Wild OS Mobile | Pixel 6, OnePlus 6T | mainline, Debian trixie with Mobian packages | first alpha 2026-12-17 | release rules: signed index, health check before marking, one try for a new slot (`verified-boot-plan.md` 3.3). GPL-3.0: facts and ideas only, no code | sourced |
| Omamobile (until December: Omarchy Mobile) | 7 Pro (reference), 9a, 6 Pro, 7, 7a, 8a, 8 Pro, Fold | mainline 7.3 (`linux-omarchy-mobile`) | 9a: display, Panthor, touch, Wi-Fi, BT, audio, sensors, fingerprint; calls testing. 7 Pro: calls on a Verizon-network SIM (2026-11) | slot-B install of five images, AVB footers, the fallback that wipes userdata, firmware equalisation, `devinfo` marking, NV backups | sourced |
| `pixel6-mainline-nura` | Pixel 6 | M8's gs101 mainline | daily-usable: calls (VoLTE), SMS, MMS, data on Verizon and T-Mobile MVNOs, GPU (Panfrost), Wi-Fi, BT, sensors; poor standby (2026-10) | Exynos modem calls without Android; per-phone partition backups | sourced |
| Linaro `pixelscripts` / upstream gs101 | Pixel 6 (+ Pixel 10 targets) | upstream Linux | gs101 upstream since 6.8; BusyBox console, serial via USB-Cereal at 1.8 V | `fastboot stage` + `boot`, `oem uart` setup, DTB in vendor_boot | sourced |
| postmarketOS `google-raven` | Pixel 6 Pro | `linux-postmarketos-gs101` | display via simplefb only, touch yes | simplefb is the usual first picture | sourced |
| Google, "Build Pixel kernels" | Pixel 6 to 9a | GKI 6.1, plus android-mainline and 6.12 dev kernels for Pixel 6 only | factory-supported | build and flash recipe | sourced |
| Ubuntu Touch / Halium | Pixel 6 | Halium | port never finished | the Halium route has nothing on Tensor | reported |
| Droidian, Mobian, FuriOS | none found on Tensor | | | | reported (search) |

What did not work, as recorded: Google's 6.1 kernel with a non-Android PID 1 brought no
USB on the 9a; unfooted images; old slot firmware (`HCRX_EL2`); Plymouth crashing
without a console; falling back to stock with a Linux `userdata` (*all sourced*, 9a
notes). The Pixel 6 port's standby draw is about 600 mA (*sourced*): suspend is still
an open problem on every Tensor port.

## 6. Host setup (desk)

- Tools present on the desk: `fastboot`, `adb`, `mkbootimg`, `unpack_bootimg`,
  `avbtool`, `dtc`, `fdtoverlay`, `lz4`, `zstd`, `cpio`, `bsdtar`, `gpgv`, `readelf`,
  `debugfs`, clang.
  - In the work area, not installed (2026-12-05): `shellcheck` 0.12.0 under `tools/`,
    and the Debian archive keyring under `keyring/` (fingerprints checked). Point
    `DEBIAN_KEYRING` at it.
  - `mkdtboimg.py` from AOSP `libufdt`, fetched by commit into `tools/aosp/`
    (`docs/pixel-9-pro-stock-dt.md`); `make-boot-images.sh` runs it with
    `python3 -I` and checks the board id/rev it wrote with its `dump`.
  - Missing: `repo` (only for the AOSP manifest); `qemu-aarch64` (without it
    `make-initramfs.sh` skips the busybox applet check).
- **Build machine** (through the job scheduler; 2026-12-05): clang and
  `ld.lld` 19.1.7 (`/usr/lib/llvm-19/bin`, not on `PATH`), `flex`, `bison`, `bc`,
  `lz4`, `dtc`, `curl`, `gpg` and `dpkg-deb` are there. Not there, and not installed:
  `mkbootimg` (the scripts fall back to AOSP's copy in `tools/aosp/`, copied over),
  `avbtool` (a wrapper in the work directory runs `tools/aosp/avb/avbtool.py`) and
  `bsdtar` (`make-initramfs.sh` falls back to `dpkg-deb`). The first full caiman
  mainline build ran there on 2026-12-05 (`out/caiman/mainline-real/`, 7.5).
  Built again there on 2026-12-26 at the new pin `c3ce4bf6` (Linux 7.4.0-rc6), no
  warnings: caiman plain (`Image.gz` 14,006,436 bytes), caiman with
  `XXOS_HARDENING=1` (14,757,744 bytes), and tokay plain, which was built before USB
  storage was added to the config. The caiman plain build's initramfs, RAM-boot relink and
  boot images were made the same day (`out/caiman/mainline-2026-12-26/`, 7.5). Nothing
  at this pin has booted yet.
- Work area: `/media/Working-Storage/xxos-pixel` (`XXOS_PIXEL_WORK`), outside the
  repo. Builds and images go to `out/<device>/<track>/`. Expect tens of GB for the
  downstream tree with its toolchains (*assumed*), under 2 GB for a shallow mainline
  tree. The kernel builds run on the build machine, not the desk (*decision*,
  2026-12-05).
- The factory image (3.5) is in `factory/`. The Mali CSF firmware comes out of its
  `vendor.img` without root or a phone: `simg2img` if it is sparse, then `debugfs -R
  'dump /firmware/mali_csffw-r54p2.bin ...'`. It goes to its own directory under
  `firmware/`, never into git.
- Scripts, in order, all desk-only (`XXOS_DEVICE=tokay` for the 9):
  ```
  export XXOS_PIXEL_WORK=/media/Working-Storage/xxos-pixel XXOS_DEVICE=caiman
  scripts/pixel/fetch-kernel.sh mainline        # and: grapheneos
  scripts/pixel/build-kernel.sh mainline        # and: grapheneos
  FIRMWARE_DIR=$XXOS_PIXEL_WORK/firmware/caiman-cp1a.260505.005 \
      scripts/pixel/make-initramfs.sh mainline
  scripts/pixel/build-kernel.sh mainline ramboot   # relink with DTB + initramfs
  scripts/pixel/make-boot-images.sh mainline
  # -> out/caiman/mainline/images/{ramboot,slot-b}/ and FLASH-PLAN.txt,
  #    read and typed by a person, step by step, with the owner's OK (3.7)
  ```
  `XXOS_BOOT_PROFILE=dp` (3.6) before `build-kernel.sh` for the monitor boots.
  `XXOS_BUILD_NAME=<name>` keeps a second build of a track apart
  (`out/<device>/<name>/`).
- Tested without a kernel (2026-12-05): with a stand-in `Image.gz`, `Image-ramboot.gz`,
  DTB and `modules.dep`, `make-initramfs.sh mainline` and `make-boot-images.sh
  mainline` run for caiman and tokay. Each writes `ramboot/boot.img` (19,680 KiB) and
  the five `slot-b/` images, padded to their partitions (boot, vendor_boot,
  vendor_kernel_boot 64 MiB; dtbo 16 MiB; init_boot 8 MiB). The plans name only
  `_b` partitions and contain no erase, vbmeta or slot switch; `mkdtboimg dump` shows
  `0x60906`/`0x10000` (caiman) and `0x60a06`/`0x10000` (tokay). The script refused a
  kernel built for another boot profile, `LINUX_SLOT=a`, and a RAM-boot kernel whose
  initramfs had changed. `build-kernel.sh` ran on the build machine as far as the
  missing tools allowed (above).

## 7. First-boot plan

### 7.1 Does it need the adapter?

No step below needs serial unless a boot fails without bringing up USB or a picture.
A silent RAM boot costs nothing but a forced reset into fastboot (3.8); a silent slot-B
boot costs its tries and falls back to an untouched stock Android (3.3). So: Boots 1
to 3 can run before the USB-Cereal arrives; Boot 4 (downstream) is the one most likely
to need it (4.2). Owner decides whether to start before it arrives (section 9). When it
arrives: 3.6 (1.8 V, never 3.3 V; P2 to enable it; host at 3,000,000 then 921,600;
flip the plug if silent), and three short USB-C cables so the adapter is not
replugged.

### 7.2 Steps

Each step: what to do, go/no-go, rollback. Every phone step is a P step of the
register (3.7) and waits for the owner's OK at the time; N steps never happen. "Fallback
slot" = slot A, stock Android.

**Desk 1. Build (no phone). ~3 h, mostly waiting.**
Fetch and build both kernels, the RAM-boot kernel, both initramfs and image sets.
Google's factory image for the installed build is already downloaded and verified
(3.5); it gave the header values, the firmware, the stock DT
(`docs/pixel-9-pro-stock-dt.md`) and the way back.
*Go:* `build-kernel.sh` config checks pass; `ramboot/boot.img` under 64 MiB, the
`slot-b/` images and `FLASH-PLAN.txt` exist, and the plan passed its own check.
*No-go:* the downstream fragment does not reach GKI (fix the build first; mainline can
still go ahead). *Rollback:* none needed.
Mainline done 2026-12-05 (`out/caiman/mainline-real/`): both config checks passed (and
the RAM-boot one), the RAM-boot image is 24,688 KiB, the plan passed its check, footers
and dtbo as in 7.5. Done again 2026-12-26 at the new pin
(`out/caiman/mainline-2026-12-26/`): the same checks passed, the RAM-boot image is
24,912 KiB. Downstream not built yet.

**Bench 0. Unlock and inventory. ~1 h.**
In stock Android enable OEM unlocking; note the build (CP1A.260505.005 on
2026-12-05). Bootloader, read-only (P4): `fastboot getvar all` saved to a file
(product, slot flags, `version-bootloader`, `unlocked`, anti-rollback counters if
shown). Unlock (P1; wipes stock Android's data; set it up again minimally, no
accounts). Done 2026-12-05: `getvar` shows only the current slot's bootloader
version, and slot B is marked unbootable (3.3). Slot B's version is still unknown; it
is not needed for a RAM boot and must be settled before slot B boots (T4, 3.3: P4,
then P9 with the owner's OK if it cannot be read or differs).
*Go:* unlocked, stock Android boots on slot A, the inventory saved.
*No-go:* OEM unlocking greyed out (carrier lock); stop. *Rollback:* none needed.

**Bench 1. Serial, when the adapter is here. ~15 min.**
P2 (3.6): `fastboot oem uart enable`, `fastboot oem uart config 3000000`. Host at
3,000,000, 1.8 V. *Go:* bootloader text on `fastboot reboot-bootloader`. *No-go:*
silent: flip the plug; still silent, check the switch is on 1.8 V. *Rollback:* the
setting stays until turned off while unlocked.

**Boot 1. Mainline, RAM boot, RAM root, display by simplefb. ~1 to 2 h.**
P3: `fastboot boot out/caiman/mainline-2026-12-26/images/ramboot/boot.img` (step 2 of
`FLASH-PLAN.txt`; written out in 7.5). Writes nothing; slot A stays active.
*Go:* the desk sees `1d6b:0104`, `/dev/ttyACM0` and an NCM link; shell at
`172.16.42.1`. `/run/xxos/init.log` says the reboot mode was set (3.8) and which
watchdogs it is petting; the phone stays up past a minute (a reset after about 30 s
means one is not fed). Then `xxos-probe display` (a pattern on the panel) and
`xxos-probe touch`. Collect evidence (`xxos-probe collect`); `evidence/firmware` shows
whether Panthor found its firmware, and the saved `chosen` node that the kernel ran
with our DT (its `bootargs` carry `xxos.device=`).
*No-go:* the bootloader refuses or hangs on the transfer: note the size, do not retry
bigger. The kernel starts (serial) but has no USB: read the log. Nothing at all:
Boot 1b. *Rollback:* hold the keys (3.8) into fastboot, or a reset lands there by
itself; `fastboot reboot` boots stock Android, untouched.

**Boot 1b. Only if the RAM boot fails: mainline on slot B. ~1 h.**
P4 checks, then P6: step 3 of `FLASH-PLAN.txt`, the five `_b` images (3.1). Then P7:
make slot B active and reboot (step 4), each with the owner's OK at the time. Slot B's
bootloader must equal A's (T4, 3.3; read it, or P9 first, never N1). Slot B is marked
unbootable today; the P7 switch is what gives it tries (3.3).
*Go:* as Boot 1. *No-go:* back in fastboot (`bootfailure`): check footers and header
values (3.2), the DTB's `/soc_compatible` against the chip (`getvar` or the stock DT),
the dtbo id. No erase (P8) as a fix: it is untested on zumapro. Black screen and no
USB: wait for serial. *Rollback:* make slot A active again (P7), reboot; stock Android
untouched.

**Boot 2. Mainline, Debian root in RAM (`xxos.root=usb`). ~2 h.**
Rebuild the RAM-boot kernel with `XXOS_ROOT=usb` and boot it as in Boot 1 (P3), if
`make-boot-images.sh` accepted its size; else reflash `vendor_kernel_boot_b` (P6) and
boot slot B. Stream the
Debian image; systemd comes up; start river (or sway) with the pixman renderer on the
panel.
*Go:* a compositor on the panel, touch moves the cursor or taps. *No-go:* systemd
fails: read the journal over NCM; compositor fails: test with `modetest` and
`weston --backend=drm --renderer=pixman` to separate driver from compositor problems.
*Rollback:* as Boot 1.

**Boot 3. Mainline, the monitor. ~2 h.**
The caiman DT in the pinned tree already enables DP (4.4); nothing to merge. Rebuild
with `XXOS_BOOT_PROFILE=dp` (3.6: SBU goes to DP AUX, so no serial in this boot) and
RAM-boot it (P3). Dock with PD pass-through and a monitor; procedure in 4.4. On tokay,
the DP nodes must be added to its DT first.
*Go:* the monitor shows the test pattern, `card*-DP-*` reads `connected`, and the
compositor puts an output on it. That plus Boots 1 and 2 is the M3 exit test.
*No-go:* evidence shows the alt mode entered but no link: hand to serial and the DP
branch's debug variant. *Rollback:* unplug; as Boot 1.

**Boot 4. Downstream 6.1 (GrapheneOS tree), RAM root. ~2 to 4 h.**
No RAM boot for this track (its DTB is Google's, from Kleaf). `FLASH-PLAN.txt` of the
`grapheneos` track: P6, the five `_b` images (Kleaf's `vendor_kernel_boot` and
`dtbo`, our initramfs in `vendor_boot`), then P7 to slot B. Then the same probes, and
`dp-hpd-bridge` for the monitor.
*Go:* USB channel up, `exynos-drm` draws on the panel, touch events, the monitor
connects through the bridge. *No-go:* no USB (the 9a result): wait for serial, then
read the boot from `ttySAC0`. *Rollback:* as Boot 1.

**Decide.** Write the M3 result into the design doc: which kernel passed which part
of the gate, with the evidence tarballs kept off the repo.

Before any write beyond the five slot-B images (e.g. formatting `userdata` for
Stage C), back up (P5) `efs`, `efs_backup`, `modem_userdata`, `persist`, `devinfo`,
`metadata`, `modem_a`, `modem_b` read-only over NCM (`dd` from the RAM shell) with
SHA-256 sums, kept off the phone and out of git; they hold the IMEI and radio
calibration that no factory image restores (*sourced*, both Tensor ports).

### 7.3 Time

| Block | Estimate |
|---|---|
| Desk 1 (fetch, two builds, images, factory images) | 3 h, about 1 h hands-on |
| Bench 0 + 1 | 1.5 h |
| Boots 1 to 3 (mainline to M3) | 1 to 2 days; DP is already in the caiman DT |
| Boot 4 (downstream) | half a day with USB; 1 to 2 days more if it needs serial |
| Total to the M3 decision | about one working week (*assumed*) |

### 7.4 Parts

| Part | Why | Status |
|---|---|---|
| USB-Cereal (or equivalent 1.8 V SBU UART breakout) | serial console for silent failures | on order |
| USB-C DisplayPort alt-mode adapter or dock **with PD pass-through** | the monitor test; must be DP alt mode, not DisplayLink (DisplayLink is a USB graphics device and proves nothing about DP) | to buy |
| Monitor with DP or HDMI input matching the adapter | | have (assumed) |
| 3 short USB-C cables | keep the Cereal's connectors from wear | to buy |
| USB-C PD charger, 45 W or more | powers dock and phone during the monitor test | have (assumed) |
| A USB 3 C-to-C or C-to-A data cable for the desk | the gadget link | have (assumed) |

### 7.5 Runbook: the first RAM boot (Boot 1)

The steps for Boot 1, written out. Every phone command carries its register id
(3.7) and runs only with the owner's OK at the time. The phone shell commands run on
our RAM-only kernel; they write nothing to storage (the init sets every disk
read-only, 4.1). Nothing here makes a slot active, flashes or erases.

**Image.** `out/caiman/mainline-2026-12-26/images/ramboot/boot.img` in the work area,
25,509,888 bytes (24,912 KiB; the limit is 64 MiB), built 2026-12-26 on the build
machine: mainline pin `c3ce4bf6` (Linux 7.4.0-rc6), serial profile, RAM root, reset
mode on, `mem_sleep_default=s2idle`, `panic=10` (3.8), Panthor's firmware from
linux-firmware. SHA-256
`18ae7f3c49b8052112bd9f317ff871cdcc5fe5dd5c89cc2e6a3b7181d1aa26e7` (also in
`images/SHA256SUMS`; check it on the desk before step 2). AVB footer: rollback index
1777939200 and security patch level 2026-05-05, equal to stock's (3.2); signed with
our RSA-2048 test key, not stock's RSA-4096 one, which an unlocked phone accepts
(3.2).

**Before (desk, no phone).**
- The desk is ready: `fastboot` works; a serial terminal is at hand
  (`picocom`); the desk's network manager leaves a new USB network interface alone or
  runs DHCP on it; the firewall lets the phone reach port 5556 on the desk.
- Whether to use the serial adapter this time (3.6). It cannot carry fastboot or the
  gadget link, so a boot is either **on the direct cable** (shell, NCM, evidence; no
  serial) or **on the adapter** (serial log; no shell). First attempt: direct cable.
  Second attempt, only if the first shows no USB: the adapter, which needs Bench 1
  (P2) done.

**1. Into fastboot.** Phone off, then hold Volume Down + Power until the bootloader
screen. Direct USB-C data cable to the desk.

```
fastboot getvar product        # P4, owner OK at the time: must say caiman (N8)
fastboot getvar unlocked       # P4, owner OK at the time: must say yes
fastboot getvar current-slot   # P4, owner OK at the time: must say a
```
*Stop* on anything else.

**2. The RAM boot.**
```
fastboot boot /media/Working-Storage/xxos-pixel/out/caiman/mainline-2026-12-26/images/ramboot/boot.img   # P3, owner OK at the time
```
`fastboot` should print `Sending 'boot.img'`, `OKAY`, then `Booting`, `OKAY`. If the
transfer stalls or the bootloader hangs: note the size, hold the keys (step 6), do not
retry with anything bigger (a ~155 MB `fastboot boot` hung a Pixel 8a's bootloader,
section 5).

For the adapter attempt only: as soon as `Booting OKAY` shows, move the phone from
the cable to the adapter, host at 3,000,000:
```
picocom -b 3000000 /dev/ttyUSB0     # desk only; the CP2102N's device name is assumed
```
and when the text turns to garbage after `printk: console [ttySAC0] enabled`, quit
and reopen at 921,600 (3.6). The bootloader and earlycon lines are lost in the move.

**3. What success looks like.**

*On the screen.* The bootloader's splash (the unlocked warning, then the logo) does
not go black: the DT keeps DECON0 refreshing from the splash buffer at `0xfac00000`
and simpledrm takes it over (4.4). With `console=tty0` the kernel log then scrolls
over it in the framebuffer console (*assumed*: fbcon on simpledrm on this panel is
untested). A black screen alone is not a failure; check the desk first.

*On serial* (adapter attempt), after the console takeover: the kernel log, then our
init's lines, each prefixed `xxos:`, in this order:
```
xxos: devtmpfs mounted
xxos: reboot mode set to bootloader in <nvmem>: a reset lands in fastboot
xxos: evidence in /run/xxos/evidence
xxos: mainline modules coldplugged
xxos: petting watchdog0 (<identity>)
xxos: petting watchdog1 (<identity>)
xxos: gadget bound to <udc>
xxos: bring-up shell ready, root=ram
```
`no MAX77779 nvmem yet; retrying after the modules` before the module line is fine;
`no MAX77779 nvmem: a reset retries this boot` after it means a later reset boots
stock Android on slot a instead of fastboot (harmless, 3.3).

*On the desk* (direct cable), within about 30 s: `lsusb` lists `1d6b:0104`
("xx-os bring-up (caiman)"), `/dev/ttyACM0` appears, a new network interface gets
`172.16.42.2`. Then a shell:
```
telnet 172.16.42.1        # desk only; or: picocom /dev/ttyACM0
```
No USB after a minute: wait, then step 6 and the adapter attempt. A reset after
about 30 s or 60 s means a watchdog is not fed: that is evidence for T5 (step 5),
not a reason to retry blindly.

**4. What to read (phone shell, read-only).**
```
cat /run/xxos/init.log
cat /proc/cmdline                       # our bootargs: xxos.device=caiman ... s2idle
cat /run/xxos/evidence/dt-chosen        # what /chosen held
cat /run/xxos/evidence/firmware         # did Panthor load arm/mali/arch11.8/mali_csffw.bin
cat /sys/power/mem_sleep                # [s2idle] expected
xxos-probe display                      # a test pattern for 10 s
xxos-probe touch                        # 15 s of touch events (no AoC needed, 4.4)
xxos-probe collect
```
Then fetch the evidence, desk first:
```
nc -l -p 5556 > ev-boot1.tgz            # desk (openbsd nc: nc -l 5556)
nc 172.16.42.2 5556 < /run/xxos/evidence.tar.gz   # phone
```
Keep the tarballs in the work area, out of git.

**5. T5: watchdogs and ramoops.**
- *Watchdogs.* Both cluster watchdogs exist and are fed:
  ```
  ls /sys/class/watchdog/                               # watchdog0 watchdog1
  cat /sys/class/watchdog/watchdog*/identity /sys/class/watchdog/watchdog*/timeout
  ps | grep '[w]atchdog'                                # two busybox watchdog processes
  ```
  and the phone stays up for five minutes.
- *ramoops is live.* The stock and mainline DTs both reserve `0xfd3ff000`, 4 MiB
  (2 MiB console, 2 MiB pmsg). Check that this kernel took it:
  ```
  dmesg | grep -i -E 'ramoops|pstore'
  grep -i ramoops /proc/iomem
  zcat /proc/config.gz | grep -E 'PSTORE|RAMOOPS'
  ```
- *ramoops survives a reset* (P3 session, owner OK at the time; it resets the phone,
  nothing is written to storage). Stop the petting so the watchdog bites:
  ```
  echo "xxos T5 marker $(date)" > /dev/kmsg
  killall -9 watchdog                   # P3 session, owner OK at the time: resets in ~30 s
  ```
  `-9`, not a plain `killall`: on SIGTERM busybox `watchdog` writes the magic close
  character, and a driver that honours it stops the watchdog instead of letting it
  bite (*sourced*, busybox and the watchdog core). If nothing happens in a minute,
  the watchdog was stopped: note it, `reboot`.
  The reset should land in fastboot (3.8, *assumed* for a watchdog reset). Then RAM-boot
  the same image again (step 2, P3, owner OK at the time) and read the last boot:
  ```
  ls /run/xxos/evidence/pstore/
  grep 'xxos T5 marker' /run/xxos/evidence/pstore/console-ramoops*
  ```
  The marker there means ramoops survives a watchdog reset with this bootloader in the
  loop (*reported* for zumapro, *unverified* here: ABL has its own ramoops code,
  `docs/pixel-9-pro-stock-dt.md` section 10). If the reset boots stock Android
  instead, the reboot-mode cell was not honoured after a watchdog bite: that is the
  finding. Put the phone back in fastboot (step 6) and RAM-boot again; stock Android
  writes its own ramoops, so the marker is likely gone for that try.
- Not done yet: a "dead-man" boot parameter that stops petting on purpose after N
  minutes. The `killall` above is the manual version.

**T6 (the bootloader's command line) is not testable on a RAM boot.** Our built-in DT
carries `/chosen/bootargs`, so the kernel's command line is ours whatever the
bootloader merged (3.1). It needs a slot-B boot with a harmless marker in
`vendor_boot`'s command line (P6), with `/proc/cmdline` and `evidence/dt-chosen`
compared afterwards. The evidence of this boot records both anyway.

**6. The way back.**
- From the shell: `reboot` (P3 session, owner OK at the time). The init set the reset
  mode, so this should land in fastboot.
- Hung, black or looping: hold Power about 30 s, or Volume Down + Power about 20 s,
  into fastboot (3.8).
- Then:
  ```
  fastboot reboot     # P3 session, owner OK at the time: boots slot a, stock Android
  ```
  Slot a is still the active slot; nothing was written; stock Android comes up as it
  was. Do not `set_active`, flash or erase anything to "fix" a RAM boot (P6 to P8 are
  their own decisions).

## 8. Risks, updated

1. **A fallback to the Android slot wiping a Linux `userdata`.** Seen twice on the 9a.
   Mitigated in M3 by keeping the root in RAM; becomes real at Stage C. Needs a
   decision on marking the Linux slot successful (a `devinfo` write) before then.
2. **The downstream kernel not bringing up USB without Android's init.** One recorded
   failure on the 9a, cause unknown. Mitigated by booting mainline first and by serial.
3. **Touch once the AoC runs.** Touch works without the AoC (4.4), so it is no longer a
   risk for Boot 1. It comes back when AoC firmware is loaded for audio and sensors: the
   bus negotiator then shares the SPI bus, and firmware and driver versions must match.
   The 9 Pro's controller is a Synaptics TCM (`synaptics_tcm_touch`, *reported*, read
   from the phone).
4. **DisplayPort on caiman unproven.** Mainline DP for the 9 Pro is in the pinned tree
   (4.4); downstream needs the HAL bridge. Nobody has reported a monitor on a 9 Pro
   under Linux yet; Omamobile's caiman port has only a research plan for it. On tokay
   the DT change is still to do.
5. **Slot firmware mismatch and anti-rollback.** Old firmware on the Linux slot broke
   the 9a's boot; a downgrade could brick, and zumapro has no USB rescue. Check
   versions (P4); equalise upward only and only through the full OTA (P9), never by
   flashing bootloader partitions (N1, N2). RAM boots run on slot A's firmware and
   avoid the question.
6. **The kernel base is a small community's tree.** Mainline G4 work is a few people,
   largely tool-generated and not upstream. Fork risk if they stop; licence-clean (GPL) but
   upstreaming our own fixes may be hard.
7. **Irreversible per-phone data** (`efs`, `persist`, `devinfo`): one mistyped
   partition name. Mitigated by suffixed names only, the read-only guard in the init,
   and backups before any wider write.
8. **Google's source drying up.** Confirmed for the AOSP kernel manifest (frozen
   2025-06). GrapheneOS's tree and mainline are the live sources.
9. **Voice on the Exynos 5400 and Verizon** (design risk 1): still the M5 gate, but
   prior art on Exynos 5123 (Pixel 6) and the Pixel 7 Pro now shows calls without an
   Android container. This argues for re-evaluating design section 6 (modem through a
   Halium container) after M3.
10. **A watchdog resetting a good boot.** The 8a port saw the cluster-0 watchdog reset
    the phone until something fed it (*reported*). Mitigated: the mainline fragment
    builds the Exynos watchdog in, and the init opens and pets every watchdog
    (4.1). If the init dies, the phone resets 30 s later, which is the intent.
11. **The RAM-boot size limit.** A ~155 MB `fastboot boot` hung an 8a's bootloader
    (*reported*). Mitigated by the unpadded `ramboot/boot.img` and the 64 MiB hard
    limit in `make-boot-images.sh` (3.4). The G4's limit is unknown.
12. **Firmware versions.** The mainline track's Mali CSF file is now the one
    linux-firmware publishes for Panthor (`arm/mali/arch11.8/mali_csffw.bin`, pinned
    commit and SHA-256 in `config.sh`); the GPU firmware the downstream kernel expects
    comes from the GrapheneOS tree's driver (stock CP1A ships r54p2). Panthor's
    `google,zuma-mali` data is shared with zumapro and its SLC partition is left out
    for bring-up; `evidence/firmware` from Boot 1 settles whether it loads. A mismatch
    costs the GPU, not the boot.

## 9. Decisions for the owner

1. **Accept the two-kernel M3, mainline first** (section 0). It amends design section 7
   ("Google's 6.1 Pixel kernel") and, if mainline passes, sections 5 and 6.
2. **Start Boots 1 to 3 before the serial adapter arrives**, or wait. Recommended:
   start; the failure mode is a fallback to an untouched stock Android.
3. **Slot B is Linux, slot A stays stock** (decided; the scripts have no other
   option). Stock Android CP1A.260505.005 on `_a` is the fallback and the firmware
   source. Recommended: take no Android update during M3 (P10), so the firmware, the
   anti-rollback floor and the header values stay the ones read here.
4. **When the root moves to `userdata`** (Stage C): it costs stock Android's data and
   needs the slot-marking decision. Recommended: not before M4.
5. **Whether to mark the Linux slot successful by writing `devinfo`**, with a tool and
   procedure modelled on Omarchy's (dry run, one-byte diff, read-back). Recommended:
   decide at M4, not in M3. The byte is now known for caiman: another person's phone
   went from `0x14` to `0x16` at `0x35` and stayed on B (`verified-boot-plan.md` 3.3).
6. **Buy:** a DP alt-mode adapter or dock with PD pass-through (not DisplayLink) and
   three short USB-C cables. Install on the desk: `debian-archive-keyring` and
   `shellcheck` (copies sit in the work area meanwhile), and `repo` if the AOSP
   manifest is wanted.
7. **Unlock the 9 Pro.** Done 2026-12-05: the saved `getvar unlocked` says `no` before
   and `yes` after (3.5). 7.5 step 1 reads it again (P4) before the first RAM boot.
8. **Which Mali firmware the mainline GPU gets.** Now the linux-firmware file
   `arm/mali/arch11.8/mali_csffw.bin` at a pinned commit, fetched into the work area
   at build time with its SHA-256 checked and never committed (*decision*, research
   T8; reversible: `MALI_CSF_FW_SRC=mali_csffw-r54p2.bin` with `FIRMWARE_DIR` brings
   back the stock file).
9. **Whether tokay stays maintained.** The scripts keep it selectable
   (`XXOS_DEVICE=tokay`) at little cost. Recommended: keep it until M3 passes on the
   9 Pro, then decide.
10. **Build tools on the build machine**: settled, they are there (section 6).
11. **The register's P steps** (3.7), each at the time: P1 unlock, P2 serial, P3 the
    first RAM boot; P6 and P7 only if the RAM boot fails or for the downstream track.
12. **The reset-mode write** (3.8): the init writes the PMIC's reboot-mode cell on
    every bring-up boot by default. Recommended: keep it, so a hang ends in fastboot;
    `XXOS_RESET_MODE=keep` turns it off.

## 10. Sources

- Google, Build Pixel kernels: https://source.android.com/docs/setup/build/building-pixel-kernels
- Google factory images: https://developers.google.com/android/images (row "16.0.0 (CP1A.260505.005, May 2026)" for caiman); the zip https://dl.google.com/dl/android/aosp/caiman-cp1a.260505.005-factory-28248db3.zip , SHA-256 `28248db36a623fc4713c2479e08f879be68fcf69e6d8bef3655caf6940c183d3`
- Google, vendor boot partitions: https://source.android.com/docs/core/architecture/partitions/vendor-boot-partitions
- Kernel manifest, caimito branch: https://android.googlesource.com/kernel/manifest/+/refs/heads/android-gs-caimito-6.1-android16
- Caimito device kernel (BUILD.bazel, DTs, module lists): https://android.googlesource.com/kernel/devices/google/caimito/ and `.../zumapro/`, `.../zuma/`; board ids from `dts/zumapro-caiman-mp.dts` and `dts/zumapro-tokay-mp.dts` at commit `38a058681d6cefbb95200dc8a5348939773eb9d6`
- Partition sizes: https://android.googlesource.com/device/google/caimito (commit `6f455bcfcb5e`) and https://android.googlesource.com/device/google/zumapro (commit `0c136391ead2`, `BoardConfig-common.mk`)
- GKI defconfig on that branch: https://android.googlesource.com/kernel/common/+/refs/heads/android-gs-caimito-6.1-android16/arch/arm64/configs/gki_defconfig
- Kleaf kernel config docs: https://android.googlesource.com/kernel/build/+/refs/heads/android-gs-caimito-6.1-android16/kleaf/docs/kernel_config.md
- Samsung display driver (`exynos_drm_drv.c`, `exynos_drm_dp.c`, `exynos_drm_fb.c`): https://android.googlesource.com/kernel/google-modules/display/samsung/
- Pixel USB HAL, DisplayPort (`UsbDpUtils.cpp`): https://android.googlesource.com/platform/hardware/google/pixel/+/refs/heads/main/usb/
- zumapro BoardConfig: https://android.googlesource.com/device/google/zumapro/+/refs/heads/android15-security-release/BoardConfig-common.mk
- GrapheneOS build and CLI install: https://grapheneos.org/build , https://grapheneos.org/install/cli , https://gitlab.com/grapheneos/kernel_pixel_6.1
- postmarketOS / Nura wiki, Pixel 9: https://wiki.postmarketos.org/wiki/Google_Pixel_9_(google-tokay) ; Tensor G1, G4 and Pixel 6 Pro pages on the same wiki
- Mainline G4 tree: https://github.com/Trijal08/kernel-mainline (branch `zumapro-google-caimito`, commit `c3ce4bf6ee24` read 2026-12-26, before that `9b8a7eeda5a2` of 2026-11-30: `arch/arm64/boot/dts/exynos/google/zumapro-caiman.dts`, `drivers/gpu/drm/panthor/panthor_fw.c`, `drivers/watchdog/s3c2410_wdt.c`, `drivers/watchdog/watchdog_dev.c`; caiman commits `18cc4fa896`, `89cb104f84`, `4825ad5b46`); DP: https://github.com/marcusramberg/linux-mainline (branch `marcus/caiman-dp`, commit `11dc6858fc26`); tokay fork: https://github.com/orgwithsomething/linux-zumapro
- macos-pixel8a (Pixel 8a bring-up, self-reported; facts only, no code used): https://github.com/Rubanoxd/macos-pixel8a
- Omarchy Mobile: https://github.com/derekross/omarchy-mobile (`docs/DEVICES.md`, `device/tegu/NOTES.md`, `device/tegu/device.conf`); kernel https://github.com/derekross/linux-omarchy-mobile
- Omamobile (the same project, renamed): https://github.com/omamobile/omamobile (read at `44633f1e`, 2026-12-26); the caiman port: pull request #1581, commit `78be360a` (`device/caiman/NOTES.md`, `packages/omamobile-device-caiman/`)
- Wild OS Mobile: https://github.com/wildorigins/wildos-mobile (commit `53baaea`; GPL-3.0, no code used)
- Pixel 6 mainline port: https://github.com/TheNoswad/pixel6-mainline-nura (README, INSTALL.md)
- Linaro pixelscripts: https://gitlab.com/LinaroLtd/googlelt/pixelscripts (README, Makefile)
- Our zumapro survey (2026-12-05, in the Sphenisca-Regia research area, not in this
  repo): section 3.2 (how ABL picks the DTB), section 4 (serial: WoodenWillis's seL4
  notes and Tensor-mainline commit `7553ceb94692`), section 6 (the brick-risk register,
  with a source per line). Facts only; no code from the projects it covers.
- Our read of the stock images: `docs/pixel-9-pro-stock-dt.md`
- systemd kernel requirements: https://github.com/systemd/systemd/blob/main/README
- Pixel 6 upstream talk (W. McVicker, 2025): https://www.youtube.com/watch?v=ctF8cFCQOPo
