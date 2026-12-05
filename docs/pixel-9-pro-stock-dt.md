# Pixel 9 Pro (`caiman`) stock device tree and boot images, read offline

Read on 2026-12-05 from the verified factory image already in the work area, never from a
phone. This file records facts only: no blobs, no whole decompiled files. Claim marks as in
`docs/pixel-9-bringup.md`: *sourced* (read here from the stock files, or from a named
source file), *reported* (someone else's notes, not checked), *assumed* (inference).

## 1. Inputs and tools

Stock build `caiman` 16.0.0, bootloader `ripcurrentpro-16.4-14791556`, baseband
`g5400c-251201-260127-B-14784805` (*sourced*, `android-info.txt`, which also says
`require board=ripcurrentpro|ripcurrent24|caiman|komodo|tokay`).

| Image | SHA-256 |
|---|---|
| `boot.img` | `77452227dfe889ffff088fe09f0fdf3dcd40458b19369e3a484e9aeee9e24cb4` |
| `init_boot.img` | `7fdebdcf22050e06942fcdfc50cafc3ab5634fb9c32d89c4f35c1453d722269d` |
| `vendor_boot.img` | `f72c0001eeed6c4bca17d72d97395dc4f8c8ac0b60f35d3c9854e03559e242ce` |
| `vendor_kernel_boot.img` | `ad23cd10ac40004efe8600f358ff7cd67824012c165d5c12ac9ad4e36ca2b746` |
| `dtbo.img` | `486f51385846e372b54dcc7010278e1aa70eb78cb50c1b0c1d6fdc50fe6ebe5e` |
| `bootloader-caiman-ripcurrentpro-16.4-14791556.img` | `822b1c33c19bac96365376a228d730e02e74ab5b9741d0c213258d779e014f57` |

Tools, fetched by commit (shallow) into `$XXOS_PIXEL_WORK/tools/aosp/`, run from there with
`python3 -I`:

| Tool | AOSP project | Commit |
|---|---|---|
| `unpack_bootimg.py`, `mkbootimg.py` | `platform/system/tools/mkbootimg` | `d2bb0af5ba6d3198a3e99529c97eda1be0b5a093` (2025-03-02) |
| `mkdtboimg.py` (`utils/src/`) | `platform/system/libufdt` | `9b70f594cf149c7c73989c78f03d210f8aa1c1f6` (2025-03-03) |
| `avbtool.py` | `platform/external/avb` | `761178607206f4cb2af79ed9eec52d8cbd814adb` (2025-03-13) |

`dtc`/`fdtget` 1.8.1 from the host. The concatenated base DTBs were split at each FDT
header by a 20-line script of our own (`tools/own/split_dtb.py` in the work area).

## 2. The boot images

All four are header version 4, page size 0x800 for the vendor images (*sourced*,
`unpack_bootimg`).

- **`boot`**: kernel only (16,577,818 bytes), no ramdisk, empty cmdline, no OS version.
- **`init_boot`**: no kernel, generic ramdisk (2,649,356 bytes), OS 16.0.0, patch 2026-05.
- **`vendor_boot`**: **dtb size 0** (the stock DTB is not here). Two vendor ramdisks:
  `00` type 1 (platform, 23,322,930 bytes) and `01` type 0 named `16K` (16,872,703 bytes).
  Bootconfig of 77 bytes: `androidboot.load_modules_parallel=true`,
  `androidboot.boot_devices=13200000.ufs`. Vendor cmdline (excerpt):
  `earlycon=exynos4210,0x10870000 console=ttySAC0,115200 androidboot.console=ttySAC0
  printk.devkmsg=on … cgroup.memory=nokmem … swiotlb=noforce disable_dma32=on … bootconfig`.
  Load addresses: kernel 0x10008000, ramdisk 0x11000000, tags 0x10000100, dtb 0x11f00000.
- **`vendor_kernel_boot`**: empty cmdline, **dtb size 3,089,930** at 0x11f00000, one vendor
  ramdisk (type 1, 6,508,887 bytes, the early modules), bootconfig 0.

So the stock base DTB lives in **`vendor_kernel_boot`**, not `vendor_boot` (*sourced*). This
matches the survey §3.2 and Omamobile's tegu notes (*reported* there, now *sourced* for
caiman).

