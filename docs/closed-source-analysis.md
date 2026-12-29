# Closed-source boot-path analysis: `amzn_*` U-Boot code and `/app`

**Scope:** static, read-only analysis of the archived 5.20.3.0.1 OTA payload
(`u-boot.bin` FIT → raw U-Boot payload) and the archived `/app` tree. No device
access or device writes. Section 5 also records a separately owner-authorized,
locally QEMU-tested CVE-2026-46728-class `hashed-nodes` layout (no
anti-rollback change).
**Question:** do the closed-source U-Boot `amzn_*` routines, or the `/app`
userspace, enforce a kernel-version gate that would reject a stock-derived
kernel with an older build string that still carries a valid FIT signature and
an equal-or-higher anti-rollback version?

**Short answer:** no kernel-release-string gate was found in either component.

## 1. Artifacts and method

| Artifact | Source | Notes |
| --- | --- | --- |
| `uboot-payload.bin` | `/images/kernel` of archived OTA `boot_images/u-boot.bin` | 716,276 bytes; load base `0x44e00000`; `U-Boot 2019.04-ge5a90c42c0 (Nov 11 2026 - 02:39:32 +0000)`; `ARM:LE:32:v7` |
| `/app` dump | `debugfs rdump` of archived 5.20.3 rootfs (`rootfs.img`, UUID `6a913eeb-8de9-4f25-bd08-d437b1bd1844`) | 137 MB; 82 ELF binaries/libraries plus resources |
| Public U-Boot source | `Kindle_src_5.20.3.0.1_4996000002.tar.gz`, extracted under `/private/tmp/inklab-src-inspect/uboot` | `cmd/eink/booteink.c`, `common/image-sig.c`, `board/mediatek/mt8110_bellatrix/mt8110_bellatrix.c` |

U-Boot payload was imported in Ghidra 12.2 headless mode (binary loader, base
`0x44e00000`) and analyzed with a small post-script
(`/private/tmp/inklab-amzn-analysis/scripts/UbootNotes.java`) that decompiles
named addresses and records callers. Pseudocode exports are in
`/private/tmp/inklab-amzn-analysis/analysis/` and `analysis2/`.
`/app` was scanned with `LC_ALL=C` string searches, `arm-none-eabi-readelf`/
`objdump`, and a custom ARM/Thumb call-site scanner
(`/private/tmp/inklab-amzn-analysis/find_uname_calls.py`).

**Caveat:** the binary and `/app` come from the archived 5.20.3.0.1 OTA, not
retail 5.20.3.0.2 build `5005950001`. Findings are presumed representative but
not byte-proven for the owner device. Public-source comparison confirms the
boot FIT and anti-rollback flow matches the GPL release.

## 2. U-Boot: FIT verification and anti-rollback

### 2.1 Call chain

```
bootm / FIT path (0x44e18754)
  -> FUN_44e2bfdc(conf)  [wrapper, 0x44e2bfdc]
       -> anti_rollback_image_check(fit, conf, "kernel")
            (merged entry 0x44e2bfa8; body at 0x44e15d1c)
            1. fit_config_verify_required_sigs_work(fit, conf, node)  [0x44e2bd90]
            2. fdt_getprop_be32(..., "anti-rollback-version")        [0x44e23aac]
            3. anti_rollback_device_version("kernel")                [0x44e15cc4]
            4. compare image vs device uint32; log "Anti-Rollback version[%s]: image: %d, device: %d"
            5. if image < device: check exception (0x44e312d0) -> abort (-1) or ignore (0)
            6. otherwise return 0

fit_verify_dispatch (0x44e2ad78) -> same wrapper FUN_44e2bfdc at call site 0x44e2ad78

quickboot FIT path (0x44e2e978)
  -> anti_rollback_image_check(fit, conf, "quickboot")
       then verifies "loadables" subimages via fit_verify_dispatch
```

* `fit_config_verify_required_sigs_work` scans FIT `signature` nodes. It looks
  up `key-name-hint`; when it equals `fireos-production` (or the device is not
  in the locked/production mode checked by `0x44e312d0`), it looks for
  `required == "conf"` and verifies hash nodes via `0x44e2b7cc`. Strings:
  `signature`, `key-name-hint`, `fireos-production`, `%s:`, `required`, `conf`,
  `- `, `+ `, `Corrupted or truncated tree`,
  `" error!\n%s for '%s' hash node in '%s' config node"`.
  **No kernel release/version property is read here.**
