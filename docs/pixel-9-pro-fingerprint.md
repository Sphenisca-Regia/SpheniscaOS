# Fingerprint unlock on the Pixel 9 Pro (`caiman`): research

Written 2026-12-05. Target: Google Pixel 9 Pro (`caiman`, Tensor G4, `zumapro`), in the
`caimito` family with the Pixel 9 (`tokay`) and 9 Pro XL (`komodo`). Shell: XX-WM, which
speaks only fprintd's D-Bus API.

**Status of this document.** Research only. No Pixel 9 Pro was touched. Claims are
marked *sourced* (a primary page was read; URL given), *reported* (search summary, news
article, forum post, another project's own write-up) or *assumed* (background
knowledge). Another project's notes about its own phone count as *reported* for us.

---

## 0. Short answer

- The 9 Pro's sensor is **not** the Goodix optical part that the Pixel 9a (`tegu`)
  uses. It is a **Qualcomm ultrasonic** sensor, driven by a different kernel driver
  (`qbt_handler`), a different HAL (`qfp-daemon`) and a different supply (LDO22S,
  1.85 V).
- The shape of the solution still carries over: the sensor is owned by the secure world,
  so Linux must run Google's own HAL against Google's trusted app and bridge the result
  into fprintd. Omamobile has done exactly that for two Goodix phones.
- Nothing public shows the Qualcomm stack running outside Android. The pieces that are
  new for us are the HAL, the trusted app's name and loading, the touch path, and where
  the calibration lives. The 9 Pro's sensor is the same as the 9's (`tokay`), our
  bring-up phone, so `tokay` can be the test bench.

## 1. The sensor in caiman

| Fact | Value | Mark |
|---|---|---|
| Type | Ultrasonic under-display, Qualcomm 3D Sonic Gen 2, on the Pixel 9, 9 Pro and 9 Pro XL; the Fold has a side capacitive sensor | *sourced* that Qualcomm confirmed it [GSM] |
| Part number | QFS4008 (the Gen 2 catalogue lists QFS2608 and QFS4008) | *sourced* catalogue [QC]; *reported* that the Pixel's part is QFS4008 [AA] |
| Sensor size | 8 x 8 mm package, 64 mm² sensing area | *sourced* [QC] |
| Kernel source | Google's repo `fingerprint/qcom/qfs4008` has `caimito` branches; it holds one driver, `qbt_handler.c`, GPL-2.0-only (Linux Foundation and Qualcomm copyright) | *sourced* [QFS-REFS] [QFS-C] |
| Kernel config | `caimito_defconfig` sets `CONFIG_QCOM_QBT_HANDLER=m`; `BUILD.bazel` builds `qbt_handler` as an external module. No Goodix or touch-handler module for this family | *sourced* [DEFCONFIG] [BAZEL] |
| Device tree | Both `zuma-caimito-common.dtsi` and `zumapro-caimito-common.dtsi` include `zuma/zuma-board-ultrasonic-udfps.dtsi`; the `caiman` board files include the caimito common file | *sourced* [DT-ZPC] [DT-ZC] [DT-CAIMAN] |
| DT node | `qbt_handler` under `&odm` (not under any SPI controller), compatible `qcom,qbt-handler`, interrupt and "IPC" GPIO on `gpa7-6` (EINT, pull-up), `spi-max-frequency` 40 MHz | *sourced* [DT-US] |
| Reset / finger-detect lines | None in the node. The driver treats finger-detect as optional and reports it "not connected" when absent | *sourced* [DT-US] [QFS-C] |
| Supply | S2MPG15 **LDO22S**, fixed 1.85 V, `regulator-always-on`. No supply on the sensor node | *sourced* [DT-US] |
| Bus | SPI owned by the secure world: the node sits under `/odm` and the AP driver has no SPI code; the 40 MHz value is for the secure side | *sourced* that the AP driver uses no SPI [QFS-C]; *assumed* that the secure world drives the bus (same pattern as Goodix on `tegu`, *reported* [TEGU]) |
| AP driver's job | Relays the IPC interrupt to userspace (`/dev/qbt_ipc`), optional finger-detect events (`/dev/qbt_fd`), wake locks, and an in-kernel touch handler that watches the touchscreen whose `uniq` starts with `google_touchscreen` and reports finger down/up inside a configured area | *sourced* [QFS-C] |
| Secure world | The fingerprint HAL domain may open the Trusty IPC device (`/dev/trusty-ipc-dev0` is `tee_device`); the driver itself mentions TrustZone only in comments | *sourced* [SEPOL-HAL] [SEPOL-FC] [QFS-C]; *assumed* that the Qualcomm TA runs in Trusty |
| TA file name | Unknown. Not in any public page found | unknown |
| HAL | `qfp-daemon` (`vendor/bin/hw/qfp-daemon`, labelled as the fingerprint HAL), from `vendor/qcom/fingerprint/qfp-service`; framework matrix names AIDL `IFingerprint` plus Qualcomm's `vendor.qti.hardware.fingerprint` v1 extensions | *sourced* [UDFPS-MK] [MATRIX] [SEPOL-FC]; *assumed* that `qfp-daemon` is the `IFingerprint` service |
| Calibration | HAL may read and write `mfg_data`; files in `/mnt/vendor/persist/qti_fp` and `/data/vendor/misc/qti_fp`; property `persist.vendor.qfp.update_vfs_calib=1` | *sourced* [SEPOL-HAL] [SEPOL-FC] [UDFPS-MK] |
| Display / AoC hooks | `caiman` sets `persist.vendor.udfps.lhbm_controlled_in_hal_supported=true` and `als_feed_forward_supported=true`; the HAL policy allows `sysfs_lhbm`, the display HAL and an AoC `udfps` sysfs node | *sourced* [CAIMAN-MK] [SEPOL-HAL]. Why an ultrasonic sensor wants LHBM is unknown (*assumed*: UI feedback, not imaging) |
| Same on tokay and komodo | `device-tokay.mk` includes the same `ultrasonic_udfps.mk` | *sourced* [TOKAY-MK] |

