# PW7 p1 boot-manager work — consolidated evidence

**Status as of 2026-12-29 22:04 CST.** Host-side record of the Part A work on
the owner's single 2026 Kindle Paperwhite (PW7 / Amaro / AO5, MT8113).
Written from existing local records only; no device, USB or MTP was accessed
to produce this document and no existing evidence file was modified.

**Current device state.** p1 holds the verified custom boot-manager wrapper
image `a4524231…` (flash attempt `4825c134…` published `results.jIVPIu` and
was host-disarmed). A checkrestore retry (`f2b61aeb…`) is staged and armed
but has not been triggered. After the user restarted the device, the screen
stayed on a static "Restarting Kindle" with no refresh for over 40 minutes and
the host saw zero USB devices (180/180 checks `NONE`, 21:58:02–22:04:07 CST).
One ~50 s power-key hold power-cycled the unit with no USB activity and no
boot loop. No trigger was reopened, no new p1 write was attempted, and no MTP
tool is running. The device is not currently reachable over USB or MTP.

This document preserves the receipts, hashes, timeline, verification results,
failure analysis, research and safety guidance so the work can be reviewed or
continued without replaying any device action.

---

## 1. Scope

- **Part A (this work):** stock-derived kernel A with `CONFIG_KEXEC=y` plus a
  custom initramfs p1 boot manager that defaults to booting stock through
  kexec, and could boot an experimental kernel B from non-p1 storage.
- **Part B:** not started.
- **Evidence covered:** production artifact pins, offline and QEMU
  verification, kit and continuation tooling, the r16 hardware proof, the
  2026-12-29 flash/restore/flash-retry sequence, the current non-booting
  state, failure hypotheses, earlier-device and hardware-research findings,
  USB-C Debug Accessory Mode (DAM) advice, and the recovery decision order.
- **Not covered:** any new device action, p1 write, reflash, bypass or retry.

Terminology: *Recorded* = observed on this device or in a preserved log.
*Static* = derived from source, binary or image structure with no claim a
branch ran. *Analogy* = transferred from a sibling model or project and not
confirmed on PW7. *Offline/QEMU* = host-side test only, not hardware proof.

---

## 2. Device identity (recorded / owner-reported)

| Field | Value |
| --- | --- |
| Model | 2026 Kindle Paperwhite (PW7), Amaro / AO5, MT8113 |
| RAM / storage | 1 GiB RAM, 8 GiB or 16 GB variant (user area 15,758,000,128 bytes) |
| Firmware | 5.20.3.0.2, build `5005950001` (owner-reported) |
| Existing setup | Véra root, working authorized `su` |
| USB identity | MTP `1949:9981`, friendly name "Kindle Paperwhite" |
| USB serial (host log) | `GN45R00163820066` (kit does not bind receipts to serial) |
| p1 | 26,624 sectors, 13,631,488 bytes, `/dev/mmcblk0p1` (`252:1`) |
| Partition map | p1 kernel, p2 wfm, p3/p4 reserved, p5 persist, p6 miscdata, p7 snapshot, p8 system (vroot via dm-0), p9 cache, p10 userdata/userstore |

Partition interval reference (from `docs/device-restore-architecture.md`):
p1 sectors 2048–28672, p8 3227648–5849088, p10 6897664–30777311.

---

## 3. Safety constraints and operating posture

These rules were in force for all work recorded here and remain in force:

- **Only p1 may be persistently written**, and only by a reviewed and
  authorized device-side script. Never touch boot areas 0/1, U-Boot, TEE,
  preloader, GPT or p8. Never alter the anti-rollback version.
- **No automatic reboot.** Neither kit script reboots. The device is never
  rebooted or tapped to resolve a missing result.
- **Stop on unknown state or any mismatch.** Preserve all receipts, results
  and evidence; never edit, delete or rename them.
- **Read-only continuation must never write p1 or reopen it writable.** No
  reflash, bypass, replacement attempt, or automatic retry.
- **Never open the restored original flash-capable launcher** (the
  27,338-byte `emergency.sh`, rendered SHA-256 `b7a6de64…`) again. The one
  verification exception was spent on the single successful re-stage.
- **Publication and disarm happen only through the original commit path**
  and normal final-folder `fetch-flash` validation. Never disarm before
  fetch validation.
- **Do not install kernel A on the daily reader** (`docs/device-restore-architecture.md`).
- **Do not run concurrent MTP tools.** Read-only MTP diagnosis only; no
  generic `mtp-files`/`mtp-getfile`; clear libmtp `FORCE_RESET_ON_CLOSE` in
  temporary read-only listers.
- **Current physical posture:** no further forced restarts, key combos,
  repeated reconnects, no early checkrestore, no trigger, no p1 writes, no
  automatic retries. Keep the device ventilated and do not leave it charging
  unattended indefinitely. Stop and disconnect on unusual heat, swelling,
  smoke or odor.
- **Disclosure:** if the device is returned or exchanged, disclose the custom
  p1 modification. Do not conceal it or present the device as stock.
- **Astra/Codex boundary:** device-touching code work was done only through
  fresh self-contained tickets limited to non-bypass-adjacent code. Astra was
  never exposed to signature-bypass-adjacent files/scripts, production
  FIT/verifier files, docs or target artifacts. This document was written
  host-side and not delegated to Astra.

---

## 4. Architecture (Part A)

- **Kernel A:** rebuilt from the closest available stock source/config with a
  minimal delta — same source, config and toolchain where possible, only
  `CONFIG_KEXEC=y` added (4-line, 56-byte config delta) plus a KEXEC-only
  build fix around MediaTek `crash_setup_regs` (`mrdump_private.h` guarded
  with `#ifndef CONFIG_KEXEC`, patch
  `target/gpl-repro/kernel-a-xz/mrdump.patch`,
  SHA-256 `720995f9…`).
- **p1 boot manager:** Linux boot manager in p1: ARM XZ-compressed kernel A
  (`zImage` `b91b014d…`) plus `manager.cpio.xz` (`8965a7c7…`). Default stock
  boot goes through kernel A -> kexec of the stock kernel. An experimental
  kernel B could be selected from non-p1 storage.
