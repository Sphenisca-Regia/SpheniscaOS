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
- **Confirmed on hardware, 2026-12-17,** on another person's caiman (*sourced*,
  Omamobile PR #1581): DPP0's `RDMA_BASEADDR_P0` read `0xfac00000`, and a
  simple-framebuffer there at 1280x2856 with stride 5120 filled the panel. The two
  points below are what we knew before; our own first boot still repeats the check.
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
- `/dpm` at the root and enabled, as stock has it (2026-12-05, research T1; reversible),
  and stub nodes for the other five dpm labels in one disabled container.
- `/chosen/bootargs` carrying our whole command line (ABL ignores the `vendor_boot` one,
  survey §3.2 *reported*).
- An own one-entry `dtbo` with `id`/`rev` 0x60906/0x10000 for caiman (0x60a06/0x10000 for
  tokay), whose overlay references no labels.

## 9. Board values from `dtbo` entry 49 (AoC, panel, Bluetooth)

Base 7's AoC, DSI and UART nodes carry no board values; entry 49 (0x60906/0x10000) adds
them through label fragments (*sourced*, base 7 and entry 49 unless stated).

**AoC board id.** Fragment 104 targets `aoc` (`/aoc@17000000`) and sets
`aoc-board-cfg = "CM4"`, `aoc-board-id = <0x40902>`, `aoc-board-rev = <0x10000>`,
`prevent-fw-load = <0>`. Base 7 has no `aoc-board-*` property. Entries 47 and 48 (other
caiman revisions) set the same 0x40902/"CM4"; entry 59 (tokay) sets 0x40a02/"TK4".
So **0x40902 is the MP value**; the 0x60902 guess (research §2a) is wrong, and the
community tree's 0x40902 (already in our compiled DTB) is right.

**Panel.** Base 7 has no panel node. Entry 49 adds `/gs-drm-connector` (fragment
`display`, `target-path = "/"`) with:

| Node | `compatible` | `label` | Other |
|---|---|---|---|
| `panel@0` | `google,gs-cm4` | `google-cm4` | `reset-gpios` gpp0-0; `vci` = LDO14M (main PMIC), `vddi` = BUCKA (sub PMIC), `vddd` = `disp_vddd` (fixed regulator, enable gpp21-4) plus `vddd-gpios` gpp21-5; touch phandle |
| `panel@1` | `google,panel-gs-simple` | `samsung-emul` | `reset-gpios` gpp0-0 (emulator fallback) |

`dsim_modes` gets two modes, `960x2142` and `1280x2856`, both `pmsk <1 0x6f 2 0x5400>`,
`hs-clk` 1368, `esc-clk` 20. `drmdsim0`, `drmdecon0`, `drmdecon1` okay; `drmdsim1`,
`drmdecon2` disabled. ABL holds the labels `google-cm4`, `google-km4`, `google-tk4a/b/c` and
the format `androidboot.primary_panel_drv=panel-%s exynos_drm.panel_name=%s` (*sourced*,
bootloader strings), so on caiman it passes `exynos_drm.panel_name=google-cm4` (*assumed*,
the label is chosen at run time).

**Bluetooth: UART, not AoC.** Entry 49 sets `serial_18` (`/serial@155D0000`, USI UART,
alias `uart18`, disabled in base 7) to okay, and adds `odm/btbcm` (`compatible =
"goog,nitrous"`, a power/low-power driver) with `shutdown-gpios` gpn8-0,
`device-wakeup-gpios` gpn9-0, `host-wakeup-gpios` gpa5-6, `bt-ble-dbo-le-gpios` gpp24-3,
`timesync-gpios` gpp11-1. Base 7's UART18 pin group `uart18-bus` is gpa3-0..3 (four pins,
function 2). No `hci_aoc` or AoC Bluetooth node exists in bases 4-7 or entry 49 (grep for
`bluetooth`, `hci`, `aoc.*bt`); the AoC sound card's `be_bt_rx`/`be_bt_tx` links are audio
paths only. **Our compiled DTB instead has `/bluetooth` with `google,aoc-bluetooth`.**