**Checked against the tegu plan.** Omamobile's tegu notes say LDO22S ("L22S_UDFPS")
belongs to the zuma family's ultrasonic boards (*reported* [TEGU]). Google's tree confirms
it for caimito: caiman uses LDO22S at 1.85 V and `qbt_handler`, not tegu's LDO15S at
3.3 V and `goodixfp`. The interrupt pin is the same (`gpa7-6`) on both (*sourced*
[DT-US], *reported* [TEGU]).

**Mainline.** The community Tensor G4 tree (branch `zumapro-google-caimito`) added a
port on 2026-11-23, in one commit labelled work-in-progress: a `qcom,qbt-handler`
driver with a binding and uapi header, a `zumapro-qbt-udfps.dtsi` included by the
`caiman`, `komodo` and `tokay` DTs (falling-edge IPC interrupt on `gpa7-6`, LDO22S
always-on), a Trusty IRQ driver, an AoC UDFPS clock change and an S2MPS11 rail change
(*sourced* [ML-COMMIT] [ML-DTSI]). Its dtsi comment says the trusted app's first SPI
read hangs if LDO22S is dropped by the unused-regulator sweep (*reported*: their
statement, not a test we saw). Its driver header says finger presence comes from
userspace via the touchscreen (*sourced* [ML-DRV]); whether the stock in-kernel touch
handler was kept was not checked. Nobody has reported an enrolment on it.

## 2. What Omamobile does (Pixel 7 Pro, Pixel 7, Pixel 9a)

Omamobile is an MIT-licensed Linux phone project on a mainline 7.3 kernel. Its
fingerprint work is in a local clone, read as data only. Everything in this section is
*reported* (their own notes and source).

| Layer | What they do |
|---|---|
| Kernel driver | A small platform driver of their own for the Goodix sensor (`goodix,g7-udfps`): reset and interrupt lines, `/dev/goodix_fp` and netlink, the same user ABI as Google's driver so the HAL is happy. The sensor's always-on supply had to be described, or the TA read chip id 0 |
| Trusty | Google's GPL Trusty driver ported to 7.3 (`/dev/trusty-ipc-dev0`), with fixes for CPU hotplug and DMA-buf memory sharing. The secure OS is already running from the bootloader whatever kernel boots |
| Secure storage | Google's `storageproxyd` reaches the UFS RPMB through SCSI generic. The first run writes the RPMB and cannot be undone; on `tegu` the stores are mapped onto Linux-owned images, which leaves stock Android needing a factory reset |
| TA | The Goodix trusted app from the phone's own vendor partition, loaded with Google's `trusty_apploader` (`g7.app` on the 7 Pro, `g7a.app` on the 9a) |
| HAL in a chroot | Google's unmodified HAL, Trusty KeyMint and Gatekeeper, `storageproxyd` and the two service managers run in a minimal chroot (private mount and PID namespace, its own binderfs, no Android init). A preload shim stands in for properties, logging, SELinux and missing services. Vendor files are extracted from the user's own factory image and never shipped |
| Bridge | A bionic C program speaks AIDL `IFingerprint` v3 to the HAL, holds the session, agrees the auth-token key with KeyMint, gets the enrolment token from Gatekeeper with a secret of its own, reads the touchscreen, lights the panel's LHBM circle, and serves a small line protocol on a root-only Unix socket |
| Into fprintd | A libfprint driver (`omamobile_udfps`, LGPL) is a socket client of the bridge: the device appears when an environment variable names the socket; a print's data is just the HAL's enrolment id, templates stay in the secure world. fprintd, PAM and the lock screen then work as on a laptop |
| Geometry | The bridge reads the sensor centre and radius from the HAL's `getSensorProps` (panel pixels), sends it on connect, and writes it, with panel size and live state, to a world-readable `/run/omamobile-fp-ui/state.json` that their shell uses to draw the target |
| Calibration | On the 9a the factory calibration was missing; it came from a signed file that the bootloader's `oem udfps` commands point to, written into a private copy of `mfg_data` inside the chroot, not to the partition |
| Status | 7 Pro and 7: enrol and unlock work. 9a: enrol, match, fprintd and lock-screen unlock passed on 2026-10-29 |