- **Stock wrapper:** production p1 wraps the stock Image in XZ
  (`stock-xz/zImage` `2840b3c8…`); `CONFIG_RD_XZ=y` and `CONFIG_RD_GZIP=y`
  confirmed. Earlier LZO and gzip/`manager.cpio.gz` artifacts are preserved
  under `target/gpl-repro/kernel-a/`,
  `target/gpl-virt/bootmgr-prod-lzo/` and
  `target/gpl-virt/bootmgr-prod-pre-marker/`.
- **Manager schema:** exactly 15 keys; strict validation, read-only p10
  normal boot, one-shot target request, attempt limit, record digests and
  malformed-content hardening. Offline-tested.
- **FIT layout:** production p1 FIT uses the owner-authorized
  CVE-2026-46728-class U-Boot `hashed-nodes` layout; `/images/orig/{kernel,ramdisk}`
  are hash-only shadow nodes; active kernel A/manager nodes and updated
  hashes sit outside the signed list but satisfy the payload-hash check.
- **r16 proof (recorded):** an earlier r16 custom wrapper with the **stock
  kernel retained** booted on this exact device and reached the wrapper
  marker at `[0.504072]` s. Recovery from that state required a running stock
  OS (CheckRestore); a subsequent cold boot into restored stock was not
  confirmed.
- **Hardware limits:** kexec of the stock kernel was never attempted on
  hardware (stock kernel has `# CONFIG_KEXEC is not set`); only QEMU
  full-machine tests exercised kernel A -> manager -> kexec stock. The
  production kernel-A+manager image was never booted on hardware.

---

## 5. Pinned software artifacts

All hashes are SHA-256. Artifacts live under gitignored `target/`; kit files
under gitignored `agent-workspace/`. Do not force-add or commit them.

### 5.1 Production p1 artifacts (`target/gpl-virt/bootmgr-prod/`)

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `bootmgr.conf` | 491 | `6f076fbe6ae6e637a0a1d73ce92de4aef8e836865ebf630fce8975c4b02bc1f2` |
| `manager.list` | 875 | `0d5b174f84a3823c7aab04051a3459c52abf0898bf1aded31ad004f64aa470b2` |
| `manager.cpio.xz` | 1,532,216 | `8965a7c79d1adaf7b179b4d93bd4232e5d62ffd24ed473814a4172612e1c206c` |
| `bootmgr.itb` | 6,589,699 | `5faf7cdee9ed148d80bb41801e6ef18e289ee55e112d646f508c16a22cfa0374` |
| `bootmgr.itb.hashed-nodes` | 177 | `b72ff2b0b0be177e9c9d52c6155f158956e2e23e44d497a6def959fba83a1c57` |
| `bootmgr.itb.hashed-strings-len` | 3 | `314f04b30f62e0056bd059354a5536fb2e302107eed143b5fa2aa0bbba07f608` |
| `p1-bootmgr.img` | 13,631,488 | `a45242316eeb8fb7cb58e15034aa60079e93ea3142d24f6c3c828f4d11dc90e1` |
| `p1-bootmgr.img.sha256` | 81 | `3b43bfb50347e81cb22fc3362fac8fd11a446825e50effd6370d2ba261d1f321` |
| `SHA256SUMS` | 240 | `1a2e4481da9bf261a8e00f1992897e2583a7e57a55dd0e11f09959d5145fbcc1` |

`p1-bootmgr.img` matches the pinned hash. `bootmgr-fit.sha256` is 301 B,
SHA-256 `c82550e4a4ed1f0324ef41ffaecf3baa1d57e10d658f6a39f48e9c1451f8bab6`;
it contains appended blocks from prior builds, and its final block is the
current one: `bootmgr.itb` `5faf7cde…`, kernel `b91b014d…`, ramdisk
`8965a7c7…`, `stock-fit` `e7a242494d6fb271037b98e64bce287a410e279844ef1e01abd9a55c9255bccb`,
and final `selftest-locked.itb` `4ff9c0b6…`.

### 5.2 Kernel A XZ inputs (`target/gpl-repro/kernel-a-xz/`, `stock-xz/`)

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `kernel-a-xz/zImage` | 4,978,720 | `b91b014d936b6acdb0af77807107ccc3748b9f7624ed5c978c4dbaf9df67357e` |
| `stock-xz/zImage` | 4,984,144 | `2840b3c8ec7fd1464f1b8ac85743db10a7fb95eee8236583e05e3dd53835a5a9` |
| `stock-xz/piggy_data` | 4,958,160 | `b16621458d995d5e00c740755c93c5fc1d9e3854e28ba74df99ab67fca3fd632` |
| `stock-xz/compressed-vmlinux` | 5,177,580 | `696783e2f3710bd36b88619cc96b834af2906c65dc050d09e0552c11494bef1d` |
| `kernel-a-xz/mrdump.patch` | — | `720995f97049a42e653c718156254cb7ffeea9cff9546ae3341eb78ca9571178` |

XZ config delta begins `ddba7666…`. Seeded end-to-end build passed with only
the added kernel A files plus refreshed `build.sha256`; a full clean-from-
scratch rerun was not performed. The exact stock `5.20.3.0.2` source archive
and vendor `arm-zeusdistro` toolchain are unavailable; closest build is
`4996000002`; local toolchain is GCC 11.3.0 / binutils 2.38, which differs.

### 5.3 Kit manifest (`agent-workspace/p1-astra-kit/bootmgr-kit/`)