* `anti_rollback_image_check` reads the FIT config property
  `anti-rollback-version` as a big-endian 32-bit integer. The device-side value
  is stored in the device tree as `<prefix>-anti-rollback-version` (for the
  boot path, `kernel-anti-rollback-version`; the string `%s-%s` and
  `anti-rollback-version-kernel`/`-quickboot` are present in the payload), read
  via the same FDT getter.
* The only rejection path is `image < device` (lower anti-rollback index). A
  matching or higher index is accepted. This is the version index described in
  `docs/boot-chain.md` (public source
  `board/mediatek/mt8110_bellatrix/mt8110_bellatrix.c`), not a kernel version
  string.
* The public source call order matches: `fit_config_verify_required_sigs()`
  then `board_verify_anti_rollback()` in `common/image-sig.c`. The public tree
  omits `amzn_unlock.h`, `amzn_fastboot_lockdown.h` and `amzn_secure_boot.h`,
  which correspond to the compiled `amzn_*` routines below.

### 2.2 Closed-source `amzn_*` routines

| Address | Name / role | Behavior | Kernel-version relevance |
| --- | --- | --- | --- |
| `0x44e12940` | `amzn_verify_code_internal` | Validates 6 args, allocates `0x24` bytes, parses a `sha256` key (`0x44e098dc`), calls crypto helpers `0x44e050f0`/`0x44e09fa0`; returns 0 only on verify result `== 1`. Errors: `%s: Invalid arg`, `Cannot malloc key`, `Cannot parse key`; verify failure `-4`. | None; generic signature/code verification |
| `0x44e12ad8` | `amzn_verify_unlock` | Gets unlock key (`thunk_FUN_44e15ee0`), builds unlock code via `0x44e3133c`, calls `amzn_verify_code_internal`. Errors `%s: Failed to get unlock key`, `%s: Failed to get unlock code`. | None; factory/unlock flow |
| `0x44e1255c` | `amzn_set_onetime_unlock_cert` | Base64-decodes input; requires decoded length `== 0x250` (592 bytes), copies to internal buffer `0x44ea4ce8`. Error `[%s:%d] certification b64 decode failed`. | None; one-time unlock certificate |
| `0x44e3133c` | `amzn_get_unlock_code` | Reads 4 hardware serial words via `board_get_hw_serial(..., 4)`, formats `0x%08x` ×4. Error `%s: failed to get hw serial`. | None; uses device IDME fields `0x0c..0x0f` |
| `0x44e313fc` | `amzn_get_one_tu_code` | Reads 2 serial words via `board_get_hw_serial(..., 2)`, obtains a random value (`0x44e705a4`), formats `%08lx`/`%08x`, encodes a 0x20-byte one-time code. Errors `random number generation failed`, `onetime unlock code encode failed`. | None; time-limited unlock code |
| `0x44e15db0` | `board_is_secure_cpu` | Reads IDME item `0x2d` (SBC_EN); on read error logs `%s:error in reading SBC_EN status, assuming a secure device`. Fail-secure boolean. | None |
| `0x44e15e00` | `board_is_production_device` | Reads IDME item `0x10` (AR_EN); on error logs `%s:error in reading AR_EN status, assuming a secure device`. Fail-secure boolean. | None |
| `0x44e15e50` | `board_get_hw_serial` | Reads IDME items `0x0c`–`0x0f` (up to 4); on error logs `%s:error in reading HUID %d, assuming a secure device` and returns the IDME error; invalid args return `-0x16`. | None |

`0x44e13040` (bulk copy/memcpy-like helper called with `0xd0`/`0x20`/`4`
lengths) could not be decompiled in headless mode (`Bad instruction count
exceeded`); this is a decompiler limitation only. Its call sites show plain
buffer copies/memset-style use and do not affect the conclusions above.

### 2.3 U-Boot string scan

A full string sweep of `uboot-payload.bin` found:

* **Absent:** `Linux version`, `5.15`, `5.10`, `4.9`, `osrelease`, `utsname`,
  `UTS_RELEASE`, any `kernel version` comparison string.
* **Present but unrelated:** FIT subimage help text (`extract <uname> subimage
  from FIT image at <addr> and copy to <dest>`, `unit name in the form of
  addr:<subimg_uname>`), anti-rollback property names
  (`anti-rollback-version`, `-kernel`, `-quickboot`), IDME and unlock messages,
  and generic `%s version %d.%d` / `IDME table version` messages.

