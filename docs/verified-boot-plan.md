# Pixel 9 Pro (`caiman`): verified boot and a locked bootloader

Written 2026-12-05. **Goal (owner, 2026-12-05):** "be able to lock the bootloader after
full install like GrapheneOS". In concrete terms, the installed phone has:

- a **locked** bootloader with **our** key in `avb_custom_key` (the yellow state);
- a verified chain from ABL to the root filesystem;
- encrypted `userdata`;
- signed A/B updates with rollback protection;
- a safe way back.

**Status.** Desk work only. No phone was connected, flashed, locked or unlocked while
writing this. The tooling in `scripts/pixel/avb/` and `scripts/pixel/initramfs/` ran on
the desk against dummy images and **throwaway test keys** kept outside the repository
(`/media/Working-Storage/xxos-pixel/avb-test-keys/`). The brick-risk register in
`docs/pixel-9-bringup.md` section 3.7 still binds every step, and **N3 and N6 stay
"never"**. The rows in section 8 are **proposals**: nothing here changes the register
until the owner approves a row, and even then each step needs the owner's OK at the
time, each time.

Claims are marked as in the bring-up plan:

- *sourced*: a primary page, source file or repository was read;
- *reported*: someone else's notes, not checked;
- *assumed*: inference or background knowledge;
- *decision*: proposed here; section 13 lists what needs the owner's sign-off.

Sections 8, 9 and 10 are referred to by number from `FLASH-PLAN.txt`. Keep their
numbers.

---

## 0. Short answer: can we relock?

**Probably yes, but not yet, and not until a few things are seen on the phone.**

Pixels accept a user key in `avb_custom_key` and boot images signed by it while
locked; GrapheneOS does exactly this on the 9 Pro (*sourced*). ABL verifies AVB
metadata and nothing Android-specific that we know of, so a Linux kernel in Android's
image layout, signed with our key, should boot locked (*assumed*). Our tooling already
produces such images, and checks them offline (section 6).

Two things stand between us and a lock:

1. **Slot B has to be marked successful from Linux.** Otherwise the bootloader's
   retry counter sends every third boot to stock Android on slot A, and the stored
   rollback indexes never rise (sections 3.2 and 3.3).
2. **The pre-lock test on the phone.** With our key set but the phone still unlocked,
   it must show that ABL loads our `vbmeta_b` and complains about nothing (section 9).

Neither can be checked on a desk. Confidence and the open items are in section 12.

---

## 1. Q1: what a locked ABL accepts

### 1.1 Custom keys, states and wipes

- **AVB on a locked device fails on every error.** On an unlocked device, verification
  errors are allowed and the boot continues in the orange state (*sourced*, AVB
  README, "Locked and Unlocked mode").
- **A user-set root of trust gives the yellow state.** With a key in `avb_custom_key`
  and the bootloader locked, images signed by that key boot in **yellow**; images
  signed by the OEM key still boot in green (*sourced*, AOSP boot-flow page; AVB
  README).
- **`avb_custom_key` can be written only while unlocked**, with `fastboot flash
  avb_custom_key pkmd.bin`, and removed with `fastboot erase avb_custom_key` (*sourced*,
  AVB README; GrapheneOS CLI install guide).
- **Locking and unlocking both wipe `userdata`**, and both need a confirmation on the
  phone's screen (*sourced*, AOSP locking/unlocking page; GrapheneOS install guide).
  Locking also clears the stored rollback indexes (*sourced*, AVB README; see 3.2).
- **The 9 Pro is proven in this state.** GrapheneOS ships for `caiman` this way, with
  its key's SHA-256 published:
  `f729cab861da1b83fdfab402fc9480758f2ae78ee0b61c1f2137dd1ab7076e86` (*sourced*,
  GrapheneOS install pages). No one has published a locked non-Android boot on any
  Tensor Pixel (*reported*; no counter-example found).

### 1.2 What stock's `vbmeta` holds (CP1A.260505.005, from the factory image)

*Sourced*: read with the pinned avbtool from our copy of the factory image
(`docs/pixel-9-pro-stock-dt.md`).

- **Header:** SHA256_RSA4096, rollback index 1777939200 (2026-05-05), rollback
  location 0.
- **Chain descriptors:**

  | Partition | Location |
  |---|---|
  | `vbmeta_system` | 1 |
  | `boot` | 2 |
  | `vbmeta_vendor` | 3 |
  | `init_boot` | 4 |

- **Hash descriptors**, mostly firmware: `abl`, `bl1`, `bl2`, `bl31`, `dtbo`, `gcf`, `gsa`,
  `gsa_bl1`, `ldfw`, `pbl`, `pvmfw`, `tzsw`, `vendor_boot` and `vendor_kernel_boot`.
- **A hashtree descriptor** for `vendor_dlkm`.

### 1.3 Which descriptors our `vbmeta_b` needs

- **What libavb checks.** libavb verifies the partitions the bootloader asks for and
  ignores descriptors for partitions it was not asked about (*sourced*, libavb, AVB
  README). We assume a requested partition **without** a descriptor fails when locked,
  so we never leave one out.
- **What ABL requests is not known.** We assume the five boot partitions, plus
  `pvmfw` (*assumed*; no ABL source is public).