`SHA256SUMS` verified 11/11 OK:

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `restore-emergency.sh` | 27,643 | `73059b12cc126350a01b93fdbfe901144abac818b76ad40e48c0c9b4af13bf91` |
| `update-emergency.sh` | 27,120 | `d5bce22aae8417094ba7ef8696fb6274368c45eba85b767f945e9bb4075a8915` |
| `InkLabCheckRestore.run_emergency` | 450 | `fffee0d7a638eee24e1b80826648a794d37f23df59662d2f0754198f1cb178d1` |
| `InkLabFlash.run_emergency` | 405 | `f3f16f67065055814e32a732ee9dfeb5ea77966157859ed4fe99c3feb6206498` |
| `mtp_helper.c` | 34,721 | `7fdec75b4c3b343341698abad6fffa8242e23e6c8ae630e06ce08f8c1da82f82` |
| `p1_helper.c` | 7,097 | `a71e881eece0bed861a8eb8a2d7d0b2c4a9f906d9dcf56c089446a135bcc8117` |
| `p1-helper.arm` | 5,016 | `0f63996105453813809e5b6598d8f361e58d205e23eeced079049de370ae09f5` |
| `README.md` | 25,318 | `18126d60c9fbc5b8e1c5318c6c127a6a38c5aebab67430169e3f747efe199b5f` |
| `test_offline.py` | 65,301 | `ec3f7fac2080dc6d1864654664453c8a2309a3c10f5533cdbc5e471bc2990e74` |
| `test_storage.py` | 8,362 | `8ea29d8b5ba36866940bfced39ad6ddcef890c8326e019553a1492ff1360c719` |
| `inklab_p1_mtp` | 70,992 | `2ecee83dbfa3abb01a0e7e3ae998af275e61cd438cc67cbfe2758dbb23ff51f5` |

### 5.4 Continuation manifest (`bootmgr-kit/continuation/`)

Ticket `529a220739b9420396668fbfab0c7484` (`done`) fixed offline
continuation for armed flash attempt `4825c134…`. `SHA256SUMS` verified 5/5 OK:

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `README.md` | 10,258 | `f0fca1fc68b2dcc66e5646c94422d9b6e54c7733df37ab7df0f5d94b235655e6` |
| `continue-emergency.sh` | 10,428 | `0739246ae45411099ebeaa8cdacfb25860894fc05358af818970912b571271c1` |
| `inklab_p1_continue` | 36,496 | `b4b3d60972804553a887bec7847e06dfe2bd3f315690b5743b791a161aec6dee` |
| `mtp_continue.c` | 16,449 | `fe7805a51970afb0d070a10bb5acd358137a6f844ea4eb9112b9735f3db78e10` |
| `test_offline.py` | 17,564 | `a6e0f196e0e7d5fbaea669fa7beb3d269189d86b72d97cfad20837caa6820a7a` |

`SHA256SUMS` itself: 412 B, `b9b72d95831798e90dfe5d2fdc0fb838dc453354c06b4ff59d6a8621b4283b3d`.
Rendered continuation: 10,648 B,
`92c0c7ee2477aaa6288bf717a53cea95ad703cba8ef112110d4a3e89df8c9439`.
Root body: 4,639 B,
`1afe924ad49f3238a6bfbc5015a4105b417710532bb7931e4c4e4baf4c8ec741`.

---

## 6. Verification performed

### 6.1 FIT / p1 verifier (host, read-only)

Correct CLI:
`python3 linux/virt/bootmgr_fit_verify.py FIT [--stock-fit PATH] [--p1-image PATH]`
(default stock FIT `/tmp/inklab-fit/fit-stock-dev.itb`). An earlier invocation
passed the directory instead of the FIT path and failed with
`verify failed: FIT missing: target/gpl-virt/bootmgr-prod`; that was a CLI
error, not an artifact failure.

Correct invocation on
`target/gpl-virt/bootmgr-prod/bootmgr.itb --p1-image target/gpl-virt/bootmgr-prod/p1-bootmgr.img`
passed with: FIT `5faf7cde…` (6,589,699 B), kernel `b91b014d…` (4,978,720 B),
ramdisk `8965a7c7…` (1,532,216 B), p1 image `a4524231…` (13,631,488 B),
`off_k=6590464`, `off_r=11575296`, `slack=282552`,
`stock_kernel_size=4984144`, `stock_initrd_size=1773640`,
`stock-fit` `e7a24249…`. The verifier is deliberately strict: any malformed
FDT/FIT, unexpected node layout, hash mismatch, shadow-node difference,
sidecar mismatch, invalid initramfs archive or unexpected payload bytes
raises `ValueError`. It only reads local files.

### 6.2 QEMU full-machine tests

`bootmgr_fullmachine_test.py --keep` passed 8/8 scenarios in
`target/gpl-virt/bootmgr-fullmachine-test/run-go4rl0nc` (8 scenario dirs plus
`SHA256SUMS`): `unlocked_default_stock`, `unlocked_target_success`,
`unlocked_target_invalid_fallback`, `unlocked_target_fail_then_safe_mode`
(boot-1/boot-2), `unlocked_stock_invalid_fatal`,
`unlocked_request_invalid_consumed`, `locked_default_stock`,
`locked_target_success`. `bootmgr_store_test.py` passed 25/25 in
`target/gpl-virt/bootmgr-store-test/run-yyg0k1u2`.

These exercise kernel A -> manager -> kexec stock in emulation only and are
**not** physical hardware evidence. No real-hardware kexec occurred.

### 6.3 Cleanup tool ticket `f97e4e55700a4b4d967f2190e0dd0fd0`

APPROVE offline; 203 synthetic runs passed; manifest 4/4 OK; device cleanup
inspection post `BLOCKERS: 0`. Pre-cleanup device root held partials/old
wrapper/helper and `InkLab-p1-original.img` (`28439a68…`). Cleanup logs under
`$T/opencode/mtp-cleanup-*`; cleanup removed only listed cleanup targets and
preserved `emergency.sh` (`e4a3476c…`), `InkLab-p1-original.img`
(`28439a68…`) and other preserves. The cleanup tool README limitations remain.

### 6.4 Continuation offline tests (ticket `529a2207…`)

`sh -n` passed on `continue-emergency.sh` and rendered launcher/bootstrap/body
(exit 0). `python3 test_offline.py` ran 30 tests OK on Python 3.13.3 and on
`python3.10` (3.10.8). Offline only; no device/USB/MTP/staging/commit.
Limits: cannot verify ARM execution, `su`, actual FSP behavior, filesystem
durability, MTP interruption behavior or a real fetch.