## 3. Base DTBs and `/soc_compatible`

The `vendor_kernel_boot` dtb section is eight FDTs back to back (*sourced*):

| # | Offset | Size | Root `compatible` | `/soc_compatible` children |
|---|---|---|---|---|
| 0 | 0x0 | 385,189 | `google,zuma` | `A0_FOPLP` |
| 1 | 0x5e0a5 | 385,181 | `google,zuma` | `A0_IPOP` |
| 2 | 0xbc142 | 386,049 | `google,zuma` | `B0_FOPLP`, `B1_FOPLP` |
| 3 | 0x11a543 | 386,033 | `google,zuma` | `B0_IPOP`, `B1_IPOP` |
| 4 | 0x178934 | 386,772 | `google,zumapro` | `A0_FOPLP` |
| 5 | 0x1d7008 | 386,764 | `google,zumapro` | `A0_IPOP` |
| 6 | 0x2356d4 | 386,920 | `google,zumapro` | `A0_FOPLP`, `A1_FOPLP` |
| 7 | 0x293e3c | 387,022 | `google,zumapro` | `A0_IPOP`, `A1_IPOP` |

No root `model` property in any of them (*sourced*). `/soc_compatible` itself has no
properties. Each child has exactly five properties (*sourced*, bases 4-7):

| Child | `description` | `product_id` | `major` | `minor` | `pkg_mode` |
|---|---|---|---|---|---|
| `A0_FOPLP` | `"A0,FOPLP"` | 0x9875 | 0 | 0 | 0 |
| `A0_IPOP` | `"A0,IPOP"` | 0x9875 | 0 | 0 | 1 |
| `A1_FOPLP` | `"A1,FOPLP"` | 0x9875 | 0 | 1 | 0 |
| `A1_IPOP` | `"A1,IPOP"` | 0x9875 | 0 | 1 | 1 |

The zuma bases (0-3) use product_id 0x9865, with `B` = major 1 and `B1` = minor 1
(*sourced*). The four zumapro tuples are the ones Omamobile lists for tegu (*reported*,
tegu `NOTES.md`). Which tuple the owner's SoC reports is not known offline. A DTB carrying
all four children matches any of them, as Omamobile's single tegu DTB does (*reported*).
The bases differ in CPU energy-model tables and a few latency tables, not in board layout
(*sourced*, diff of bases 4 and 6).

## 4. `dtbo` table

`mkdtboimg.py dump` (*sourced*): magic `d7b7ab1e`, total 9,394,792 bytes, header 32, entry
size 32, **60 entries**, page size 4096, version 0. **All `custom[0..3]` fields are 0.**
Each entry's root also carries `board_id` and `board_rev` properties equal to the table's
`id` and `rev` (*sourced*, entries 49 and 59).

Board ids in the table (*sourced*):