- **Our `vbmeta_b` covers all five boot partitions.** `boot` and `vendor_kernel_boot`
  are chained to the boot key in chain mode. The others are hash descriptors.
- **Stock's firmware descriptors are optional.** `avb.sh vbmeta --stock VBMETA
  --stock-parts pvmfw,...` copies them; they are metadata only, with no Google file.
  We recommend `pvmfw` for the first lock (*decision*, D8). The descriptor must come
  from the build whose firmware sits on **slot B**. Slot firmware can differ between
  slots (bring-up 3.3), so slot B's `version-bootloader` must match that build (P4).
- **`vbmeta_b` can drop the system and vendor chains.** It drops the chains to
  `vbmeta_system` and `vbmeta_vendor`, and the `vendor_dlkm` hashtree. Nothing on
  Linux uses those partitions, and libavb only follows chains that the top-level
  `vbmeta` lists (*sourced*, libavb). That ABL does not request them on its own is
  *assumed*; the pre-lock test (section 9) is where this shows.

### 1.4 What ABL passes to the kernel

- **Android's values.** libavb returns a kernel command line built from the
  descriptors and `androidboot.vbmeta.*` values: the digest, the device state and the
  hash algorithm (*sourced*, AVB README). Android 12 and later expect the
  `androidboot.*` values in **bootconfig** rather than on the command line (*reported*;
  AOSP's bootconfig page was not re-read for this plan). That the 9 Pro's ABL does
  this is *reported* as well.
  `androidboot.verifiedbootstate` (green, yellow or orange) is included.
- **We do not depend on any of it.** The root hash lives in the signed initramfs
  (section 2.1), not in a command-line descriptor, so the cmdline only serves as a
  check.
- **Our kernel needs `CONFIG_BOOT_CONFIG=y` to see the values.** Our config lacks it
  today (section 7.3). Without it, the pre-lock test can only look in `/proc/cmdline`.

---

## 2. Q2: root filesystem, encryption, the security chip, image-based Arch

### 2.1 dm-verity for the root

There are three ways to carry a verified root hash.

| | Where the root hash lives | For | Against |
|---|---|---|---|
| **(a)** | a parameters file in the **signed initramfs** (`/etc/xxos/verity.params`), used by `xxos-verity` | no reliance on ABL's cmdline; the initramfs is already inside the verified chain (`vendor_kernel_boot`, chained at location 7) | a new root means a new initramfs, so new boot images |
| (b) | a hashtree descriptor in `vbmeta_b` (`avb.sh vbmeta --root`) | the AVB way; libavb could add the dm-verity cmdline | depends on ABL passing it on (*assumed*, unknown); every root update rewrites `vbmeta_b` (root key) |
| (c) | a root hash signed into the kernel keyring (`DM_VERITY_VERIFY_ROOTHASH_SIG`) | the root can be updated without new boot images | a third key and keyring setup; more kernel config |

**Recommendation: (a)** (*decision*). It is implemented and tested on the desk
(section 7.1). (b) is supported by the tooling as well, and makes a good cross-check.

Where the root lives:

- The phone has no free partition for a root. `super` is not slotted, and
  `system_b` does not exist on a dynamic-partition phone (*assumed*). So the root
  goes inside **`userdata`**, the only large partition we may write (N5, under P6).
- Proposed layout: LUKS2 on `userdata`, then `dmsetup` linear ranges inside the
  opened volume, so no LVM tools are needed. The ranges are `root-a`, `root-b` (each a
  root image with its verity tree appended, written by `avb.sh hashtree`) and `home`.
  This gives an **A/B root** inside one partition: an update writes the inactive
  range, then new boot images whose initramfs names it.
- This is a proposal: setting it up needs the setup mode in 2.2.

### 2.2 LUKS2 and a PIN at boot

- **Locking wipes `userdata`**, so the encrypted volume is created **after** the lock,
  on the phone, by a setup mode in the initramfs (proposal). The steps:
  1. The PIN pad asks for the disk secret twice.
  2. Setup mode runs `cryptsetup luksFormat --type luks2` on `userdata`, using Argon2id.
  3. It creates the linear ranges.
  4. It accepts the root image over the USB network, **only** if its SHA-256 equals
     the digest built into the signed initramfs. That makes the first root as trusted
     as the boot images, with no signature tool in the initramfs.
- **Every boot afterwards:** the PIN pad (framebuffer plus evdev) pipes the secret to
  `cryptsetup open --key-file=-`. Then `xxos-verity open` maps the active root range,
  and `switch_root` follows.
- **No hardware binding is possible (2.3), so the secret is the key**, stretched with
  Argon2id.
  - A 6-digit PIN has 10^6 values. At about 1 s per guess on fast hardware, one
    machine would try them all in days, and a few machines in hours (*assumed*).
  - **We recommend a passphrase** as the default (*decision*, D6), with the cost
    benchmarked on the phone (P-step V7).
- **Integrity of the data partition.** AES-XTS is not authenticated. dm-integrity is
  possible but costs write speed; leave it out of the first version (*decision*).
- **The debug paths must be closed while the PIN pad is up.** There is no USB root
  shell, and no automatic crash dump over USB (section 7.2).

### 2.3 The security chip (Titan M2)

- **What Android uses it for.** Titan M2 keeps the lock state and the stored rollback
  indexes. The nugget AVB app has 8 rollback slots, and its lock indexes are
  CARRIER 0, DEVICE 1, BOOT 2 and OWNER 3 (*sourced*, `nos/host/generic` `avb.proto`
  and `avb.h`). Android also uses it for Weaver (throttled secret checks) and
  StrongBox.
- **There is no public interface for a non-Android OS** (*reported*, GrapheneOS FAQ).
  So we do not get PIN throttling or a hardware-bound disk key.
- **What it does for us is still the main thing:** it stores the lock state and the
  rollback indexes that make the lock mean something. Hardware binding is later
  research (decision D12).

### 2.4 Image-based Arch versus a mutable root

The Arch lane owns the userland (`scripts/alarm/`). A verified root needs it to ship
**root images** rather than a root that `pacman` changes in place.

| | Verified image root | Mutable root on LUKS2 |
|---|---|---|
| What is verified | ABL → boot images → initramfs → every block of `/usr` | ABL → boot images → initramfs only |
| A persistent root compromise | does not survive a reboot | survives |
| `pacman -S` on the phone | no: changes go to a new image built off the phone, or into `/home` and `/var` | yes |
| `/etc`, `/var` | an overlay or bind mounts from the encrypted `home` range | on the root |
| Work in the Arch lane | an image build (read-only `/usr`, `/etc` defaults, a first-boot step) | none |

**Recommendation** (*decision*, D5):

- Design for the verified image root, since it is what "like GrapheneOS" means.
- Allow the first locked install to use a mutable encrypted root, documented as
  weaker: the boot chain is verified, the root is only encrypted.
- `xxos-verity` and the A/B ranges are ready for the image root whenever the Arch
  lane can build one.

---

## 3. Q3: updates, rollback, bad updates, lock and unlock

### 3.1 Signed updates

- **Images are built and signed off the phone.** The boot key signs the chained
  images, and the root key signs `vbmeta_b`. `make-boot-images.sh --sign KEYDIR` does
  this today (section 6).
- **On the phone, an updater (proposal) checks before it writes.**
  - The new images must verify against the boot key's public half, using the same
    descriptor layout.
  - Their rollback indexes must be at least those of the running `vbmeta_b`, which it
    reads from the partition.
  - When `androidboot.verifiedbootstate` says yellow, it refuses images signed by any
    other key.
- **Then the guarded write.** The updater writes by partition name, slot B only,
  syncs, reads the image back, and compares checksums.
- **Phase 1 (stock Android on A):** updates rewrite slot B in place, so there is no
  atomic A/B for the boot images. The root is A/B inside `userdata` (2.1).
- **Phase 2 (Linux owns both slots):** real A/B. This needs a register change (N5
  forbids slot A) and marking from Linux. It is later, decision D2.

### 3.2 Rollback policy

The rules (*sourced*, AVB README):

- A locked device refuses any image whose rollback index is below the stored value
  for its location.
- The stored value rises **only** after a slot has been marked **successful**.
- Locking and unlocking clear the stored values.

Our policy (*decision*, D7):

- **Index = a date**, `YYYY-MM-DD` 00:00 UTC in seconds, stock's own scheme.
  `avb.sh --rollback 2026-12-01` writes it.
- **Raise it only for security fixes.** Then an ordinary bad update can still be
  rolled back to the previous images, and a vulnerable old build can never be
  replayed once a fixed one has booted successfully.
- **Locations** (security chip: 8; stock uses 0–4, *sourced*):

  | Location | Holds | Signed by |
  |---|---|---|
  | 5 | `vbmeta_b` | root key |
  | 6 | `boot` (chain mode) | boot key |
  | 7 | `vendor_kernel_boot` (chain mode) | boot key |

  In hash mode only location 5 is used. Stock keeps 0–4 for itself, so stock on
  slot A and Linux on slot B never raise each other's floors.

### 3.3 Bad updates and marking (P7)

- **The retry counter.** A slot made active gets **three** tries. Each boot that is
  not marked successful uses one; then the bootloader boots the other slot
  (*sourced*, 9a notes, bring-up 3.3).
- **Marking.** Marking B successful means writing one bit of `devinfo` (byte `0x35`,
  bit `0x02` on the 9a, *sourced*). Another person's caiman has the same layout:
  `devinfo` 3.19 on `sdd1`, 8 KiB, magic `DEVI`, slot A at `0x30`, slot B at `0x34`. One
  byte, `0x35: 14 -> 16`, marked B successful (*sourced*, Omamobile PR #1581). Read ours
  before trusting that (V5). That is P7 in the
  register; any `devinfo` write is also N4. **The register has to settle this before
  any lock** (decision D3).
  - **Without marking:** every third boot lands in stock Android on A, which wipes or
    overwrites our `userdata` (bring-up 3.3, *sourced* on the 9a). The stored indexes
    for 5–7 also never rise, so there is no rollback protection.
  - **With marking:** a good boot marks B. A bad update clears the mark and resets the
    tries (more `devinfo` writes), so it falls back to A after three tries. In Phase 1
    that fallback costs `userdata`, so updates should be tested on an unlocked phone
    first.
- **Rules for our updates** (*proposed*, 2026-12-26; not scripted). The ideas are from
  Wild OS Mobile's release notes; none of its code is used.
  - *Healthy before marked.* The new system marks its slot only after D-Bus, logind,
    NetworkManager, greetd, Hyprland and the shell have all been up and steady for 20 s,
    within 4 min of the start. Otherwise it reboots unmarked.
  - *One try for a new slot,* not three, so a bad update costs one boot.
  - *A failed release is never offered again* on that phone; only a newer one is.
  - *The signed index only moves forward.* The phone remembers the newest index it
    accepted and refuses an older one, so nobody can replay a stale release.
  - *The previous release must still read our data.* A changed file format ships over two
    releases: first read both, then write the new one. An upgrade never deletes or
    renames state. The release checklist includes a real rollback.
  - *A published release never changes,* and CI never holds the release key.
- **A locked phone cannot RAM-boot.** `fastboot boot` is refused when locked
  (*assumed*, AOSP locking page), so there is no write-free test of a new kernel on a
  locked phone.

### 3.4 Lock and unlock

- **Both wipe `userdata`, clear the stored rollback indexes, and need a confirmation
  on the phone** (*sourced*, 1.1).
- **Unlocking needs the OEM-unlock ability, which is not ours to set** (Q4).
- **Wipes come with every change of state.** The encrypted volume and the root are
  made after the lock (2.2), and every relock or unlock costs the owner's data. The
  backups go first (P5 and the owner's home directory).

---

## 4. Q4: the way back, as facts

- **Where the OEM-unlock ability lives.** `fastboot flashing get_unlock_ability` must
  return 1 for an unlock (*sourced*, AOSP locking/unlocking page). It follows the
  "OEM unlocking" toggle, which survives factory resets and needs a confirmation on
  the device (*sourced*).
  - On Android it is stored in two places:
    - the last byte of the `frp` partition (*sourced*, `PersistentDataBlockService`);
    - through the OemLock HAL, the security chip's DEVICE lock (*sourced*,
      `nos/host/android` `OemLock.cpp`, `avb.proto`).
  - An older security-chip design allowed the BOOT lock to change only in fastboot,
    with CARRIER and DEVICE clear (*sourced*, libese boot README). We take the same
    rule to apply on the M2 (*assumed*).
- **Can Linux read it without writing (N4)?**
  - Linux could read the last byte of `frp` read-only. That is a read, so N4 allows
    it. But it is only Android's copy, and it is not the bootloader's authority
    (*assumed*).
  - Linux has no interface to the security chip (2.3).
  - **So the authoritative check is the fastboot query, read-only (P4), right before
    every lock**, and again after any stock boot.
- **A locked verification failure.**
  - **Unmarked slot:** it falls back to A after the tries (3.3) (*assumed* for a
    verification failure).
  - **Marked slot:** whether ABL then tries A or stops in fastboot is unknown.
    Omamobile's plan treats it as no fallback (*reported*). We plan for the worst case:
    the phone stays in fastboot, and the way out is to unlock again (P15, wipes).
- **Stock on slot A as the fallback.**
  - Stock is signed by Google, so it boots green while our key is set (1.1).
  - It keeps rollback locations 0–4, while ours are 5–7, so a stock boot never blocks
    ours.
  - Its rollback floor matters for N2. After a lock clears the stored values, stock's
    own successful boots raise 0–4 again to stock's level. That is no lower than
    before, so N2 holds as long as nothing older than the floor is ever flashed.
  - **Cost:** stock rewrites `efs`, `persist` and `modem_userdata`, and wipes or
    overwrites our `userdata` (bring-up 3.3; Omamobile notes, *reported*).
- **What still works while locked:**
  - **`fastboot flash` and `flash-all` do not:** a locked bootloader refuses flashing
    (*sourced*).
  - **Recovery sideload:** stock recovery accepts Google-signed full OTAs while
    locked (*reported*, Google's OTA page). But recovery is part of the active slot's
    boot images; with B active, "recovery" is ours. Reaching stock recovery means
    making A active.
  - **Switching slots:** whether `fastboot --set-active` is allowed while locked is
    *assumed* yes and unverified (V12).
  - **Unlocking again** (P15) always works from fastboot while
    `get_unlock_ability` = 1. It is **the** way back.

Every one of these becomes a precondition in section 9.

---

## 5. Q5: keys

Two keys, as GrapheneOS and Omamobile structure theirs (*decision*, D4).

| Key | Signs | Where | Rotation |
|---|---|---|---|
| **root** (RSA-4096) | `vbmeta_b` only; its public half is `avb_custom_key` (`avb.sh pkmd`) | offline: two encrypted copies, never on the build machine except for a signing session | only by unlock → new key → relock (two wipes) |
| **boot** (RSA-4096) | the chained images, `boot` and `vendor_kernel_boot` (chain mode) | the build machine, encrypted at rest | a new `vbmeta_b` signed by root, carrying the new boot key's chain descriptor |

- **Hash mode** (one key in practice, `--mode hash`): every update rewrites
  `vbmeta_b` with the root key. Simpler, but the root key is needed for every release.
- **A lost boot key:** rotate it with the root key, as in the table.
  - **A lost root key:** no new `vbmeta_b` can be made. In chain mode, updates
    continue through the boot key until a compromise forces an unlock.
  - **A leaked root key:** anyone can sign images our locked phone boots in yellow.
    Unlock, erase the key, reinstall.
- **The fingerprint.** The owner's record is the SHA-256 of `pkmd.bin`;
  `make-boot-images.sh --sign` prints it in `FLASH-PLAN.txt`. AOSP's boot-flow page
  says the yellow screen shows the first 8 hex digits and continues after 10 s.
  GrapheneOS says Pixel 6 and later show the whole SHA-256 (*sourced*, both). They
  conflict; check it on the phone (V14). Compare against the record at every yellow
  boot until the owner is satisfied.
- **Test keys** (`avb.sh test-keys DIR`) are throwaway. They live in
  `/media/Working-Storage/xxos-pixel/avb-test-keys/` only, and are never committed.
  **A phone is never locked with them** (*decision*, D4): their private halves sit
  unencrypted on a development disk. They may be set in `avb_custom_key` on an
  unlocked phone for the pre-lock test.
- **The real key ceremony is the owner's** (D4). Generate the keys offline, record the
  fingerprint on paper, keep two encrypted copies, and do not copy the root key to the
  build machine outside a signing session.

---

## 6. Design and tooling (code, in this branch)

`scripts/pixel/avb/avb.sh` runs the pinned AOSP avbtool (commit `761178607206`, sha256
`e5a664a3…749b`). It is used as a tool, not copied into the repository.

| Command | What it does |
|---|---|
| `test-keys DIR`, `keys KEYDIR`, `pkmd KEYDIR OUT` | keys, fingerprints, the `avb_custom_key` blob |
| `sign IMGDIR KEYDIR` | hash footers on the five slot-B images, signed by the boot key |
| `vbmeta IMGDIR KEYDIR` | `vbmeta_b` at location 5, signed by root |
| `hashtree IMAGE` | dm-verity tree plus `IMAGE.verity` parameters |
| `verify IMGDIR KEYDIR` | everything against the keys and, optionally, the stock descriptors |

`vbmeta IMGDIR KEYDIR` has these options:

- `--mode chain`: `boot` at 6 and `vendor_kernel_boot` at 7, chained to the boot key;
  the others as hash descriptors. `--mode hash`: all five as hash descriptors.
- `--stock`, `--stock-parts`: copy the listed firmware hash descriptors from a stock
  `vbmeta`.
- `--root`: include a root image's hashtree descriptor.

**Rules the tool enforces:**

- It refuses locations 0–4 and anything at 8 or above.
- It never sets the verification-disabled or hashtree-disabled flags.
- It writes no key inside the repository.

`make-boot-images.sh --sign KEYDIR [--rollback DATE]` produces signed images,
`vbmeta_b`, `pkmd.bin`, the vbmeta digest and a **signed** `FLASH-PLAN.txt`.
`check-flash-plan.sh` checks every plan before it is written. This is the exception to
the wording of bring-up 3.7 that the owner should know about:

- **An unsigned plan** still refuses `vbmeta`, `flashing`, `oem`, erase, format, slot A
  and slot switches, exactly as 3.7 says.
- **A signed plan** additionally allows these three, each tagged "owner OK at the
  time":
  - `fastboot flash vbmeta_b` (P13);
  - `fastboot flash avb_custom_key` (P12);
  - the read-only query `fastboot flashing get_unlock_ability` (P4).

  It still refuses `vbmeta` and `vbmeta_a`, other vbmeta partitions, lock and unlock
  even in comments, erase, `--slot`, `set_active`, `oem` and disable-verification.
- **The lock is never a plan line.** The signed plan describes it and points here.

Tests: `avb/test-avb.sh` (68 checks: sign, chain and hash modes, stock descriptors,
tampering of every image and of the chain, root hashtree, and originals untouched) and
`test-flash-plan.sh` (54 checks). Results are in `LANE-REPORT.md`.

**The pre-lock digest:** `avb/vbmeta.digest.sha256` is what ABL should report as
`androidboot.vbmeta.digest` when it loads our `vbmeta_b` (section 9, step 3).

---

## 7. Initramfs: what is code and what is a proposal

### 7.1 Code, in this branch

- **`scripts/pixel/initramfs/xxos-verity`** (busybox sh) maps the root through
  dm-verity, using parameters carried by the signed initramfs.
  - Commands: `check`, `table`, `verify` and `open`. `open` uses `veritysetup open`,
    or `dmsetup create --readonly` with the same table.
  - The parameters file is parsed, never sourced. Unknown, duplicate and missing names
    are refused, and every value is checked: hex, lengths, block sizes, and an offset
    on the block grid outside the data.
  - On corruption the phone restarts (the default, as Android does) or panics.
  - Any failure exits non-zero with nothing mapped. The caller must never fall back to
    an unverified root.
- **`scripts/pixel/initramfs/test-xxos-verity.sh`** builds a root image with an avbtool
  tree on the desk. It then runs 49 checks under the host's sh and under the
  initramfs's own arm64 busybox (`TEST_BUSYBOX`, run through user-mode
  `qemu-aarch64`):
  - the parameters are accepted, and the table is exact;
  - `veritysetup verify` passes;
  - one changed data byte, one changed tree byte and another root hash are each
    caught;
  - the exact `veritysetup` and `dmsetup` arguments are checked through stubs;
  - bad parameter files are refused.

### 7.2 Proposals: these depend on the Arch lane and a kernel build

Not written as code here, because they depend on the userland the Arch lane owns and
on a kernel that has not been built yet.

1. **Release mode in `init`**, used when `/etc/xxos/verity.params` exists:
   - accept only `xxos.root=verity:PARTLABEL=<name>`, or the A/B ranges inside LUKS;
   - refuse `ram`, `usb` and plain `PARTLABEL=` roots;
   - run `xxos-verity open`, then mount `/dev/mapper/xxos-root` read-only and switch.
   - Bring-up mode stays as it is when the file is absent.
2. **`make-initramfs.sh --release`:**
   - installs `xxos-verity` and the parameters (`XXOS_VERITY_PARAMS=IMAGE.verity` →
     `/etc/xxos/verity.params`);
   - leaves out the USB gadget root shell, telnet and the console getty;
   - adds `dmsetup` and `veritysetup`/`cryptsetup` (Debian `dmsetup` and
     `cryptsetup-bin` through `EXTRA_PACKAGES`, or the Arch userland's builds, which
     is the Arch lane's choice).
3. **Disk guards in release mode.** `guard_disks` keeps everything read-only except
   `userdata`, which only the dm devices use.
4. **Setup mode and the PIN pad** (2.2): a small framebuffer and evdev program, the
   LUKS2 setup, and the root intake checked against a digest.
5. **The updater** (3.1), on the Arch side.

### 7.3 Proposed kernel config fragment (not applied)

`xxos-mainline.config` has none of these today. The kernel lane applies them, and a
build on the build host checks them. That build cannot happen here: the host lacks
flex, bison, bc, lz4 and dtc.

```
CONFIG_BOOT_CONFIG=y            # androidboot.* values in /proc/bootconfig
CONFIG_BLK_DEV_DM=y
CONFIG_DM_VERITY=y
CONFIG_DM_CRYPT=y
CONFIG_CRYPTO_XTS=y
CONFIG_CRYPTO_AES_ARM64_CE_BLK=y
CONFIG_CRYPTO_SHA256_ARM64=y
CONFIG_CRYPTO_USER_API_SKCIPHER=y   # cryptsetup's keyslot crypto
# optional: CONFIG_DM_VERITY_FEC, CONFIG_DM_INTEGRITY (D6), CONFIG_DM_INIT
```

Before applying the fragment, check the option names against the pinned tree; the
arm64 crypto symbols have been renamed across kernel releases (*assumed*). Then check
the resulting `.config` with `scripts/config` or `make olddefconfig`.

---

## 8. Proposed register rows (not applied)

These replace or add to bring-up 3.7 **only when the owner approves each one**
(decision D1). Every step still needs the owner's OK at the time, each time.

**Revised never-rows:**

| # | Proposed text |
|---|---|
| N3 | `fastboot flashing lock` while any image on the phone is signed by neither Google nor the root key in `avb_custom_key`, or while any precondition of verified-boot-plan section 9 is unmet. Never with test keys. |
| N6 | Flash `vbmeta` or `vbmeta_a`, or any vbmeta with verification or hashtree disabled. Set `avb_custom_key` only under P12. |

**New permitted rows:**

| # | Step | Preconditions | Risk and reversal |
|---|---|---|---|
| P12 | `fastboot flash avb_custom_key pkmd.bin` | unlocked; `get_unlock_ability` = 1; `product` caiman; pkmd SHA-256 equals the owner's record | none while unlocked (*assumed*); reversed by `fastboot erase avb_custom_key` while unlocked, as an owner step described in section 10 and never a plan line |
| P13 | `fastboot flash vbmeta_b vbmeta.img` (signed plan only) | unlocked; `avb.sh verify` passed against the same keys; slot B's firmware matches the build of any copied stock descriptors | none while unlocked (orange boots anyway, *assumed*); reversed by stock's `vbmeta.img` to `vbmeta_b` or `flash-all` (P11) |
| P14 | `fastboot flashing lock` | **all of section 9**; a later day than P12 and P13; the owner at the bench | wipes `userdata`; reversed only by P15 (another wipe) |
| P15 | `fastboot flashing unlock` (again) | `get_unlock_ability` = 1; backups taken | wipes `userdata` and clears the stored rollback indexes; this is the way back |

**Amendment to bring-up 3.7's text:** "make-boot-images.sh refuses ... vbmeta ...
`flashing`" becomes: "in an unsigned plan; a signed plan may also contain P12, P13
and the read-only `get_unlock_ability` query (verified-boot-plan section 6)."

**Marking, decision D3:** P7 "mark it successful" from a running Linux is a
one-bit `devinfo` write. Either approve it as a named, narrow exception to N4 (byte
and bit read on caiman first, read-back checked), or a locked install cannot stay on
slot B (3.3).

---

## 9. The relock procedure

**Preconditions.** All must hold, each checked on the day, with the owner at the
bench:

1. **The OEM-unlock ability.** `fastboot flashing get_unlock_ability` returns **1**
   (P4).
   - In stock Android, the "OEM unlocking" toggle is on and no Google account is
     signed in, so that factory-reset protection cannot hold the toggle (*assumed*).
   - Re-check after any stock boot.
2. **The serial console is off.** `oem uart` is turned off again (undoing P2). It is
   refused once locked (bring-up 3.6), so it must be done first.
3. **The pre-lock test passed on an earlier day.** The steps:
   1. Flash the real signed images (P6, P13) and our key (P12) while unlocked.
   2. Make slot B active (P7).
   3. Boot slot B.
   4. In `/proc/bootconfig` (or `/proc/cmdline`), check these values:
      - `androidboot.vbmeta.digest` equals `images/slot-b/avb/vbmeta.digest.sha256`;
      - `androidboot.verifiedbootstate` is `orange`;
      - no verification-error property is present. Its name on Pixels is *assumed*;
        record the whole file for comparison.

   The digest proves that ABL loaded our `vbmeta_b`, not that a locked ABL would
   accept it. So `avb.sh verify` must also pass on the very files that were flashed.
4. **Marking works** (D3). Linux marked B successful, and B survived **four**
   consecutive boots without falling back to A.
5. **Stock on A.** Slot A holds a stock build at or above the anti-rollback floor
   (N2). Slot B's `version-bootloader` equals the build whose descriptors
   `vbmeta_b` copies (P4).
6. **Backups.**
   - P5 backups of the NV partitions, checksummed, off the phone.
   - The owner's data backed up; it will be wiped.
7. **The way back is ready.**
   - The factory zip `caiman-cp1a.260505.005-factory-28248db3.zip` (sha256
     `28248db36a62…83d3`) is on the desk, or a newer one at or above the floor.
   - Section 10 is printed.
8. **The fingerprint.** The SHA-256 of `pkmd.bin` is recorded on paper, and the plan
   prints the same value.
9. **The keys.** They are the owner's real keys, not test keys (N3 as proposed).
10. **The software is ready.** The release initramfs (7.2) has no debug shells, and
    the kernel has the config of 7.3.

**Steps (P14):**

1. In bootloader fastboot, with slot B active, run `fastboot flashing lock` (owner OK
   at the time). Confirm on the phone; it wipes `userdata`.
2. The phone reboots into the yellow screen. Compare the fingerprint with the record.
   **If it differs:** power off and go to section 10 (unlock again).
3. Setup mode creates LUKS2 and the root (2.2). Linux boots and marks B successful.
4. Check `/proc/bootconfig`: `verifiedbootstate` is `yellow`, and the digest equals
   the record.
5. After the next marked boot, the stored rollback indexes for locations 5–7 have
   risen. That cannot be read from Linux; it is inferred.

---

## 10. The way back

**Unlocked:**

- Power + Volume Down into fastboot, make slot A active (P7, owner OK at the time),
  reboot. This is the same as bring-up 3.3.
- To remove our key: `fastboot erase avb_custom_key` (owner OK at the time; never a
  plan line). To restore everything: P11 `flash-all` at or above the floor.

**Locked**, in order of cost:

1. **An unmarked bad B** falls back to stock A after the tries. Stock may wipe our
   `userdata`. Then fix B from an unlocked state (step 3).
2. **Make A active from fastboot.** If `--set-active` is allowed while locked (V12),
   stock A boots green. It costs our `userdata`, and the phone stays locked.
3. **Unlock again** (P15): fastboot, `fastboot flashing unlock`, confirm on the
   phone.
   - It wipes `userdata` and clears the rollback indexes.
   - Then follow the unlocked path above.
   - It needs `get_unlock_ability` = 1, which is why that is precondition 1 and is
     re-checked.
4. **Recovery sideload** of Google's full OTA: only through stock recovery on the
   active slot, so after step 2. It installs stock on the other slot and may raise the
   floor (P10).

**Dead ends:**

- `get_unlock_ability` = 0 together with a bad B and no way to make A active. Nothing
  public recovers this (no USB rescue on zumapro, bring-up 3.7). Precondition 1 and
  the never-test-keys rule exist for this case.
- Any write to bootloader partitions. N1 still holds.

---

## 11. Development mode (unlocked, unsigned)

Everything in the bring-up plan stays as it is:

- the phone unlocked, in the orange state;
- RAM boots (P3) and unsigned slot-B images with development-key footers;
- `make-boot-images.sh` without `--sign`, so an unsigned plan with no vbmeta and no
  `flashing`.

**An intermediate mode:** our key in `avb_custom_key`, still unlocked. It changes
nothing about what boots (*assumed*), and it is where the pre-lock test runs.

Moving from development mode to the locked mode always goes through the wipe of
P14, and back through the wipe of P15.

---

## 12. Unverified items that need the phone (P-steps)

| # | What | Register | Confidence today |
|---|---|---|---|
| V1 | `get_unlock_ability` returns 1 | P4 | likely: the phone is already unlocked |
| V2 | The names of stock's `androidboot.*` values in `/proc/bootconfig` on slot A (read-only) | none (read) | reported |
| V3 | ABL loads our `vbmeta_b` with our key set, unlocked: digest matches, and it does not ask for other partitions | P6, P13, P12, P7 | assumed |
| V4 | Whether ABL passes vbmeta cmdline descriptors (only a cross-check for us) | as V3 | unknown |
| V5 | The `devinfo` successful-bit for caiman, and marking from Linux | P7, D3 | the 9a, and one other caiman (PR #1581) |
| V6 | dm-verity root from `userdata` on the phone (kernel 7.3 + `xxos-verity`) | P6 | desk-tested only |
| V7 | `cryptsetup benchmark` and Argon2id cost on the phone | none (RAM boot, P3) | unknown |
| V8 | Touch or key input in the initramfs for the PIN pad | P3 | unknown |
| V9 | Four marked boots without fallback | P7 | unknown |
| V10 | The first locked yellow boot | P14 | likely, from GrapheneOS |
| V11 | What a locked ABL does with a marked B that fails verification | none (cannot be tested safely) | unknown; assume the worst |
| V12 | `fastboot --set-active` while locked | P7 | assumed |
| V13 | Unlock again restores the development state | P15 | sourced in general |
| V14 | The yellow screen shows 8 hex digits or the full SHA-256 | P14 | the two sources conflict |

---

## 13. Decisions for the owner

**Owner, 2026-12-05: "I like your recommendations."** That settles the recommended option of D2 to D9 and D11:
lock in Phase 1 first; Linux marks slot B successful (D3, in principle: the `devinfo` write becomes its own
owner-gated register row when it is implemented); two keys, never lock with test keys; a verified image root as the
target; a passphrase for the disk, dm-integrity not at first; date rollback indexes raised only for security fixes;
`pvmfw` in `vbmeta_b` for the first lock; restart on corruption; lock first only a phone whose wipe costs nothing.
Still open: **D1** (the register rows stay as they are until approved row by row), D4's key location and ceremony,
D10 and D12. Every phone step still needs owner OK at the time.

- **D1. The register rows** of section 8: revised N3 and N6, and P12, P13, P14 and
  P15. Approve, narrow or refuse each.
- **D2. Phases.** Recommended: lock in Phase 1 (stock on A as the fallback, Linux on
  B), with Phase 2 (Linux on both slots, N5 revised) later. Or wait for Phase 2.
- **D3. Marking B from Linux** (a `devinfo` bit, an N4 exception). This is a must for
  any lock.
- **D4. Keys:**
  - two keys (recommended) or hash mode with one;
  - where the root key lives;
  - who runs the ceremony;
  - never locking with test keys (recommended).
- **D5. The root:**
  - a verified image root (recommended target; needs the Arch lane), or a mutable
    encrypted root for the first lock, documented as weaker;
  - the A/B ranges inside `userdata`.
- **D6. The disk secret:** a passphrase (recommended) or a 6-digit PIN; the Argon2id
  cost; dm-integrity (recommended: not at first).
- **D7. Rollback indexes:** dates, raised only for security fixes (recommended).
- **D8. Stock descriptors in `vbmeta_b`:** `pvmfw` (recommended for the first lock),
  more, or none.
- **D9. On corruption:** restart (recommended) or panic.
- **D10. The kernel fragment** of 7.3, for the kernel lane.
- **D11. Which phone is locked first.** Only a phone whose wipe costs nothing.
- **D12. Hardware binding** of the disk key (security chip or Trusty): later research.

---

## 14. Credit

Omamobile's security plan for the Pixel 7 Pro (`docs/SECURITY-PLAN.md`, read at commit
`c6d2172`) worked through the same problem before us. We read it as background and
copied nothing; the code and the text here are our own. It shaped five things in this
plan:

- an offline root key that signs only `vbmeta_b`, with a build-machine key for the
  chained images;
- date-valued rollback indexes, raised only for security fixes;
- creating the encrypted volume in the initramfs **after** the lock's wipe, and
  checking the first root against a digest carried by the signed boot image;
- a framebuffer PIN pad feeding `cryptsetup`, with the debug channels closed while it
  is up;
- treating unlock-again as the way out of a bad locked boot.

Our rollback locations, the tooling and its checks are specific to the 9 Pro and are
ours. GrapheneOS's install documentation is the public proof that a locked Pixel with
a custom key works.

## 15. Sources

- AVB README (libavb, avbtool, rollback, custom keys), pinned avbtool at
  `761178607206f4cb2af79ed9eec52d8cbd814adb`:
  https://android.googlesource.com/platform/external/avb/+/refs/heads/main/README.md
- Boot flow and states: https://source.android.com/docs/security/features/verifiedboot/boot-flow
- Device state: https://source.android.com/docs/security/features/verifiedboot/device-state
- Locking and unlocking: https://source.android.com/docs/core/architecture/bootloader/locking_unlocking
- A/B updates: https://source.android.com/docs/core/ota/ab and
  https://source.android.com/docs/core/ota/ab/ab_implement
- OEM-unlock storage: https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/services/core/java/com/android/server/pdb/PersistentDataBlockService.java
- The security chip's AVB app: https://android.googlesource.com/platform/external/nos/host/generic/+/refs/heads/main/nugget/proto/nugget/app/avb/avb.proto
  (and `nugget/include/avb.h` in the same repository)
- OemLock HAL: https://android.googlesource.com/platform/external/nos/host/android/+/refs/heads/main/hals/oemlock/OemLock.cpp
- The earlier boot-lock design: https://android.googlesource.com/platform/external/libese/+/master/apps/boot/README.md
- GrapheneOS: https://grapheneos.org/install/cli, https://grapheneos.org/install/web,
  https://grapheneos.org/faq, https://grapheneos.org/features#setup-wizard,
  https://attestation.app/about
- The bring-up plan: `docs/pixel-9-bringup.md` sections 3.1–3.8