### 6.5 Kit README rules (recorded)

- Exit 0 success; 2 usage/input/transfer failure; 10 possibly partial/leave
  armed; 11 invalid/inconsistent/committed failure; 12 conflict; 20 flash
  failed after verified stock rollback.
- Device-side committed failures (`precheck_failed`, `restore_failed`,
  `flash_failed_restore_failed`) publish `DONE=1`/`COMMITTED`; fetch rejects
  with exit 11 before disarm; receipt stays armed. Repeated taps stop at the
  existing-final check before any partition access.
- Neither script reboots. Legacy field names retained. Marker search
  `INKLAB_BOOT_MANAGER_START:p1-kexec-boot-manager` is only text evidence.
- Kit README: offline review only; the kit checks bytes only and cannot
  verify boot policy or establish physical recovery; if the device fails to
  boot the launcher becomes unavailable and checkrestore may be unreachable.

---

## 7. Hardware history (recorded)

### 7.1 r16 proof — 2026-12-28 (temp `$T/p1-kits/`)

`r16-flash/results.0stTFW`: arm `d81003c2f5362b612a41bccc73ea0109`; summary
1445 B `bfe4db5403fe0ea8720bb0ac7c76b6c16e121cf2abb92416df6f6e8111343c79`;
report 1560 B `cce1d94829673126e35d300ef8be171810fe926d6a346c986d8d92733d302f8f`;
`COMMITTED` 81 B `ef42c939…`; `DONE` `9a271f2a…`; `p1-pre.img`
`28439a68…`; readback `p1-flash-readback.img` `e1a367d7…`;
`outcome=flash_ok`, `final_p1_state=wrapper`, `reboot_requested=no`,
`summary_end=ok`.

`r16-checkrestore/results.kO4CA8`: arm `84b19a49d2411580ce33cc94746bbafd`;
`p1_pre` `e1a367d7…` (`p1_pre_matches_wrapper=yes`); restore readback
`28439a68…`; `outcome=restore_ok`, `final_p1_state=stock`,
`boot_id=f71a18b5-515b-41a6-bc2d-b4aa48289644`, `dmesg_capture=complete`,
`marker_in_dmesg=yes`, `kmsg_capture=partial_timeout`,
`marker_in_kmsg=yes`, `reboot_requested=no`, `summary_end=ok`.
`dmesg.txt` 73,889 B
`331329514ffac6341bc5484beb2190865de8255d16ce16ef8de0e46ed40c312e`
contains `[0.504072] INKLAB_WRAPPER_START:ramdisk-clone-fit:init-exec-recovery-util`;
`kmsg_snapshot.txt` 85,785 B `f899d974…`.

This is the only recorded proof that a custom p1 initramfs with the stock
kernel can execute on this exact device. It did **not** prove cold boot into
restored stock and did **not** exercise kernel A or kexec.

### 7.2 2026-12-29 timeline

All times CST from preserved logs. `$T` is the local staging directory used for
the flash kit.

| Time | Event | Result / evidence |
| --- | --- | --- |
| 17:56:36 | Stage flash (`update` kit) | `stage-flash-after-cleanup.log`: arm `bf8026bb…` verified; launcher hash `7b23a0f4…` accepted |
| 17:57:33 | Trigger opened by user; host fetch | `fetch-flash-after-staging.log`: `results.QxlaY6`, "Verified and disarmed." |
| 17:57:41 | Arm checkrestore | `arm-checkrestore-after-flash.log`: arm `de635d12…` (`emergency.sh=c1ec7647…`) |
| 17:58:15 | Early fetch attempt | `fetch-checkrestore-early.log`: libmtp detect failure (154 B) |
| 17:58:35 | Checkrestore fetch | `fetch-checkrestore-early-2.log`: `results.5uFSFI`, `restore_ok`, `dmesg` marker not-found, kmsg unknown; "Verified and disarmed." |
| 17:59:30–38 | Stage flash-retry and checkrestore-retry | `stage-flash-retry.log` arm `4825c134…`; checkrestore-retry staged files mtime 17:59; arm mtime 21:09:29 |
| 18:00–18:04 | Host fetch retries while attempt pending | logs `fetch-flash-retry*.log`: "Pending. Leaving armed." (118 B each) |
| 18:08:27 | Read-only MTP partial check | `partial-check.log`: `REMOTE final_present=0 partial_id=1198`; 4 children (DONE/summary/report/p1-pre) with hashes matching final folder |
| 19:28–19:31 | Read-only MTP listings | `mtp-list-after-continuation.log` (296,826 B, contained `emergency.sh` 27338 B + diagnostic text); `root-diagnostics.log` (295,255 B) — device still reachable |
| 20:52:44 | Bootstrap/trigger completion | `stage-flash-retry-2.log`: partial evidence mask 15, swap `CK-D-`, "Verified. Receipt remains armed." |
| 21:09:02 | Flash-retry published and disarmed | `fetch-flash-retry-final.log`: `results.jIVPIu`, "Verified and disarmed." |
| 21:09:29 | Arm checkrestore-retry | `arm-checkrestore-retry.log`: arm `f2b61aeb…` |
| ~21:15–21:36 | User restarted device; advice tickets sent | Static "Restarting Kindle"; host USB zero devices |
| 21:58:02–22:04:07 | USB watch | `usb-watch.log` 2,525 B: 180/180 `NONE`, then `DONE` (mtime 22:04:10) |
| ~22:00 | ~50 s power-key hold | Released/power-cycled; zero USB, no boot loop |

Observed restart advice: static "Restarting Kindle" with no refresh over
40 minutes; host USB zero devices through 22:04:07; ~5 s hold dimmed and
restored the frontlight (no restart); one ~50 s hold power-cycled with no USB
and no boot loop.

### 7.3 Receipts of the 2026-12-29 operations