## 10. `/reserved-memory`, complete (bases 4-7, then entry 49)

The 47 children are identical in bases 4, 5, 6 and 7 (*sourced*, diff). Fixed regions
(N = `no-map`; "—" = neither `no-map` nor `reusable`):

| Node | Base | Size | Flags / compatible |
|---|---|---|---|
| `ect_binary` | 0x90000000 | 0x60000 | — `exynos,ect_rmem` |
| `gsa@90200000` | 0x90200000 | 0x3ff000 | N |
| `gsa@905FF000` (`gsa_reserved_log`) | 0x905ff000 | 0x1000 | N |
| `gxp_scratchpad@91300000` | 0x91300000 | 0x60000 | N |
| `iif_wait_table@91360000` | 0x91360000 | 0x20000 | N |
| `iif_signal_table@91380000` | 0x91380000 | 0x20000 | N |
| `gxp_secure_data@91400000` | 0x91400000 | 0x900000 | N |
| `gxp_fw@91D00000` | 0x91d00000 | 0x300000 | N |
| `gxp_mcu_fw@92000000` | 0x92000000 | 0x400000 | N |
| `tpu_fw@92e00000` | 0x92e00000 | 0x1200000 | N |
| `aoc@94000000` | 0x94000000 | 0x3000000 | N |
| `xhci_dma_dram@97000000` | 0x97000000 | 0x400000 | N `xhci-dma-pool` |
| `seclog_mem` | 0xc3000000 | 0x80000 | — `exynos,seclog` |
| `header` | 0xd8100000 | 0x10000 | N |
| `log_kevents` | 0xd8110000 | 0x700000 | N |
| `log_s2d` | 0xd8810000 | 0x1800000 | N |
| `log_array_reset` | 0xda010000 | 0xa00000 | N |
| `log_array_panic` | 0xdaa10000 | 0xa00000 | N, `disabled` |
| `log_slcdump` | 0xdb410000 | 0x1100000 | N, `disabled` |
| `log_preslcdump` | 0xdc510000 | 0x1100000 | N, `disabled` |
| `log_bcm` | 0xdd610000 | 0x400000 | N, `disabled` |
| `log_itmon` | 0xdda10000 | 0x10000 | N |
| `log_s2d_extract` | 0xdda20000 | 0x600000 | N |
| `cp_rmem_1` | 0xe8000000 | 0x2000000 | — `exynos,modem_if` |
| `cp_rmem` | 0xea400000 | 0xc00000 | — `exynos,modem_if` |
| `cp_msi_rmem` | 0xf6200000 | 0x1000 | — `exynos,modem_if` |
| `dss_log_reserved@fd3f0000` | 0xfd3f0000 | 0xe000 | N |
| `debug_kinfo_reserved@fd3fe000` | 0xfd3fe000 | 0x1000 | N |
| `ramoops_mem@fd3ff000` | 0xfd3ff000 | 0x400000 | — `ramoops` |
| `bldr_log_reserved@fd800000` | 0xfd800000 | 0x100000 | N |

Outside DRAM (SRAM addresses): `xhci_dma_buffer@17BB5000` (0xb000, N), `xhci_dma@17BC0000`
(0x40000, N), `cp_aoc_rmem` (0x197fd000, 0x3000).

Size-only pools (no `reg`, 64 KiB alignment unless noted): `vstream` 0x4800000, `vframe`
0x20000000, `vscaler` 0x3400000 (all `reusable` `shared-dma-pool`); `tui` 0x1800000;
`gcma_camera` 0x6400000 (disabled, 4 KiB alignment); `faceauth_dsp` 0x2000000,
`faceauth_tpu` 0x1000000, `famodel` 0x4b00000, `farawimg` 0x5000000, `faprev` 0xc00000
(reusable), `faimg` 0x3c00000 (reusable), `faeval` 0x6400000 (all disabled in the base);
`mfc_fw` 0x210000; `dpado-rmem` 0x200000 (`exynos,dp_ado_rmem`, disabled). The big pools
allocate from the four 2 GiB windows at 0x9_8000_0000, 0x9_0000_0000, 0x8_8000_0000 and
0x8000_0000; `tui`, `mfc_fw`, `dpado-rmem` only from 0x80000000+2 GiB.