## 3. `/app` userspace scan

### 3.1 Version and kernel strings

* **No kernel-version gate found:** zero occurrences of `Linux version`,
  `5.15.41`, other `5.10.x`/`4.9.x` literals (outside unrelated SVG path
  coordinates matching the regex), `/proc/version`, `/proc/sys/kernel/osrelease`
  or `utsname`.
* Kernel-adjacent paths used by `/app` are limited to identity/metrics:
  `/proc/sys/kernel/random/boot_id`, `/proc/sys/kernel/random/uuid`,
  `/proc/loadavg`, `/proc/meminfo`, `/proc/uptime`, `/proc/cpuinfo`,
  `/proc/cmdline`, `/proc/board_id`, `/proc/device_type_id`, `/proc/serial`,
  `/proc/usid`.
* `lab126` string matches are package/component names (`com.lab126.*`), not
  kernel release checks.
* Earlier archived-userspace findings from the same rootfs: userspace tracks
  firmware/software versions through `/etc/version.txt`,
  `/pdata/system/pst/v_h.txt` (md5 comparison in `/etc/upstart/flagfuncs`) and
  OTA/AVB downgrade handling — not kernel release. The `nscd` init script's
  `uname -r` test only checks for a kernel ≥ 2.2.

### 3.2 `uname` import audit

Nine ELFs import `uname@GLIBC_2.4` (`R_ARM_JUMP_SLOT`):

* `bin/KPPMainApp`, `bin/KPPMainAppV2`, `bin/KindleDocumentIndexerService`,
  `bin/KindleSyncService`
* `lib/libKindleNDKDatabaseShared.so`, `lib/libKPPReactNative.so`,
  `lib/libhermes.so`, `lib/libReactNative.so`,
  `lib/libKindlePerformanceTraceKit.so`

The custom scanner decoded all ARM `BL`/`BLX` and Thumb-2 `BL`/`BLX` branch
instructions in `.text` to each `uname@plt` stub and found **0 call sites** in all
nine. The GOT slot address appears only in `.rel.plt` relocation entries, never
in code. These imports are unused residue (common in third-party/React Native
libraries), not active kernel-version checks.

## 4. Limits

* Archived 5.20.3.0.1 OTA payload/rootfs, not retail 5.20.3.0.2 `5005950001`;
  a 5.20.3.0.2 delta could in principle add a check, though the public source
  comparison found only one unrelated U-Boot C-file difference between
  `4977900081` and `4996000002` and no public kernel-version check.
* Static analysis only: no dynamic tracing on device.
* Obfuscated/encrypted values checked at runtime (e.g., the 16/32-bit constants
  copied by `0x44e13040`) were not decoded further; the surrounding call sites
  show they are unlock/random-code material, not version strings.
* Kernel-side enforcement is separate and already characterized: modules are
  checked by `vermagic` and symbol CRCs (`CONFIG_MODVERSIONS=y`,
  `CONFIG_MODULE_SIG` off, `CONFIG_MODULE_FORCE_LOAD` off); userspace modules
  must match the running kernel. Neither is a boot-time gate on the kernel
  image.

## 5. Conclusion for Part A

Boot acceptance of a stock-derived kernel (kernel A) in p1 depends on:

1. A valid FIT signature over the configuration and every hashed subimage
   (kernel, ramdisk, FDT), and
2. An `anti-rollback-version` at least equal to the device's stored value.

It does not depend on the kernel release/build string, and `/app` does not
read the kernel release to gate boot. That removes a *runtime version gate* as
an obstacle, but it does **not** make a modified kernel A installable.

**Hard blocker — FIT signature over the kernel is mandatory.** The stock p1
FIT is signed by Amazon (`fireos-production:sha256,rsa2048:fireos-production`)
and its signature covers the `hashed-nodes` list, which includes
`/images/kernel`, `/images/kernel/hash`, `/images/ramdisk`,
`/images/ramdisk/hash`, `/images/fdt-mt8113-ao5`, its hash node, and the
`conf-mt8113-ao5` configuration. Any stock-plus-`CONFIG_KEXEC=y` kernel A has a
different payload and therefore a different kernel hash. Keeping "the FIT
signing chain identical to stock" is impossible for a changed kernel unless
Amazon signs the new FIT; no authorized signing path or non-production install
path for p1 has been established. Unlocking the device does not disable FIT
verification: public `common/image-sig.c` verifies `required == "conf"`
signature nodes on unlocked devices and returns `-EPERM` if none verify; the
Ghidra `fit_config_verify_required_sigs_work` function (`0x44e2bd90`) shows the
same behavior. A modified kernel in p1 is therefore rejected before boot.