**First flash `bootmgr-kit/flash/results.QxlaY6`** (17:57):
arm `bf8026bb9ae5a98b56c7dc3436438787`; `.inklab-arm` accepted
`emergency.sh=7b23a0f4…`; summary 1445 B
`d7ee91310862d38c54e8db97f90c681ba8be29d3297065e21e9e1c5f72ab3475`;
report 1560 B
`4da35bfbbe227df91bc846883d742390eb34302f20752418df44d0da169eac57`;
`COMMITTED` 81 B `ba637e20…`; `DONE` 2 B `9a271f2a…`; `p1-pre.img`
`28439a68…` (`hashed`, matched stock); readback `a4524231…` (`hashed`);
`outcome=flash_ok`, `final_p1_state=wrapper`, `reboot_requested=no`,
`snap_cleanup=ok`, `report_end=ok`, `summary_end=ok`.

**Checkrestore `bootmgr-kit/checkrestore/results.5uFSFI`** (17:58):
arm `de635d12e146c631999868a3a1270c43`; `.inklab-arm` accepted
`emergency.sh=c1ec7647…`; summary 1586 B
`66655032b9c2f4a027c88f3eaf6c29b9ae10559efd217936fb9598e41c59abc0`;
report 1701 B `72b73649…`; `COMMITTED` 88 B `27a4899c…`; `DONE` `9a271f2a…`;
`p1_pre.img` `a4524231…` (`hashed`, matched wrapper); restore write/sync/
readback rc 0; readback `28439a68…` (`hashed`); `outcome=restore_ok`,
`final_p1_state=stock`, `snap_cleanup=ok`,
`boot_id=f71a18b5-515b-41a6-bc2d-b4aa48289644`, `dmesg_capture=complete`,
`marker_in_dmesg=no`, `kmsg_capture=partial_timeout`, `marker_in_kmsg=unknown`,
`reboot_requested=no`, `report_end=ok`. `dmesg.txt` 501,708 B
`4e6aa6d3ad4398fecfa9da78ee4bc5e1fb8541918fd104eb1cd773eff84542ec`;
`kmsg_snapshot.txt` 611,582 B
`18210f17eb39167939546ee39185709491215a5070cb9e5c2870bdcdda5114ce`.
The shared `boot_id` with r16 checkrestore shows no reboot occurred between
Dec 28 12:44 and Dec 29 17:58 — the r16 wrapper marker did not appear again
because the stock OS had not rebooted through p1; this was an in-boot
restore to stock.

**Flash-retry `bootmgr-kit/flash-retry/results.jIVPIu`** (21:09):
arm `4825c1349f241aad80bc2657988ac49c`; `.inklab-arm` accepted
`emergency.sh=b7a6de64…` (original launcher, per the one-time exception);
summary 1445 B
`7e02c2145077c87bcbf37901c9c9543063dd307e9c768eee5b842ca58a622478`;
report 1560 B
`036625688744dca3c5249f25cce2e89c7dd27607c2d1ba284cfde90ec00d70e6`;
`COMMITTED` 81 B
`61283b4a9c06cb7811154d54320e1f9c88a49d8403d58c4e68c263d32d986699`;
`DONE` `9a271f2a…`; `p1-pre.img` `28439a68…` (`hashed`, matched stock);
wrapper write/sync/readback rc 0; readback `a4524231…` (`hashed`);
`outcome=flash_ok`, `final_p1_state=wrapper`, `snap_cleanup=ok`,
`report_end=ok`, `summary_end=ok`, `reboot_requested=no`.
`diagnostics=probe [0/0/0] pre [read9=0 fsync=0] flash [write9=0 fsync9=0] read [read9=0 fsync=0] restore [] read []`.

`partial-check.log` at 18:08:27 independently matched the partial children:
`DONE` 2 B `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa`,
`summary.txt` 1445 B `7e02c214…`, `report.txt` 1560 B `03662568…`,
`p1-pre.img` 13,631,488 B `28439a68…`.

### 7.4 Armed checkrestore-retry stage (`bootmgr-kit/checkrestore-retry/`)

Staged 17:59, re-armed 21:09:29; never triggered. Contents:
`.inklab-arm` 316 B (state `armed`, arm `f2b61aebf49a282438c15cd51a2e1452`,
`emergency.sh=13dae4f7bece62cb40dd5cb1e3f7b727679be49a97b2f3b1a864b01a9c56968d`,
`documents/InkLabCheckRestore.run_emergency=fffee0d7…`,
target `InkLab-checkrestore-f2b61aebf49a282438c15cd51a2e1452`),
`InkLabCheckRestore.run_emergency` 450 B `fffee0d7…`,
`device-emergency.backup` 487 B, `emergency.sh` 27,643 B rendered
`13dae4f7…`, `p1-helper.arm` 5,016 B `0f639961…`,
`p1-original.img` 13,631,488 B `28439a68…`. No result folder; trigger not
opened.

---

## 8. Current unknown state

- Whether the device is booting, hung before/inside Linux, or failed in
  U-Boot/earlier firmware is **unknown**. There are no serial/UART logs and
  no USB enumeration.
- p1 currently holds the verified wrapper `a4524231…`. It has not been
  read back since the 21:09 flash.
- The armed checkrestore retry `f2b61aeb…` is unreachable until a booted OS,
  MTP or launcher runs. It is preserved and must remain so.
- The device was restarted by the user after the 21:09 flash; the static
  "Restarting Kindle" screen and zero USB persist. This matches a failure
  somewhere between power-on and a usable OS, but cannot be localized with
  the available observations.

---

## 9. Failure hypotheses and what the evidence says

Available observations cannot distinguish among these. Ranked by relevance
to the p1 change:

1. **Kernel A does not boot on hardware.** Production uses rebuilt kernel A
   (`b91b014d…`) with XZ; the only prior hardware proof (r16) retained the
   stock kernel. huawei/MediaTek `crash_setup_regs` build fix, XZ self-
   decompression and memory layout are unverified on this exact build.
2. **Boot manager (`manager.cpio.xz`) fails to execute or hangs.** Its
   plumbing was offline-tested only; no device-side read-only dry run exists.
   The prior r16 marker tested a different image.