**Entry 49** adds no reserved region. It sets `status = "okay"` on `faceauth_dsp`,
`faceauth_tpu`, `famodel`, `farawimg`, `faprev` and `dpado_mem`, and points its modem node
at `cp_rmem`, `cp_msi_rmem`, `cp_rmem_1`, `cp_aoc_rmem` (*sourced*).

Points asked for:

- **`ramoops`**: `compatible = "ramoops"`, 0xfd3ff000 + 0x400000, `console-size`
  0x200000, `pmsg-size` 0x200000, no `record-size`/`ftrace-size`, no `no-map`. ABL has
  `[RAMOOPS]` and "Unable to init ramoops cipher ctx" strings (*sourced*), so it touches the
  region itself (*assumed*).
- **`abl@f8800000`: not in bases 4-7 or entry 49** (grep for `abl@`, `f8800000`). The zuma
  bases 0-3 do have `abl@f8800000` (`abl_reserved`, 0xf8800000 + 0x2000000, no-map). ABL
  holds the format string `abl@%x` (*sourced*), so it inserts its own node on zumapro
  (*assumed*). The only `abl` node in base 7 is `/dpm/abl` (ramdump flags).
- **pkvm-guest-firmware, secure-dram, secure-page-table: not in the stock DT** (grep for
  `pkvm`, `secure-dram`, `secure-page-table`, 0xb5000000, 0xb6200000, 0xe0000000; the only
  `pkvm` hit is the bootargs). ABL holds `pkvm_guest_firmware` and
  `linux,pkvm-guest-firmware-memory`, but not the literals `secure-dram` or
  `secure-page-table` (*sourced*); who inserts those two is not settled offline.
- **gxp gap 0x913a0000 + 0x60000: not reserved in stock.** It is the hole between
  `iif_signal_table` (ends 0x913a0000) and `gxp_secure_data` (starts 0x91400000).
- **Debug tail 0xfd7ff000 + 0x1000: not reserved in stock.** It is the hole between the
  end of ramoops (0xfd7ff000) and `bldr_log_reserved` (0xfd800000).
- **Display CMA: none in stock.** No DECON/DPU `memory-region`, no `linux,cma`, no
  display pool (grep for `cma`, `splash`, `framebuffer`); `drmdecon0` uses `iommus`
  (sysmmu). The `memory-region` users in base 7 are only debug-snapshot, kinfo, itmon,
  the Trusty heaps, TPU, USB, AoC, ECT and seclog.
- The four `log_*` regions the dpm overlay disables (§7) are **already disabled in the
  base**. ABL also looks up `/reserved-memory/log_bcm` and
  `/reserved-memory/debug_snapshot/log_{kevents,s2d,s2d_extract,array_reset,itmon}`; no
  `debug_snapshot` container exists in base 7 (*sourced*).
- **`/memory`**: stock has one node, `memory@80000000`, reg 0x80000000 + 0x80000000
  (2 GiB). ABL holds `/memory@%llx` and "failed to add memory entry @@%llx, size %u"
  (*sourced*): it adds the other banks itself (*assumed*, consistent with research §1).

## 11. Reserved memory: stock against our compiled DTB (T14, desk part)