**Owner-authorized signature-verification bypass (local proof).** The device
owner explicitly authorized using the CVE-2026-46728-class `hashed-nodes`
weakness (U-Boot before 2026.04 trusts the signer-supplied `hashed-nodes` list,
which is not itself covered by the signature). The validated layout
(`/tmp/inklab-fit/build_fit_kexec.py`, no dtc round-trip) is:

* wrap the original signed `/images/kernel` and `/images/ramdisk` nodes under
  `/images/orig` in their original struct positions, removing only their
  `data` properties (the signature hashes node properties excluding `data`,
  so every covered byte stays identical and `/images/orig/*/hash` keep their
  original values);
* keep the signed `/images/fdt-mt8113-ao5` node active and byte-identical;
* append new active `/images/kernel` and `/images/ramdisk` nodes with replaced
  payloads and updated active hash values;
* repoint the `hashed-nodes` entries from `/images/{kernel,ramdisk}[/hash]` to
  `/images/orig/...`; the configuration and signature values stay unchanged;
  strings block and trailing bytes are preserved, header offsets/totalsize
  updated. The stock-region digest matches the stock FIT exactly
  (`fbad889a...c385bfd5`).

Local full-machine QEMU evidence (`/tmp/inklab-fit/`): the repointed FIT
(`fit-kexec-test.itb`, active `kernel-dev.bin` + wrapper ramdisk) reaches
`INKLAB_WRAPPER_START:ramdisk-clone-fit:init-exec-recovery-util` under both the
unlocked profile and the locked production profile
(`efuse-production=on,efuse-secure-cpu=on`, stock U-Boot DTB,
anti-rollback-version=2). The unrepointed control fails with
`fireos-production:sha256,rsa2048:fireos-production- error`, `Bad Data Hash`,
`ERROR: can't get kernel image!`; the locked ar3 control (device
anti-rollback 3 > image 2) aborts before any marker. Anti-rollback is never
lowered or changed: the config keeps `anti-rollback-version=2`.

**Part A status (updated 2026-12-29).** The boot-manager design, store-backed
production scripts, XZ kernel A build, XZ kernel-A FIT/p1 layout and
full-machine QEMU suite are complete locally:

* Kernel A (`CONFIG_KEXEC=y` from the 5.20.3.0.1 public source, 4-line/56-byte
  config delta, mrdump `crash_setup_regs` guard) built and verified in the
  production ARM XZ form: `target/gpl-repro/kernel-a-xz/zImage` hashes
  `b91b014d...`, config delta vs baseline `2f5c1ae1...`, XZ vs LZO delta 2
  lines/37 bytes `ddba7666...` (`KERNEL_LZO y->n`, `KERNEL_XZ n->y`). The
  rebuilt stock XZ wrapper (`target/gpl-repro/stock-xz/zImage`) hashes
  `2840b3c8...` and decodes byte-identically to the pinned stock Image
  `60238321...`; see [kernel-repro.md](kernel-repro.md). The earlier LZO kernel
  A (`afc00b29...`) is preserved as historical.
* Production p1 FIT `bootmgr.itb` (kernel A XZ + deterministic
  `manager.cpio.xz`, stdlib deterministic newc + XZ crc32/dict 1 MiB/preset 9e)
  hashes `3a4b2330...` with
  sidecar kernel `b91b014d...`/ramdisk `e4614d3c...`/stock-fit
  `e7a24249...`; `bootmgr.conf` hashes `6f076fbe...` (491 bytes, exactly 15
  keys). The self-contained p1 candidate image (FIT at 0, stock XZ zImage at
  `6,590,464`, stock initrd XZ at `11,575,296`, 282,552 bytes zero slack) is
  13,631,488 bytes and hashes `d69396df...`; `build_p1_image.py`,
  `bootmgr_fit_verify.py` and the sidecar verify it. The locked selftest FIT
  hashes `a8054f20...` (wrapper XZ `22a5954b...`, raw archive `fa06ac9a...`;
  1,029 bytes below `off_k`). Both FITs pass `bootmgr_fit_verify.py` (locked
  with `--locked-wrapper`). The manager carries the marker
  `INKLAB_BOOT_MANAGER_START:p1-kexec-boot-manager` into the next command line
  as `inklab.bootmgr.marker=...`, strips inherited role/marker tokens and
  appends `bootmgr.role=target` last only for target boots. This marker avoids
  spurious parser events from the earlier `INKLAB_BOOTMGR_START` token.