3. **kexec handoff stalls or stock kernel rejects/hangs under kexec.** Stock
   kernel has `# CONFIG_KEXEC is not set`; kexec was never attempted on
   hardware; only QEMU exercised the path.
4. **U-Boot FIT rejection.** Unlikely in the simplest form: the earlier r16
   wrapper proved a modified p1 FIT with the stock kernel retained booted on
   this device, and the production FIT uses the owner-authorized hashed-nodes
   layout verified offline. But retail U-Boot secure-boot/fastboot behaviour
   is proprietary and unproven.
5. **Manager or initramfs failure before marker, or hang after handoff.**
   A static screen could be a stalled init, missing console, or a kernel
   panic with no display/USB service.
6. **USB gadget / host observation issue.** Less likely: the device showed
   no USB enumeration at all over 180 checks, and no known-good cable test
   was recorded after the stall (only the earlier checks).

What absence of fastboot does and does not mean: public `booteink.c` source
loops on `fastboot usb 0` if control returns to it after `bootm` fails. That
entry was not observed. It could mean U-Boot never returned (e.g. hang in
`bootm`), retail fastboot is disabled/locked, failure occurred before
U-Boot, USB gadget failed, or the host saw nothing for another reason. No
serial/UART logs exist to narrow it.

Power-key behaviour (recorded): a 40 s hold is ordinary freeze guidance and
does not select an alternate image; the ~50 s hold power-cycled the same
broken p1; the ~5 s hold only cycled the frontlight.

---

## 10. Unverified items and parity gaps

- Full stock OS parity on rebuilt kernel A is unresolved
  (`docs/kernel-parity-investigation.md`): physical watchdog handoff/expiry,
  short-session power/thermal behaviour, and retail init tolerance of
  `inklab.bootmgr.marker=...` are unverified on device.
- Real-hardware kernel A boot, manager execution, and kexec transfer to stock
  were never observed.
- Full clean-from-scratch `build.sh p1-xz` rerun was not performed; exact
  stock `5.20.3.0.2` source and vendor toolchain are unavailable (closest
  build `4996000002`; local GCC 11.3.0 / binutils 2.38).
- Model-table caveat: KindleTool/FTVDB PW7 Oct 2026 launch vs "2022
  Paperwave" label is unreconciled; reconcile board ID/model labels before
  applying device-purchase advice.
- Missing device-side read-only dry run of manager plumbing remains a process
  gap.
- No verified pre-OS retail PW7/Amaro/AO5 recovery path for failed p1 on
  build `5005950001`; USB download/BROM/fastboot/serial/recovery/factory
  reset are unproven.
- Boot-manager fail-safes cannot recover if kernel A fails before the
  manager, kexec hangs, or stock init hangs before USB/UI.
- Return/exchange interactions with modified p1 remain practically unknown;
  disclose the modification.
- Older temp staging under `$T/p1-kits/bootmgr-flash` and
  `$T/p1-kits/bootmgr-checkrestore` is stale; do not use.

---

## 11. Research findings (external, not device-verified)

- **`katadelos/eink-emulator`:** supports experimental PW7/Amaro AO5 emulator
  (`mt8113-bellatrix4`, production profiles, UART/serial console, stock
  firmware import from update package). `scripts/carve-pw7.py` reads
  `0boot0.img`, `p1.img`, `p8.img` (p1 -> FIT `boot.img`; 0boot0 -> BL2
  `boot[:183296]`, U-Boot `fit(boot,0x80000)`, TEE `fit(boot,0x180000)`;
  p8 rootfs; AO5 p1 64 MiB, p8 1280 MiB).
- **`kindle-kexec`:** emulator-only; physical hardware unverified; stock
  emulator kernels lack kallsyms/kprobes; module requires `CAP_SYS_BOOT`;
  ordinary kexec only. PW7/FTVDB package `com.lab126.eink.amaro.os`, model
  IDs `5R0`–`5R5`, `65N`–`65Q`, latest public firmware listing `5.20.3.0.1`.
  PW7 public first-hand brick/recovery reports are scarce.
- **`enthdegree/mt8113` (Kobo Clara BW, MT8113):** BROM checks Download Mode
  before preloader (shorted Download pins or corrupted boot0), waits ~1 s
  for USB/UART handshake; SLA efuse requires cryptographic challenge, DAA
  efuse authenticates Download Agent; Kobo BROM unsecured, Kindle retail
  status unknown. `mtkclient`/`kamakiri2` can disable SLA/DAA on some
  devices; on MT8113 stage2 works over USB but usual `mt_sd` eMMC read/write
  routines fail; a custom eMMC driver is needed.
- **Takt wiki PW5 (MT8113):** production locked, U-Boot CLI blocked, debug
  UART connector removed from PCB, UART Linux shell disabled; USB-C MAX20342
  DAM connects USB D+/D− to MT8113 UART if CC1/CC2 5.1 kΩ pull-ups +
  30/150 kΩ pull-down on SBU; UART 1.8 V logic (3.3 V can damage); PW5
  U-Boot failure to load kernel enters fastboot; copying eMMC to another or
  larger eMMC fails to load U-Boot; eMMC interposer caused ROM bootloader
  shutdown (signal integrity suspected).
- **MobileRead:** PW5 has no serial pads; special USB-C cable for UART;
  "can't unbrick that Kindle model … at least not without removing eMMC and
  writing data directly to it"; PW5 teardown lacks debug pads; battery/back
  glued/shielded.
- **KindleModding docs:** backup/restore via serial only 8th gen or older;
  newer KT4/PW4+ have different partition layout + secure boot, "impossible
  to restore backed-up partitions"; Jobman recovery only if OS/jailbreak boot
  manager runs.
- **eMMC restore specifics:** original `p1-original.img` (`28439a68…`,
  13,631,488 bytes) is preserved. Writing same-eMMC p1 at the correct offset
  is distinct from swapping or `dd`-cloning whole eMMC; do not apply
  old-model `mmcblk0p1` rootfs restore commands to PW7.