| `id` | `rev` values |
|---|---|
| 0x40701 | 0x10000-0x10002 |
| 0x40802 | 0x10000-0x10002, 0x10100-0x10102 |
| 0x40902 | 0x10000-0x10004, 0x10100-0x10102 |
| 0x40a02 | 0x10000, 0x10001, 0x10100, 0x10101 |
| 0x60d01 | 0x10000, 0x10001 |
| 0x60803 | 0x10000-0x10004, 0x10100-0x10102 |
| 0x60804 | 0x10000, 0x10001 |
| 0x60805 | 0x10000 |
| 0x60806 | 0x10000 |
| 0x60903 | 0x10000-0x10006, 0x10100-0x10102 |
| 0x60904 | 0x10000-0x10002 |
| 0x60905 | 0x10000 |
| **0x60906** | **0x10000** (entry 49: caiman, the owner's MP board) |
| 0x60a03 | 0x10000-0x10002, 0x10100-0x10102 |
| 0x60a04 | 0x10000, 0x10001 |
| 0x60a05 | 0x10000 |
| **0x60a06** | **0x10000** (entry 59: tokay) |

The digit after `0x60` follows the product (8 komodo, 9 caiman, a tokay; *assumed* from the
pattern and from caiman = 0x60906 in `config.sh`). The 0x40xxx ids are presumably early
boards on zuma silicon (*assumed*).

Entry 49 is a stock overlay with 136 fragments and **118 `__fixups__` labels** (for example
`pinctrl_0`, `acpm_mfd_bus0`, `gic`, `serial_0`, `drmdecon0`, `drmdsim0`, `aoc`, `gsa`,
`cp_rmem`; *sourced*). Applied to a mainline DTB, most of those labels do not exist, so the
stock `dtbo` cannot be used with our DTB. ABL logs "failed to merge dtb and dtbo" on a
failed merge (*sourced*, ABL string). Our `dtbo` must be our own one-entry image.

## 5. `/chosen`, `/ect`, reserved memory

**`/chosen`** in the zumapro bases holds only `bootargs` (plus a phandle) (*sourced*):

`earlycon=exynos4210,mmio32,0x10870000 console=ttySAC0,115200n8 root=/dev/ram0 rw
clocksource=arch_sys_counter androidboot.hardware=zumapro androidboot.hardware.platform=zumapro
androidboot.debug_level=0x4948 clk_ignore_unused loop.max_part=7 loop.hw_queue_depth=31
coherent_pool=4M firmware_class.path=/vendor/firmware irqaffinity=0 androidboot.slot_suffix=_a
androidboot.secure_boot=NONE sysrq_always_enabled no_console_suspend softlockup_panic=1
kasan_multi_shot kvm-arm.protected_modules=exynos-pd,pkvm_s2mpu-v9`

The `earlycon=exynos4210,mmio32,0x10870000` form is the one our DT uses.

**`/ect`**: `parameter_address = <0x90000000>`, `parameter_size = <0x53000>` (*sourced*). The
matching carve-out is `/reserved-memory/ect_binary` (`exynos,ect_rmem`, 0x90000000 size
0x60000). The mainline `zumapro.dtsi` already has an empty `ect { };` with the comment
"ect node is required to be present by bootloader" (*sourced*, `T:Z:810-812`). ABL has
the string "failed to create /ect node %d" (*sourced*), so it fills the node in itself.

**`/reserved-memory`** (zumapro base 7, the entries that matter to us; *sourced*):

| Node | Base | Size |
|---|---|---|
| `ect_binary` | 0x90000000 | 0x60000 |
| `gsa@90200000` | 0x90200000 | 0x3ff000 |
| `aoc@94000000` | 0x94000000 | 0x3000000 |
| `dss_log_reserved@fd3f0000` | 0xfd3f0000 | 0xe000 |
| `debug_kinfo_reserved@fd3fe000` | 0xfd3fe000 | 0x1000 |
| `ramoops_mem@fd3ff000` (`ramoops`) | 0xfd3ff000 | 0x400000 |
| `bldr_log_reserved@fd800000` | 0xfd800000 | 0x100000 |
| `header` (debug snapshot) | 0xd8100000 | 0x10000 |
| `log_array_panic` (label `log_arrdumppanic`) | 0xdaa10000 | 0xa00000 |
| `log_slcdump` | 0xdb410000 | 0x1100000 |
| `log_preslcdump` | 0xdc510000 | 0x1100000 |
| `log_bcm` | 0xdd610000 | 0x400000 |
| `log_itmon` | 0xdda10000 | 0x10000 |

The others (GXP, TPU, CP, xhci, camera, faceauth, MFC, `dpado-rmem`) are listed in the
work-area notes and are not relevant to a first boot.

## 6. The splash carve-out

- **Not in the stock DT.** No base DTB and no `dtbo` entry has a `splash`, `cont_splash`,
  `framebuffer` or 0xfac00000 node (*sourced*, grep of bases 0-7 and entry 49). So the
  stock kernel does not take over the bootloader picture through a simple-framebuffer.
- **Resolution: confirmed.** ABL carries `Boot/Splash1280x2856.bmp` and
  `Boot/Splash1080x2424.bmp`, the caiman and tokay panel sizes, next to the string
  "failed to get framebuffer" (*sourced*, strings of the bootloader image).
- **Address 0xfac00000: not confirmed from stock.** It comes from the mainline tree's
  disabled `cont_splash_mem: splash@fac00000` (*sourced*, `T:PC:155-162`) and its commented
  caiman block (`reg = <0x0 0xfac00000 (1280 * 2856 * 4)>`, stride 1280*4, `a8r8g8b8`;
  *sourced*, `T:CA:162-183`), and from the Pixel 8a, where UEFI publishes its splash at
  the same address (*reported*, pixel8a-lessons §4). The bootloader image does contain
  the value 0xfac00000 (four little-endian hits, one followed by 0xfc000000, which would be
  a 20 MiB window), but we did not decode those tables (*assumed*). The first serial boot
  confirms or refutes it.
- **Stride 5120** (1280 x 4) is *assumed*: the panel is dual-DSC command mode, and a padded
  stride would skew the picture (pixel8a-lessons §4).

## 7. What ABL does with the DT (from its strings)

These are strings in the stock ABL (*sourced*, `strings` on the bootloader image). What
they imply is *assumed* unless another source is named.

- `"/soc_compatible"`: the base DTB is chosen by these children (survey §3.2, *reported*;
  consistent with the stock layout above).
- `"DTBO match: id 0x%x, rev 0x%x"`, `"staging dtbo image"`, `" androidboot.dtbo_idx=%zu"`:
  the `dtbo` entry is picked by board id and revision.
- `"No node __symbols__ in main dtb."`, `"failed to merge dtb and dtbo"`: overlays are
  applied, so the base DTB must be compiled with `-@`.
- `"failed to merge dtb and dpm"`, `"dpm merged"`, `"dpm not merged"`,
  `" androidboot.dpm_state=0x%04x"`: the dpm overlay is merged too.
- `"failed to create /ect node %d"`: ABL writes `/ect`.
- `"failed to set bootargs %d"`: ABL rewrites `/chosen/bootargs`; the mainline tree notes
  ABL crashes without it (*sourced*, `T:PC:53-54`).

The factory image has **no `dpm` partition** (the FBPK bootloader image carries `ufs`,
`bl1`, `pbl`, `bl2`, `abl`, `bl31`, `tzsw`, `gsa`, `gsa_bl1`, `ldfw`, `gcf`; *sourced*), so
the dpm overlay on the phone was not read. Google's GPL source for it,
`google-devices/zumapro/dts/zumapro-dpm-user.dts` (*sourced*, kerneltoast tensynos tree
`af5c65b9547a`, read on valkyrie), is a `/plugin/` overlay that includes
`zuma/zuma-dpm-user.dtsi` and `zuma/avf-dpm-user.dtsi`. It targets these labels:

| Label | Stock node | What the overlay does |
|---|---|---|
| `dpm` | `/dpm` | adds policy properties and children |
| `itmon` | `/exynos-itmon` | adds error-policy properties |
| `log_arrdumppanic` | `/reserved-memory/log_array_panic` | `status = "disabled"` |
| `log_preslcdump` | `/reserved-memory/log_preslcdump` | `status = "disabled"` |
| `log_slcdump` | `/reserved-memory/log_slcdump` | `status = "disabled"` |
| `log_bcm` | `/reserved-memory/log_bcm` | `status = "disabled"` |

plus a `target-path = "/"` fragment adding `/avf`. All six labels are in base 7's
`__symbols__` (1009 labels; *sourced*). The same six are what Omamobile stubs for husky
(*reported*, BRINGUP-M1.md:26). None exists in the mainline zumapro tree (*sourced*,
grep), so our DT has to provide them.

## 8. What our DT therefore provides (summary)

This list is our decision; `scripts/pixel/dts/` implements it.

- A single base DTB in `vendor_kernel_boot`, root `compatible` from the mainline board file,
  with all four `/soc_compatible` children above.
- Compiled with `-@` (`__symbols__`).
- `/ect` empty.
- Stub nodes with the six dpm labels.
- `/chosen/bootargs` carrying our whole command line (ABL ignores the `vendor_boot` one,
  survey §3.2 *reported*).
- An own one-entry `dtbo` with `id`/`rev` 0x60906/0x10000 for caiman (0x60a06/0x10000 for
  tokay), whose overlay references no labels.