* The full-machine harness passes **8/8 scenarios**
  (`target/gpl-virt/bootmgr-fullmachine-test/run-al8fpy44`, 812 KB), covering
  the unlocked and locked production profiles, default stock boot, target
  success with state reset, target fail-then-safe-mode, invalid target/request
  consumption and invalid stock handling. The p1 image and both FITs are
  verified before QEMU, the active payload hashes (`3a4b2330...` unlocked,
  `a8054f20...` locked) are checked, and serial logs show clean marker
  propagation without spurious events. The store/manager suite passes
  **25/25** (`target/gpl-virt/bootmgr-store-test/run-e8z2bk9x`). Earlier runs
  and pre-marker/LZO artifacts are preserved.
* The offline `agent-workspace/p1-astra-kit/bootmgr-kit/` variant pins the new
  p1 image and marker (`WRAP_SHA` `d69396df...`, phase script hashes
  `f3b0e48a...`/`3c2eaa31...`, helper source `4d240a35...`, rebuilt
  `inklab_p1_mtp` `af2e074d...`). Its `SHA256SUMS`, shell syntax checks,
  `test_storage.py` and `test_offline.py` passed locally without any device,
  MTP, USB or production-CLI action. The kit keeps the legacy "wrapper"
  protocol names for minimal diff, documented in its README.

Installation to the device is **not yet authorized or safe**. Residual risks
and open items (go/no-go checklist):

1. **Physical recovery unproven.** A bad kernel A/initramfs before `/init`
   leaves only external recovery; CheckRestore depends on a recognized p1 and
   an approved FIT signing path, and the exact full-p1 restore A digest is
   unknown (`docs/recovery.md`). No automatic reboot; only p1 may be written.
2. **Exact 5005950001 source/toolchain unavailable.** Kernel A is derived from
   the closest GPL release (5.20.3.0.1 build 4996000002, local Buildroot GCC
   11.3.0 / binutils 2.38). Full stock OS parity is open because vendor
   `BATTERY_INFO` and both `POGO_PIN_DOCK` symbols are absent from the public
   source (see [kernel-parity-investigation.md](kernel-parity-investigation.md));
   Part A's manager does not run those drivers and hands off to the stock
   kernel, so this is a constrained risk accepted for Part A, not for running
   stock userspace on kernel A. The 4-line KEXEC delta and mrdump fix were
   reviewed; exact stock build parity remains out of scope.
3. **Device-side userstore/trigger path unvalidated.** Stock payloads, state
   and trigger use non-p1 storage under `/mnt/userstore` (ext4 at loop0 offset
   8,192 on p10; `/mnt/us` is fused/encrypted and unsuitable for raw payloads).
   No real-device write of payloads/state has been authorized or validated.
   Any such write needs explicit owner confirmation and device-path validation
   within the "only p1 may be written" constraint.
4. **Target-success state reset contract.** The prototype `target-store-init`
   clears `/inklab/bootmgr.state` after a target boot; the real target
   OS/initramfs must implement that contract for the production device.
5. **Unverified hardware details.** Physical watchdog handoff/expiry, timer
   behavior for kexec, short-session power/thermal behavior, unknown stock
   cmdline token (`inklab.bootmgr.marker=...`) tolerance by retail Amazon init,
   and kit device-side shell/hardware compatibility on retail PW7 have not been
   exercised.
6. **Local-only verification.** The XZ build is verified by local QEMU and
   hashes. A seeded end-to-end `build.sh p1-xz` rerun
   (`SEED_OUT_TAR=/work/out.tar`) reproduced the pinned kernel A XZ and stock
   wrapper artifacts (`b91b014d...`, `2840b3c8...`); a full clean-from-scratch
   build was not repeated. No hardware evidence exists for `/mnt/userstore`
   root paths (`edata/...`).

Owner go/no-go is required before any p1 write; do not change manager paths to
`edata/...` or flash without explicit confirmation and device-path validation.
If approved, the only authorized device write path is the reviewed kit scripts
writing p1; no boot-area 0/1, U-Boot, TEE, preloader, GPT, p8, anti-rollback
or automatic reboot actions.