- **Secure-boot assessment:** retail U-Boot binary proprietary secure-boot/
  fastboot/lockdown implementations (`amzn_secure_boot.h`,
  `amzn_fastboot_lockdown.h`, `amzn_unlock.h`) are absent from public
  source. r16 hardware wrapper used the stock kernel; production used
  kernel A + manager never booted on hardware. Absence of fastboot USB
  could mean `bootm` hung before returning, retail fastboot disabled/locked,
  failure before U-Boot, or USB gadget issue; no serial/UART logs available.
- **Earlier-Kindle recommendation:** an older Kindle is likely better for
  experimentation (recovery routes, community knowledge, exact source), with
  caveats of old kernels/toolchains, aged batteries, and need to verify exact
  model recovery; still use an incremental plan.
- **eMMC desoldering:** microsoldering is a last resort only if keeping the
  device, not if returning; preserve original `p1-original.img`; desoldering/
  ISP can write p1 at the correct offset but BGA risk is high; disclose to
  repair.
- **Discord context:** prior user-reported Kindle Modding Discord warning
  that changing boot.img/kernel would brick it; consistent with the single
  boot path and no proven recovery risk.

---

## 12. USB-C Debug Accessory Mode (DAM) advice and risk

USB-C DAM is a custom resistor/level-shifter cable using CC1/CC2/SBU
signatures to enter Debug Accessory Mode. On PW5 the MAX20342 then exposes
UART on D+/D− or SBU; it is not an off-the-shelf cable, uses 1.8 V UART
logic, and there is no public confirmation PW7 uses the same arrangement.

Astra ticket `afb5ffa0186a482caf97795ee6797189` (`done`, reply relayed)
advised **defer DIY DAM on this PW7, especially while replacement is an
option**:

- A genuinely passive receiver cannot issue commands or write p1/eMMC, but
  accessory detection changes port state and booting firmware can itself
  write storage; a miswired adapter could turn a boot failure into permanent
  board damage.
- USB-C debug accessory detection uses terminations on both CC pins,
  detectable by the controller before Linux, but routing/timing depends on
  board wiring/configuration. PW5 describes MAX20342, SBU resistance for
  accessory ID, 1.8 V UART on D+/D−; SBU sensing does not imply SBU carries
  serial. There is no first-hand PW7/Amaro/AO5 confirmation of controller,
  pinout, voltage, early logs or usable MediaTek BROM mode; do not transfer
  PW5 resistor values to this board.
- Safe receive-only fixture requirements: verified CC/SBU and power
  arrangement, orientation/TX mapping, common ground, high-impedance RX with
  no pull-up/backfeed; for confirmed 1.8 V a native 1.8 V-compatible RX
  suffices, otherwise a suitable level translator; leave adapter TX and
  supply disconnected; never drive 3.3/5 V into possible 1.8 V pins or share
  repurposed lines with host USB data. Shorts, competing supplies, ESD or
  connector strain can damage reader or host; incorrect power signalling can
  cause overheating. Stop use/charging on unusual heat, swelling or odor.
- Diagnostic interpretation: preloader/BL2 or LK banners identify those
  stages; U-Boot banner proves entry (p1 read/verification errors narrow
  failure); "Starting kernel" only shows attempted handoff; Linux
  version/panic/root-mount errors identify kernel A if distinguishable;
  manager marker proves initramfs execution; kexec needs a second stock
  kernel banner to confirm transfer, then stock init/service logs; repeated
  early banners suggest resets; silence after any line may reflect console
  changes; total silence could mean wrong routing, baud, disabled logs,
  power failure or early halt. Missing fastboot proves little unless
  enumeration was expected/verified in normal USB mode; DAM may displace USB
  entirely.
- Given the p1 change, prioritize kernel A, manager and handoff hypotheses
  (the prior marker tested a different image); static e-ink and absent USB
  cannot localize failure. If the unit is cool and undamaged, rule out low
  charge with standard known-good charging equipment and check a known-good
  data cable once (the long reset already tried); contact support before
  probing, disclose the modification, check eligibility/service options;
  opening/electrical damage may complicate service; if keeping it, defer to
  a technician with verified PW7 evidence. Logs alone do not provide a
  recovery shell or activate OS restore.
- Sources: PW5 `https://kb.taktpraha.cz/projects/kindlepw5`; MAX20342
  `https://www.analog.com/media/en/technical-documentation/data-sheets/MAX20342.pdf`;
  PW7 naming `https://github.com/katadelos/eink-emulator/blob/main/docs/models.md`;
  battery warning signs
  `https://www.usfa.fema.gov/prevention/home-fires/prevent-fires/batteries/`.

Other completed Astra advice tickets: `54089181d22c4738aa38cd6d3e95aa93`,
`e947671955a94ca9bf53a4fa10761ca5`, `e0cb99a756644f9ba877fd09516c89e7`.
Additional restart-advice tickets were sent at 21:15/21:16/21:36
(`$T/opencode/astra-restart-question.txt`,
`astra-restart-forum-research.txt`, `astra-restart-15min.txt`). Old ticket
`779262bc72fa4c6381fc33640e6dbbc7` remains `pending` undispatched in
`.codex-mail/`; `.codex-mail/thread-id` does not exist; always pass
`--fresh` for fresh workers.

---

## 13. Recovery decision order

1. **Do not act on the device while it is in the current unknown state.**
   No more power holds, key combos, reconnects, triggers or p1 writes. Keep
   it ventilated; stop/disconnect on heat, swelling, smoke or odor.
2. **If the device returns to a responsive stock UI with stable MTP** (only
   then), follow the kit order: unplug USB, open
   `InkLabCheckRestore.run_emergency` once, wait, reconnect, run
   `./inklab_p1_mtp fetch-checkrestore checkrestore-retry`, preserve results,
   and require `restore_ok` with readback `28439a68…` (stock). Do not open
   the trigger while MTP is absent. Do not disarm manually.
3. **If not returning to stock UI:** contact support first, disclose the p1
   modification, and ask about service/eligibility. If returning or
   exchanging, do not probe, desolder or open the device; disclose the
   modification.