Ours = `out/caiman/mainline-real/dt-check/xxos-zumapro-caiman.dtb`, 13 children (*sourced*).
The first full build's DTB (`out/caiman/mainline-real/xxos-zumapro-caiman.dtb`, 2026-12-05,
the same in the RAM-boot kernel) has the same 13 regions with the same `reg`, `no-map` and
`status` (*sourced*, compared node by node), so this section holds for it.
Same base and size in both: `gsa@90200000`, `tpu_fw@92e00000`, `aoc@94000000`,
`dss_log_reserved`, `debug_kinfo_reserved`, ramoops (ours `ramoops@fd3ff000`, same console
and pmsg sizes), `bldr_log_reserved`, and the three modem regions (ours named
`cp-rmem@ea400000`, `cp-msi-rmem@f6200000`, `cp-pktproc-rmem@e8000000`; **ours `no-map`,
stock not**).

| Stock has, ours lacks | Base + size | First-boot risk |
|---|---|---|
| `ect_binary` | 0x90000000 + 0x60000 | low-medium: the bootloader leaves ECT there; Linux may allocate over it (*assumed*) |
| `gsa@905FF000` (GSA log) | 0x905ff000 + 0x1000 | **medium**: GSA firmware writes its log into Linux-owned memory (*assumed*) |
| gxp/iif block (6 regions) | 0x91300000 - 0x92400000 | **medium**: `gxp_secure_data` (9 MiB) may be protected by the secure world (*assumed*) |
| `xhci_dma_dram` | 0x97000000 + 0x400000 | low: AoC USB offload only |
| `seclog_mem` | 0xc3000000 + 0x80000 | low-medium: written by the secure monitor if seclog is on (dpm `seclog_enable = 0`) |
| debug-snapshot (`header`, `log_kevents`, `log_s2d`, `log_array_reset`, `log_itmon`, `log_s2d_extract`) | 0xd8100000 - 0xde020000 | low on a cold boot; firmware dumps there on reset, so pstore-like data is lost and a dump could land in a running kernel's pages only if firmware writes at run time (*assumed*) |
| `cp_aoc_rmem`, `xhci_dma*` in SRAM | — | none (not DRAM) |
| size-only pools (video, tui, faceauth, mfc, dp audio) | dynamic | none for a first boot |

| Ours has, stock lacks | Base + size | Note |
|---|---|---|
| `camera-pool` (`shared-dma-pool`, reusable) | dynamic 0xa000000 | 160 MiB CMA, no stock counterpart |
| `mfc-firmware-iova` | `iommu-addresses` only | no memory taken |
| `splash@fac00000` (`cont_splash_mem`, no-map, okay) | 0xfac00000 + 0xdf2000 | not in stock (§6); does not overlap the zuma-style `abl@f8800000` 32 MiB (ends 0xfa800000) |

Nothing in ours sits at 0xb5000000, 0xb6200000 or 0xe0000000 (the reported ABL
insertions), and ours declares no `abl@` node, so **no overlap with ABL-inserted regions is
visible from the desk** (*sourced* for ours; the inserted sizes are unknown).

**`/memory`**: stock 1 bank (2 GiB at 0x80000000). Ours 8 banks: 0x80000000,
0x880000000, 0x900000000, 0x980000000, 0xa00000000, 0xa80000000, 0xb00000000 (2 GiB each)
and 0xb80000000 + 0x60f83000, about 15.45 GiB (*sourced*). Ours fixes a layout ABL
normally writes.

## 12. GPU

`/mali@1F000000` (*sourced*, base 7; identical in bases 4-7): reg 0x1f000000 + 0x480000,
SPIs 0x15b/0x15c/0x15a named JOB/MMU/GPU, power domains `top` and `cores`,
**`l2-hash-values = <0x36db6d 0x5b6db6 0x0>`**, `gpu_power_coeff` 625,
`gpu_dvfs_governor = "quickstep_use_mcu"`, **`gpu_dvfs_max_freq` 940000 kHz**. There is no
OPP table: levels are in `gpu_dvfs_table_v1` (12 rows) and `gpu_dvfs_table_v2` (14 rows),
12 cells per row. Cell 1 (shader clock, kHz; naming *assumed*):