Their cheetah and tegu plans also hold rules worth copying in spirit: read-only backups
of `persist`, `mfg_data` and the Trusty partitions before anything; the RPMB write as its
own recorded step; no CPU offlining while Trusty is bound; vendor files never committed
(*reported* [OMA]).

## 3. What carries over to caiman, and what blocks it

| Piece | Carries over? | Why |
|---|---|---|
| Architecture (HAL in a chroot, bridge, libfprint driver, fprintd) | **Yes, in shape** | Same split: secure-world sensor, vendor HAL, AIDL `IFingerprint` (*assumed* for caiman's version) |
| Trusty driver, `trusty_apploader`, `storageproxyd`, KeyMint/Gatekeeper | **Mostly** | Same SoC family as `tegu`; zumapro uses the Rust Trusty KeyMint (*sourced* [SEPOL-FC]); the community tree is also adding Trusty pieces (*sourced* [ML-COMMIT]) |
| RPMB and store mapping | **Same problem** | zumapro labels `trusty_persist` and `trusty_userdata` as Trusty block devices (*sourced* [SEPOL-FC]); the tegu decision on where the stores live applies unchanged (*assumed*) |
| Kernel driver | **No** | Goodix `goodixfp` is replaced by `qbt_handler`: different nodes (`/dev/qbt_ipc`, `/dev/qbt_fd`), different ioctls, no reset pin (*sourced* [QFS-C]) |
| Supply | **No** | LDO22S 1.85 V, not LDO15S 3.3 V (*sourced* [DT-US]); must stay on, as on every Omamobile phone (*reported* [TEGU]) |
| HAL | **No** | `qfp-daemon` instead of the Goodix service; its dependencies, service names and the props it needs are unknown until read from the vendor image (*sourced* name, rest unknown) |
| TA | **No** | Different, unnamed app; when and how it is loaded (init script, property trigger) is unknown |
| Touch path | **Changes** | The Qualcomm stack takes finger down/up from the kernel's touch handler, configured by the HAL, keyed on a touchscreen named `google_touchscreen` (*sourced* [QFS-C]). On mainline the touchscreen driver differs; either keep that handler working or feed touches from the bridge as Omamobile does (*assumed*) |
| LHBM / panel light | **Probably not needed for imaging** | Ultrasonic sensors image with sound, not light (*assumed*); yet caiman's stock props say the HAL controls LHBM (*sourced* [CAIMAN-MK]). Test with the LHBM property off first |
| Bridge source | **Partly** | The bridge hard-codes `IFingerprint` v3 transaction numbers and Goodix-shaped assumptions (who handles touches and light). It would need re-checking against caiman's HAL (*reported* [OMA-BRIDGE]) |
| Calibration | **Unknown** | Qualcomm calibration lives in `mfg_data` and `persist/qti_fp` (*sourced* [SEPOL-FC]); whether a caiman shipped with it intact, and whether the 9a's `oem udfps` route applies, is unknown |
| Screen-off unlock | **Later** | Stock uses an AoC `udfps` node and "LPTW" touches (*sourced* [SEPOL-HAL] [QFS-C]); not needed for unlock on a lit screen |

**Kernel choice.**

- *Mainline community kernel (first plan).* Needs the community `qbt_handler` port, the
  Trusty drivers, `sg` for the RPMB, binder and binderfs, LDO22S always-on, and a working
  touchscreen. The port exists but is untested in public (*sourced* that it exists).
- *Google 6.1 (fallback).* Everything is stock: the module, the DT node, the Trusty
  modules. The vendor HAL is built for this kernel. Fewer unknowns for fingerprint, but
  design risk 3 (GPU on 6.1) still applies (see `pixel-9-pro-design.md`).

**Design note.** `pixel-9-pro-design.md` section 6 plans "fprintd shim over the Android
service (as FuriOS does)", i.e. through Halium. Omamobile's chroot is a lighter route
that needs no Halium; both end in the same fprintd device (*assumed*).

## 4. Licensing and firmware

| Item | Licence | May we... |
|---|---|---|
| HAL, `qfp-daemon`, Trusty binaries, TA, calibration | Google's/Qualcomm's; Google's driver and factory-image pages say they may not be redistributed (*sourced*, see `pixel-9-pro-design.md` section 7) | **Never** ship, commit, mirror or quote them. Read them at run time from the phone's own partitions, or extract them on the user's machine from the user's own image |
| `qbt_handler.c`, Trusty driver, Google's DTs | GPL-2.0-only for the driver and the DT (*sourced* [QFS-C] [DT-US]); GPL for Trusty (*assumed*) | Use and modify in our kernel under GPL-2.0; keep notices |
| Community mainline port | GPL-2.0-only (*sourced* [ML-DRV]) | Same; prefer sending fixes upstream to that tree |
| Omamobile bridge, shim, runner, docs | MIT (*sourced*: the package's `LICENSE` and SPDX lines in the clone) | Ideas freely. Copying code is allowed with the MIT notice kept; this project has not decided to copy any, and every line would be reviewed as untrusted input first |
| Omamobile's libfprint driver | LGPL-2.1-or-later (*sourced*: its header), unlike the rest of Omamobile | Ideas only (task rule). Any driver of ours inside libfprint is LGPL by being part of libfprint |
| libfprint, fprintd | LGPL-2.1+ / GPL-2.0+ (*assumed*) | Use as distribution packages; patches to libfprint are LGPL |
| Calibration file from Google's bucket | Unknown terms; it is tied to one sensor | Never commit; owner's decision to fetch, as Omamobile treated it |

## 5. How it plugs into XX-WM

- XX-WM's lock and settings speak only fprintd D-Bus (`net.reactivated.Fprint`): `Claim`,
  `VerifyStart`/`VerifyStatus`, `EnrollStart`/`EnrollStatus`, `ListEnrolledFingers`,
  `DeleteEnrolledFingers2`. So the caiman path must end as an ordinary fprintd device.
  The lock shows "Touch the sensor to unlock" only while fprintd has a finger enrolled
  and the fingerprint gate allows it, and says why when the PIN is needed instead
  (`xx-wm/launcher/src/lock_screen.py`, `fprint_client.py`).
- The only route seen working is Omamobile's: HAL in a chroot, a bridge, and a
  libfprint driver that is a socket client of the bridge. We would need our own libfprint
  driver (or an LGPL fork of theirs, decided separately) plus our own bridge for
  `qfp-daemon`.
- Enrolment: fprintd's enrol stages map to the HAL's "remaining" count; the HAL needs a
  Gatekeeper auth token, which the bridge must obtain with a secret of its own, as
  Omamobile does. fprintd's polkit check stays the gate.
- Sensor hint: XX-WM reads an optional per-device `fingerprint_sensor` key (centre x, y
  and radius as fractions of the portrait panel). The bridge's geometry from
  `getSensorProps` (panel pixels) would fill it: x/width, y/height, radius scaled the
  same way the key defines it. It can be written once into the device config after the
  first HAL run; a live state file like Omamobile's is not needed for a static hint.
- Panel size for the fractions: 1280 x 2856 on the 9 Pro (*assumed*; read it from the
  DRM mode on the phone). The sensor's location is unknown until the HAL reports it.

## 6. Next steps, once a caimito phone is on the bench

Do them on `tokay` first: same sensor stack (*sourced* [TOKAY-MK]), and it is the
bring-up phone.

1. **Read-only, from stock Android or the factory image** (no writes): the init `.rc`
   that starts `qfp-daemon` and loads the TA (TA file name, property trigger, user and
   groups); the HAL's `DT_NEEDED` closure; vendor props under `qfp` and `udfps`; the
   VINTF fragment for `IFingerprint` (version); `getprop` for the sensor location.
2. **Backups** of `persist`, `mfg_data`, `trusty_persist`, `trusty_userdata` with hashes,
   off the phone. Check whether `persist/qti_fp` and `mfg_data` hold calibration.
3. **Kernel, read-only**: LDO22S state at hand-off; the IPC interrupt on `gpa7-6`; the
   touchscreen's `uniq` string under each kernel; Trusty bound and the API version.
4. **Decide the Trusty store mapping** before the first `storageproxyd` run (RPMB write,
   irreversible), as Omamobile's tegu decision D1 did.
5. **HAL up**: TA loads; `qfp-daemon` starts in a chroot with a shim; record
   `getSensorProps` (location, radius, sensor type) and fill `fingerprint_sensor`.
6. **Enrol and verify** through a minimal bridge, then libfprint and fprintd, then the
   XX-WM lock.

## Claims not sourced

- The TA's name and how `qfp-daemon` loads it; the `IFingerprint` version on caiman.
- That the Qualcomm TA runs in Trusty (strongly suggested by the SELinux policy only).
- Why caiman's stock props enable HAL-controlled LHBM.
- Caiman's sensor position, panel resolution, and where its calibration actually lives.
- Whether the community `qbt_handler` port has ever enrolled a finger.

## Sources

- [GSM] https://www.gsmarena.com/the_google_pixel_9_trio_is_using_qualcomms_2nd_gen_ultrasonic_fingerprint_reader-news-64117.php
- [AA] https://www.androidauthority.com/google-is-switching-the-pixel-9-to-an-ultrasonic-fingerprint-reader-3456801/
- [QC] https://www.qualcomm.com/products/catalog/3d-sonic-gen-2
- [QFS-REFS] https://android.googlesource.com/kernel/google-modules/fingerprint/qcom/qfs4008/+refs
- [QFS-C] https://android.googlesource.com/kernel/google-modules/fingerprint/qcom/qfs4008/+/refs/heads/android-gs-caimito-6.1-android16/qbt_handler.c
- [DEFCONFIG] https://android.googlesource.com/kernel/devices/google/caimito/+/refs/heads/android-gs-caimito-6.1-android16/caimito_defconfig
- [BAZEL] https://android.googlesource.com/kernel/devices/google/caimito/+/refs/heads/android-gs-caimito-6.1-android16/BUILD.bazel
- [DT-CAIMAN] https://android.googlesource.com/kernel/devices/google/caimito/+/refs/heads/android-gs-caimito-6.1-android16/dts/zumapro-caiman-common.dtsi
- [DT-ZPC] https://android.googlesource.com/kernel/devices/google/caimito/+/refs/heads/android-gs-caimito-6.1-android16/dts/zumapro-caimito-common.dtsi
- [DT-ZC] https://android.googlesource.com/kernel/devices/google/caimito/+/refs/heads/android-gs-caimito-6.1-android16/dts/zuma-caimito-common.dtsi
- [DT-US] https://android.googlesource.com/kernel/devices/google/zuma/+/refs/heads/android-gs-caimito-6.1-android16/dts/zuma-board-ultrasonic-udfps.dtsi
- [CAIMAN-MK] https://android.googlesource.com/device/google/caimito/+/refs/heads/main/device-caiman.mk
- [TOKAY-MK] https://android.googlesource.com/device/google/caimito/+/refs/heads/main/device-tokay.mk
- [UDFPS-MK] https://android.googlesource.com/device/google/caimito/+/refs/heads/main/fingerprint/ultrasonic_udfps.mk
- [MATRIX] https://android.googlesource.com/device/google/caimito/+/refs/heads/main/fingerprint/device_framework_matrix_product.xml
- [SEPOL-HAL] https://android.googlesource.com/device/google/zumapro-sepolicy/+/refs/heads/main/vendor/hal_fingerprint_default.te
- [SEPOL-FC] https://android.googlesource.com/device/google/zumapro-sepolicy/+/refs/heads/main/vendor/file_contexts
- [ML-COMMIT] https://github.com/Trijal08/kernel-mainline/commit/65a95cce3c50
- [ML-DTSI] https://github.com/Trijal08/kernel-mainline/blob/zumapro-google-caimito/arch/arm64/boot/dts/exynos/google/zumapro-qbt-udfps.dtsi
- [ML-DRV] https://github.com/Trijal08/kernel-mainline/blob/zumapro-google-caimito/drivers/misc/qcom-qbt-handler.c
- [TEGU] Omamobile `device/tegu/FINGERPRINT-PLAN.md` (local read-only clone)
- [OMA] Omamobile `device/cheetah/FINGERPRINT-PLAN.md`, `FINGERPRINT-RESEARCH.md`,
  `device/panther/FINGERPRINT-PLAN.md`, `packages/omamobile-fingerprint/`,
  `packages/libfprint/` (local clone)
- [OMA-BRIDGE] Omamobile `fingerprint/bridge/omamobile-fp-bridge.c` header comment (local clone)