4. **Only if keeping the device and authorizing investigation:** obtain
   technician-verified PW7 evidence for USB-C DAM/UART (MAX20342 route with
   1.8 V caution; do not transfer PW5 resistor values), MediaTek BROM/
   download pins, then eMMC ISP/rework using the preserved original
   `p1-original.img`. Earlier-Kindle substitution or a cheap sacrificial
   unit with verified recovery is preferred over the daily reader.
5. **Any future device attempt:** agree an incremental plan first; include a
   device-side read-only dry run, then stock-kernel + r16-style wrapper,
   then staged self-restoring kernel A/kexec trials; never flash p1 blindly.
   Any future Astra ticket must be fresh, self-contained, scoped to
   non-bypass-adjacent code, scanned for prohibited terms, under 12,000 UTF-8
   bytes, with `Goal:`/`Scope:`/`Acceptance:` lines, and watched with
   background `ask_codex.py wait ID`.

---

## 14. Evidence inventory and preservation

Do not edit, delete or rename any of these; preserve them with the records.

- **Host production artifacts:** `target/gpl-virt/bootmgr-prod/`
  (`bootmgr.itb`, `p1-bootmgr.img`, manifests), `target/gpl-virt/bootmgr-fit.sha256`,
  `target/gpl-repro/kernel-a-xz/`, `target/gpl-repro/stock-xz/`, prior LZO /
  gzip / pre-marker builds under `target/gpl-repro/` and `target/gpl-virt/`.
- **QEMU results:** `target/gpl-virt/bootmgr-fullmachine-test/run-go4rl0nc`
  (8/8, `SHA256SUMS`), `target/gpl-virt/bootmgr-store-test/run-yyg0k1u2`
  (25/25).
- **Kit:** `agent-workspace/p1-astra-kit/bootmgr-kit/` (manifest, README,
  scripts, helper, compiled `inklab_p1_mtp`, `continuation/`).
- **Device operation stages and receipts:**
  `bootmgr-kit/flash/results.QxlaY6/`,
  `bootmgr-kit/checkrestore/results.5uFSFI/`,
  `bootmgr-kit/flash-retry/results.jIVPIu/`,
  `bootmgr-kit/checkrestore-retry/` (armed, no results),
  plus each stage's `.inklab-arm`, launcher renders, helper and image files.
- **r16 proof (temp):** `$T/p1-kits/r16-flash/results.0stTFW/`,
  `$T/p1-kits/r16-checkrestore/results.kO4CA8/`.
- **Logs (temp `$T/opencode/`):**
  `stage-flash-after-cleanup.log`, `fetch-flash-after-staging.log`,
  `arm-checkrestore-after-flash.log`, `fetch-checkrestore-early.log`,
  `fetch-checkrestore-early-2.log`, `stage-flash-retry.log`,
  `stage-flash-retry-2.log`, `fetch-flash-retry*.log`,
  `fetch-flash-retry-final.log`, `arm-checkrestore-retry.log`,
  `partial-check.log`, `mtp-list-after-continuation.log`,
  `root-diagnostics.log`, `retry-mtp-listing*.log`, `usb-watch.log`,
  `mtp-cleanup-*`, `astra-restart-*.txt`.
- **Tickets:** `.codex-mail/529a220739b9420396668fbfab0c7484/` (continuation
  fix), completed advice tickets, and `f97e4e55…` (cleanup) records.
- **Existing docs (read-only references):**
  `docs/device-restore-architecture.md`, `docs/recovery.md`,
  `docs/kernel-repro.md`, `docs/kernel-parity-investigation.md`,
  `docs/boot-chain.md`, `docs/closed-source-analysis.md`.
- **Git note:** HEAD `9e1bbcd`; this document is the only new file added by
  this pass. Pre-existing modified/untracked baseline files (including
  `docs/kernel.md`, `docs/zero-readiness.json`, `net/*`, `qemu/*`,
  `src/*`, other untracked docs/scripts) were not touched.

---

## 15. Glossary

- **p1** — kernel partition (26,624 sectors). Only p1 was ever written by the
  kit; all writes were verified and read back.
- **FIT / ITB** — Flattened Image Tree / Image Tree Blob; U-Boot payload
  container verified against hashed/signed nodes.
- **hashed-nodes / hashed-strings** — U-Boot mechanism controlling which FIT
  nodes are covered by the signed hash list (owner-authorized
  CVE-2026-46728-class layout).
- **kexec** — Linux system call to load and jump to another kernel; requires
  `CONFIG_KEXEC=y`, absent from the stock kernel.
- **Kernel A** — rebuilt stock kernel with `CONFIG_KEXEC=y` plus KEXEC-only
  `crash_setup_regs` fix; ARM XZ `b91b014d…`.
- **Manager** — custom initramfs (`manager.cpio.xz` `8965a7c7…`) in p1 that
  defaults to stock via kexec and can select kernel B.
- **CheckRestore** — Véra launcher trigger that asks the running-OS device
  script to restore p1 to the verified stock image (`28439a68…`).
- **Checkrestore retry** — armed `f2b61aeb…` restore stage, not yet run.
- **r16** — earlier custom p1 wrapper with stock kernel retained; proved
  marker execution on this exact device (`[0.504072]`).
- **DAM** — USB-C Debug Accessory Mode; custom CC/SBU resistor cable;
  analogous PW5 UART path via MAX20342; unverified on PW7; 1.8 V caution.
- **Marker** — `INKLAB_BOOT_MANAGER_START:p1-kexec-boot-manager`; text
  evidence of manager execution found in dmesg/kmsg captures.
- **Stock image hash `28439a68…`** — original p1 stock image (13,631,488 B),
  preserved as `p1-original.img`.
- **Wrapper hash `a4524231…`** — current production p1 boot-manager wrapper
  image (13,631,488 B).
- **Receipt / COMMITTED / DONE** — device-side arming and commit records;
  `COMMITTED` marks a published or committed-failure result, `DONE` its
  completion flag. Only `fetch-*` validation authorizes disarm.