- v2: 940, 890, 850, 807, 723, 649, 580, 521, 467, 419, 376, 337, 302, 150 MHz
  (cell 0, the top clock: 950, then 900 x4, 749 x2, 659 x2, 531 x2, 430, 386, 160).
- v1: the same without 940 and 850 (top 890 MHz).

Which table applies is chosen by the driver (*assumed*: by chip revision). Our DTB's GPU
OPPs are exactly the v2 shader list, 150-940 MHz (*sourced*).

## 13. CPU limits and brownout caps

`/exynos-acme` (*sourced*, identical in bases 4-7):

| Domain | CPUs | `min-freq` | `max-freq` | `resume-freq` | Levels (`/pixel-em` default profile, MHz) |
|---|---|---|---|---|---|
| `domain@0` LITTLE | 0-3 | 820000 | **1950000** | 1425000 | 820 955 1098 1197 1328 1425 1548 1696 1849 1950 |
| `domain@1` MID | 4-6 | 357000 | **2600000** | 1795000 | 357 578 648 787 910 1065 1221 1328 1418 1549 1795 1945 2130 2245 2367 2450 2600 |
| `domain@2` BIG | 7 | 500000 | **3105000** | 1163000 | 700 1164 1396 1557 1745 1885 1999 2147 2294 2363 2499 2687 2802 2914 2943 2970 3015 3105 |

CPU `dynamic-power-coefficient` 70/513/757 and `capacity-dmips-mhz` 193/927/1024
(little/mid/big). Ours: 176/325/748 and 449/850/1024; our OPP lists equal the levels above.

Brownout caps: entry 49, `/google,mitigation` (`google,google-bcl`), child `freq_qos`
(kHz; `cpu0/1/2_cluster` = 0/4/7):

| Event | cpucl0 | cpucl1 | cpucl2 | gpu | tpu |
|---|---|---|---|---|---|
| `batoilo` | 1696000 | 1795000 | 1999000 | 723000 | 845000 |
| `smpl_warn` | 1696000 | 2130000 | 2499000 | 723000 | 845000 |
| `ramp_lvl_1` | 1849000 | 2245000 | 2409000 | 723000 | 845000 |
| `ramp_lvl_2` | 1950000 | 0x1692cf0 (23670000, as written) | 2802000 | 723000 | 845000 |
| `ramp_lvl_3` | 1950000 | 2450000 | 3015000 | 723000 | 845000 |

Same node: `batoilo_trig_lvl` 5200, `batoilo2_trig_lvl` 7000, `uvlo1_lvl` 10,
`uvlo2_lvl` 8, MPMM `lit/mid/big_mpmm_settings` 0x1aa/0x1aa/0x6, `mpmm_en` 0x1f0. No
`clk_ratio`, `cpu*_max` or `*_cap` property in bases 4-7 or entry 49 (grep).

## 14. Thermal zones

SoC zones, base 7 (*sourced*; °C, hysteresis 5 for all). No zone has `policy` or
`thermal-governor`: the TMU nodes carry `use-pi-thermal`, `use-acpm-gov` and PI gains, and
each zone's `cooling-maps` binds only its `*-control-temp` trip.

| Zone (sensor) | cold | switch-on | control-temp | alert / other | hot | TMU `sustainable_power` |
|---|---|---|---|---|---|---|
| BIG (`BIG@100A0000`) | 20 a | 65 a | **90 p** | early_throttle 70 a, alert1 93 a, sw_max_effort 97 a, dfs 100 a | **112** | 2000 |
| MID | 20 a | 75 a | **95 p** | alert1 97 a, alert2 99 p, sw_max_effort 101 a, dfs 105 a | **112** | 1000 |
| LITTLE | 20 a | 75 a | **95 p** | alert1 97 a, alert2 98 p, sw_max_effort 99 p, dfs 105 a | **112** | 200 |
| G3D (`G3D@100B0000`) | 20 a | 70 a | **90 p** | alert1 95 p, alert2 98 a, dfs 100 a, sw_max_effort 102 a | **115** | 200 |
| TPU | 20 a | 70 a | 90 p | alert1 95 p, alert2 98 a, dfs 100 a, sw-max-effort 102 a | 115 | 2000 |
| AUR | 20 a | 70 a | 90 p | as TPU | 115 | — |
| ISP | — | — | — | alert0-6: 20 a, 70 a, 90 p, 95 p, 98 a, 102 a, 100 a | 115 | — |

(a = active, p = passive.) No `critical` trip in any SoC zone. Entry 49 adds board zones:
PMIC NTC channels `rfpa`, `charging`, `usb_pwr`, `btmspkr`, `disp`, `north`, `soc_therm`
(125 p each, `user_space`); **`quiet_therm`** (sub-PMIC channel 1): 56 p,
`backup-shutdown-sw` **60 critical**, `backup-shutdown-hw` 65 hot; modem `cp_on_chip_0..4`,
`rf1/rf2_therm` (125 p); and BCL zones (`batoilo`, `vdroop1/2`, `smpl_gm`, `ocp_*`,
`soft_ocp_*`, `pmic_*`, `soc`, `battery_cycle`) whose "temperatures" are thresholds in other
units. Ours: big 70/95/115 critical, mid 75/95/115, little 80/100/115, g3d 80/100/115, skin
on sub-PMIC channel 1 43/48/60 critical (*sourced*).

## 15. `/vendor/firmware` and the sensor registry (names only)

From `vendor.img` (ext4) with `debugfs -R 'ls -p'` (*sourced*). No symlinks seen.
`/firmware` has 66 files plus 8 subdirectories:

| Group | Files |
|---|---|
| Wi-Fi | `fw_bcmdhd.bin`, `fw_bcmdhd.bin_4390_{a0,b0,b1}`, `fw_bcmdhd.map`, `fw_bcmdhd.map_4390_{a0,b0,b1}`, `bcmdhd.cal_4390_{a0,b0,b1}`, `bcmdhd.cal_USI_G6BB_{6313_V13,6321_V21,6325_V25,6327_V27}`, `bcmdhd_clm.blob_4390_{a0,b0,b1}`, `bcmdhd_txcap.blob_4390_{a0,b0,b1}`, `filter_ie`, `sarconfig.info` |
| Bluetooth (`brcm/`, 5) | `BCM.hcd`, `BCM_188_S.hcd`, `BCM_188_U.hcd`, `BCM_200.hcd`, `BTFW_B.hcd` |
| AoC | `aoc.bin` (29,076,032 bytes) |
| Speaker amps | `cs35l41-dsp1-spk-{prot,diag,cali}.{wmfw,bin}`, `R-cs35l41-dsp1-spk-{prot,diag,cali}.bin` (second amp uses an `R-` prefix) |
| Haptics | `cs40l26.{wmfw,bin}`, `cs40l26-calib.{wmfw,bin}`, `cs40l26-dbc.bin`, `cs40l26-dvl.bin`, `cs40l26-svc.bin` |
| GPU | `mali_csffw-r51p0.bin`, `-r52p0`, `-r53p0`, `-r54p0`, `-r54p1`, `-r54p2` (no r54p3) |
| NPU / TPU / video | `gxp_callisto_fw_core{0,1,2}`, `google/gxp-callisto.fw`, `google/edgetpu-rio.fw`, `mfc_fw.bin` |
| Modem / GNSS | `kepler.bin`; `ntn_modem/` (73: `modem.bin`, `version.cfg`, `hardware_config.json`, 70 `RF_CFG_<sha1>`); `carrierconfig/` (6 files + `confseqs/` 1015 + `manifests/` 276); `uecapconfig/` (1398 `*.binarypb`) |
| Touch | `synaptics.img`, `synaptics.img_S3908TG`, `s6sy79x.bin` |
| UFS device firmware | `KIOXIATHGJFJT1E45BATPC0100.img`, `KIOXIATHGJFJT2T85BAT0C0100.img`, `MICRONMT128GBCAV2U310103.img`, `MICRONMT128GBCAV2U310104.img`, `SAMSUNGKLUDG4UHGC-B0E13103.img` |
| Other | battery `batt_fw_adi_79_{2,3}.bin`; NFC/eSE `st54l_fw.bin`, `st54l_conf.bin`; UWB `qm35_fw_pkg.bin`, `qm35_fw_pkg_prod.bin`; security chip `dauntless/{d3m2,evt,proto11}.ec.bin`; `qfs.app` (fingerprint, *assumed*) |

`/etc/sensors`: `device_cal_info`, `hals.conf`. `/etc/sensors/registry` (9):
`caiman_common.reg`, `caiman_dvt.reg`, `caiman_evt_1_0.reg`, `caiman_evt_1_0_win.reg`,
`caiman_evt_1_1.reg`, `caiman_evt_1_1_win.reg`, `caiman_evt_mag_doe.reg`,
`caiman_proto.reg`, `caiman_proto_mag_doe.reg`; `registry/append/`: `motion_state.reg`,
`power.reg`. There is no MP-named registry file. Our AoC node names `caiman_common.reg`
and `caiman_proto.reg` (*sourced*, our DTB).

## 16. One-liners

- `/soc_compatible`: four zumapro tuples, order and values in §3 (*sourced*).
- `pkg_mode` of the owner's SoC (FOPLP or IPOP): cannot be settled offline; unchanged.

## 17. What this changes for our DT (recommendations, not done)

For `scripts/pixel/dts/`:

1. **AoC**: keep `aoc-board-id = <0x40902>`, rev 0x10000 (matches stock); add
   `aoc-board-cfg = "CM4"` if our AoC driver reads it.
2. **No `abl@f8800000`** in the caiman DT: stock zumapro has none and ABL names its own
   (`abl@%x`). Check `/proc/device-tree/reserved-memory` on the first boot.
3. **Add stock's fixed no-map regions that firmware may write**: `gsa@905ff000` (4 KiB),
   `ect_binary` (0x90000000 + 0x60000), the gxp/iif block (0x91300000-0x92400000, at least
   `gxp_secure_data`), `seclog_mem` (0xc3000000 + 0x80000), and the enabled
   debug-snapshot regions (0xd8100000-0xd8810000, 0xd8810000 + 0x1800000, 0xda010000 +
   0xa00000, 0xdda10000 + 0x610000). Keep the four disabled `log_*` stubs disabled.
4. **Do not add** the gxp gap (0x913a0000) or the debug tail (0xfd7ff000): stock leaves
   both unreserved. Keep no pkvm/secure carve-outs.
5. **`/memory`**: replace the eight fixed banks with stock's single
   `memory@80000000` (2 GiB) and let ABL add the rest; compare `/proc/iomem` on the first
   boot.
6. **Bluetooth**: stock uses UART18 (`serial@155d0000`) with gpn8-0/gpn9-0/gpa5-6; our
   `/bluetooth` (`google,aoc-bluetooth`) does not match stock. Plan BT on serial_18.
7. **Thermal**: big and g3d control trips at 90 (ours 95 and 100), CPU critical at or
   below stock's 112 hot (ours 115); keep switch-on trips (stock 65/75/75/70).
8. **DVFS for a first boot**: cap CPUs at the `batoilo` levels 1696/1795/1999 MHz and
   the GPU at 723 MHz until a BCL driver exists; use stock's power coefficients
   70/513/757 and capacities 193/927/1024.
9. Consider dropping the 160 MiB `camera-pool` (no stock counterpart) and making the modem
   regions match stock's flags only when the modem lane needs it.
10. Mali CSF: stock's newest file is `mali_csffw-r54p2.bin` (our default until
    2026-12-05, now the linux-firmware file), not r54p3.
