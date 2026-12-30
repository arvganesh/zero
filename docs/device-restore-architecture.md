# PW7 Amaro AO5 — where can control return if p1 fails?

**Do not install kernel A on the daily reader.** No local evidence demonstrates
a way to start independently of p1 and restore it on this model. There is also
no established authorized way to boot the proposed rebuilt kernel. Solving
either problem alone leaves the other open.

Scope is the single-button 2026 Paperwhite, owner-reported 5.20.3.0.2
(build 5005950001). This is a review of existing local records only.
A qualifying restore must work with an unreadable or non-booting p1, including
a valid image that hangs **after** U-Boot gives up control. It must bring up
a trusted environment that can run a reviewed device-side script, restore
only p1, verify the entire compatible stock image and reach Home from cold
power-on. Boot areas 0/1, preloader, U-Boot, TEE, GPT, p8 and rollback state
must remain unchanged. Neither raw host flashing nor an unrestricted
firmware update qualifies.

## Evidence and boot map

**Recorded** means a prior PW7 observation summarized in the linked records.
**Static** means code, image structure or strings, with no claim that a
branch ran. The [public releases](paperwhite-review.md) 4977900081 and
4996000002 differ from the reported build. **Analogy** refers to other
devices. **Unknown** means no corresponding demonstration here.
The [Zero fixture](../qemu/boot.md) and Bellatrix4 simulations provide no
physical entry, timing, storage policy or repair evidence. The measured
tables below come from device observations preserved alongside those tests.

```text
Power / reset
  SoC BROM
    -> BL2 preloader          [possible signed download service]
    -> LK handoff? / TEE      [exact order and separate LK stage unknown]
    -> U-Boot                 [retained request? -> fastboot]
       -> booteink -> p1 FIT -> bootm #conf-mt8113-ao5
          |                      | returned failure -> possible fastboot
          |                      v
          |                  ARM Linux + initramfs
          |                      -> /init (stock recovery-util)
          |                      -> kinit -> verified system -> Home
          + no demonstrated alternate kernel slot
```

1. **ROM and first loader.** The [recorded boot-area reconstruction](hardware.md#emmc-boot-area-readback-25-december-2026)
   places BL2 at offset zero in 4 MiB boot0, U-Boot at 0x80000 and TEE
   at 0x180000. Those three packaged components account for the nonzero
   contents. The eMMC banner outweighs a generic NOR source default for
   identifying this layout. ROM selection, first authentication and fallback
   policy are unknown. BL2 strings indicate download authentication, GPT
   checks and fuse-related rollback checks for later firmware. Strings
   cannot prove the checks executed or identify the active fuse values.
2. **Intermediate firmware.** [Boot arguments](boot-chain.md) include LK,
   TEE and U-Boot versions, reset information and an LK-style pointer
   handoff. Neither this ABI nor an LK metadata field establishes a separate
   LK executable. No discrete LK or SPL image was identified in that
   reconstruction. TEE presence is recorded, its role in recovery and
   monotonic storage is unknown. File offsets do not establish execution order.
3. **U-Boot.** The [board source](boot-chain.md) selects AO5 via IDME,
   reads MMC user-area partition `kernel`, checks the FDT header and size,
   then selects the AO5 FIT configuration. The source's 32 MiB ceiling
   is larger than the physical partition. A valid header alone proves
   neither integrity nor a safe RAM layout.
4. **Linux.** [Recorded AO5 Linux](../qemu/ao5-hardware.md) is ARM32
   5.15.41-lab126 with 1 GiB RAM and KEXEC disabled. The [stock image
   study](../qemu/recovery.md) places kernel and initial filesystem together
   in p1. The [offline recovery-util study](../agent-workspace/p1-astra-kit/recovery-study/README.md)
   traces waveform/display setup, update handling and normal exec of
   `/bin/kinit`. [Recorded dm-verity](verity-coverage.md) covers p8 alone.
   The launcher and authorized root used for restoration require later
   working services.
5. **Proposed branch only.** A stock-derived A with KEXEC and a custom
   initramfs would have to start before selecting normal userspace or
   experimental B from outside p1. Running stock userspace under A still
   depends on A. No dedicated B partition or permission to modify other
   storage follows from this design.

### Storage boundaries

[Measured sectors](../qemu/ao5-emmc.csv) are 512 bytes, end exclusive.
[Names and roles](hardware.md#observed-ao5-partition-map) come from the
device inventory. The 15,758,000,128-byte user area is separate from both
hardware boot areas.

| Partition | Sector interval | Recorded role |
| --- | --- | --- |
| p1 | 2048–28672 | kernel, 26,624 sectors, 13 MiB |
| p2 | 28672–45056 | wfm, display waveforms |
| p3 / p4 | 45056–47104 / 47104–49152 | reserved0 / reserved1 |
| p5 / p6 | 49152–1097728 / 1097728–1130496 | persist (/pdata) / miscdata |
| p7 | 1130496–3227648 | snapshot |
| p8 | 3227648–5849088 | system, vroot via dm-0 |
| p9 | 5849088–6897664 | cache, local state |
| p10 | 6897664–30777311 | userdata, userstore |

The [4 MiB boot1 inventory](hardware.md) contains unit-specific IDME data,
boot-mode counters and signed QuickBoot firmware at 0x80000. No boot0
failover, second stock kernel, standalone diagnostics partition or recovery
copy in p7 has been demonstrated. A snapshot label and a reference to
`/diagsfs.img` establish no boot selector.

## Safeguards and their limits

| Mechanism and evidence | When and what it protects | If Linux never reaches /init |
| --- | --- | --- |
| Secure CPU, production and lock checks (static) | Board code distinguishes SBC_EN, AR_EN and lock policy. [Binary analysis](closed-source-analysis.md) reports fail-secure reads. Actual retail state and allowed service operations are unknown. | Earlier firmware can still enforce policy on each attempt. Prevention only. |
| FIT hashes and required configuration signature (static) | U-Boot checks payload integrity and configuration authenticity. The [stock signature analysis](closed-source-analysis.md) identifies SHA-256/RSA-2048 coverage of kernel, ramdisk, AO5 tree and configuration. | Can reject before execution. Cannot detect a valid kernel hanging later or replace bytes. |
| Rollback floor (static) | Selected FIT configuration carries a 32-bit `anti-rollback-version`. [Board code](boot-chain.md) compares it with a type-specific control FDT floor in locked production and rejects lower values. | Rechecked on a new boot. No automatic downgrade or repair. Preserve the exact index. |
| Returned boot failure (source) | The end of `cmd/eink/booteink.c` loops on `fastboot usb 0` if control reaches it after bootm. | Potential service entry only. Earlier read/header exits, resets and hangs need separate evidence. No automatic writer. |
| Retained fastboot request (source) | U-Boot checks and clears MTK_WDT_NONRST_REG2 bit 2 (0x10007024) during board startup. Its reboot-bootloader handler uses `fastboot_set_reboot_flag` to request the next entry. | Requires a previously set request surviving reset. An already running fastboot handler cannot establish first entry. No demonstrated stock Linux setter, cold retention or automatic panic trigger. |
| [TOPRGU watchdog](watchdog-map.md) (recorded) | Linux logged a 31 s timeout, status 8, nowayout 0 and roughly 15.5 s service intervals. Kernel workers may keep feeding it during a userspace stall. | An armed, unserviced timer might reset. Remaining time, early coverage, reset destination and state across kexec are unknown. No evidence expiry sets the service bit. |
| Power key (documented in [recovery notes](recovery.md)) | A 40-second hold and release is ordinary freeze guidance for a healthy installation with no active write. | May restart the same broken image. No verified one-button alternate selection. |
| Counter, safe mode and QuickBoot | Recorded IDME counters have unknown increment, threshold and reset rules. [Véra safe mode and community services](../qemu/recovery.md) concern startup modifications. [Simulated counters](watchdog.md) belong to QEMU. | No demonstrated pre-Linux retry limit, slot switch or fallback to a stock copy. |
| Serial and diagnostics | Locked U-Boot source limits console interaction and sets zero boot delay. [Stock dispatch](../agent-workspace/p1-astra-kit/recovery-study/analysis/annotated/000100f0.c) has a timed Enter prompt accepting CR/LF, diagnostics branches and battery/storage checks. | Only firmware diagnostics could precede Linux. The Enter prompt requires PID 1. Physical input routing and a usable bootloader prompt are unknown. |
| Updates and factory reset | Dispatch checks userstore for updates and references p9/p10 wipes. Low battery can defer startup. Factory reset erases user data. | None of this code runs. No evidence a reset reconstructs p1. |
| dm-verity and PMIC verity indication | Linux verifies mapped system reads. Board source references a verity reboot flag. | Neither validates p1 at runtime nor proves a rescue boot on error. |
| Wrapper marker and CheckRestore | The marker records execution. The reviewed running-OS flow verified and restored a recognized image. | Neither can run before Linux. In-process write rollback needs the writer to survive. |

**Index provenance.** [Package metadata](hardware.md) lists kernel 2,
QuickBoot 1, LK 1, TEE 1 and U-Boot 2 for the examined package. These
are not a measurement of the current floor. The [diagnostic review](paperwhite-review.md)
distinguishes earlier boot argument fields from kernel and QuickBoot FDT
values. The static notes disagree on property word order. Public source
describes `anti-rollback-version-<type>`. The exact live spelling, origin,
persistent backing and advancement rules remain unknown. Neither a zero
default nor the presence of RPMB identifies lock state or storage. Do not
raise an index to test acceptance.

**What r16 proves.** [Recorded results](recovery.md) show the wrapper marker
at 0.504072 s with the stock kernel retained, followed by a running-OS
restore and byte comparison of all 13,631,488 bytes. Stock SHA-256 was
`28439a6812ad09624ed53b1cc0ba2252ab5d0fe3f91cac75e1183335be25ae27`.
No reboot was requested and a subsequent cold boot is unconfirmed. The
[patched candidate](../agent-workspace/p1-astra-kit/patched-kit/README.md)
is separate offline work. Its full pre-read admits only pinned stock or
r16 wrapper bytes. **Even a working new A would be an unknown pre-image.**
A partial write is also outside that recovery contract. A new kernel changes
the signed content. No approved signature path is established for A.

## Failure matrix

“Reset” below means a possible fresh attempt at the same p1. No row has a
demonstrated independent repair. The service candidates below remain
hypotheses even when the processor can restart.

| Failure | Who may regain control? | Remaining restore opportunity |
| --- | --- | --- |
| Interrupted write, unreadable partition, bad header or length | Surviving writer may still act. On reboot U-Boot may fail before bootm. | In-process rollback only if still viable. Unknown digest stops CheckRestore. No guaranteed fastboot loop. |
| Bad hash, signature or rollback rejection | U-Boot if verification returns to the failure loop. | Conditional fastboot entry, no proven repair command. |
| RAM overlap or load failure | Clean loader error may return. Overwrite, fault or reset may prevent return. | Same conditional entry only on the returning path. |
| Decompression failure | Loader-side error may return or reset. Kernel-side decompressor already owns execution. | Only a returning loader can reach that loop. Otherwise possible reset. |
| Early A panic or hang | Panic policy or watchdog may reset. U-Boot no longer supervises execution. | No menu, marker-based action or OS writer. Repeating A may loop indefinitely. |
| Initramfs unpack, missing /init or PID 1 failure | Kernel may panic. A surviving supervisor could continue only if already running. | Stock menu needs intact recovery-util and dependencies. No proven early p1 writer. |
| System mount, modules, UI or launcher fail | Working early userspace may still handle updates. Kernel can keep feeding watchdog. | CheckRestore needs working launcher, root, storage and recognized bytes. MTP alone is insufficient. |
| B load rejected before transition | A can handle a returned error while still healthy. | Default to normal startup under A. No rewrite required. A hung during shutdown loses this option. |
| B fails after transfer | B owns the machine. No normal return to A. Reset may reload intact A. | Require one-shot selection consumed before transfer and default normal boot on restart. Neither is proven. A failure still strands both paths. |

## Candidate routes and evidence needed

These are future evidence requests, not procedures executed here. Prefer
existing documentation and sanitized records. Physical confirmation belongs
on an authorized matching spare. Do not induce faults on the daily reader.

| Candidate and confidence | Entry, trust and p1 capability | Least invasive discriminating evidence |
| --- | --- | --- |
| Vendor-supported pre-OS service (unknown) | Must start without p1 and accept compatible signed rescue software. No documented AO5 script environment yet. | Obtain model/build-specific service scope, entry requirements, write set and rollback effects. Rule out replacement-only or full-device procedures. Opening and serial requirements unknown. |
| U-Boot USB fastboot (source only) | Needs a returning error or independent selector and enabled USB. Retail RAM boot, accepted signatures and p1 permissions unknown. Direct host writes excluded. | Review vendor command policy and existing spare boot traces for pre-Linux entry. On a spare, passive USB observation can establish enumeration only. Require supported signed RAM rescue evidence even if USB appears. No known need for serial if externally selectable. |
| Reboot request (source only) | Retained flag can redirect the next boot. No independent setter demonstrated once A hangs. | Compare existing documented warm and cold service traces on a spare. Require evidence of first entry without a cooperating OS. No register experiments. |
| BL2 download (static plus analogy) | Kindle BL2 contains USB and signed download-agent checks. No approved matching agent or p1-only service established. Unsigned agents excluded. | Seek vendor support matrix and spare passive USB records. Confirm whether external connector suffices or service fixture/opening is needed. A port alone proves no authorization. |
| ROM USB (analogy only) | Exposure, authentication and storage service unknown. No supported writer identified. | Require AO5 vendor mode identification or a passive spare trace identified independently of BL2. No board forcing. Fixture needs unknown. |
| UART, key or factory diagnostics (weak) | Recorded Linux ttyS0 proves neither exposed pads nor interactive firmware. No documented key selector or independent diagnostic writer. | Seek board service documentation and existing receive-only spare logs separating firmware output from Linux. Serial may require opening. Power key alone needs no opening. |
| QuickBoot / snapshot (weak) | Signed resume firmware exists. No demonstrated selection with broken p1, trusted restore environment or p1 writer. | Review documented cold-start dependencies and existing spare resume traces. Require proof of independence from the kernel image. No counter or snapshot edits. |
| Amazon update, recovery menu or reset (dependent) | Signed package contains multiple components including boot.img. Manual update needs Home. Earlier automatic checks still need /init. Exact write set and rollback effects unknown. | Review package manifest and approved procedure offline. Exclude any broader write or index change. No update staging, reset or opening needed for review. |
| MTP / FUSE, launcher and CheckRestore (recorded, dependent) | User files via /mnt/us and fuse.fsp provide transport. Authorized Linux code performed the write. No raw p1 service through MTP. | Existing r16 records establish the limit without opening or retesting. Offline review of digest refusal suffices. Never replay a trigger. |
| Offline eMMC programmer (theoretical, excluded) | Would need board access, compatible tooling and exact geometry. Media access cannot confer signature acceptance. Direct programming violates the device-script restriction. | Limit review to service documentation. Opening and a sacrificial spare would be expected for hardware evaluation. No physical work proposed. |

[Echo comparison](boot-chain.md) reports no ROM 0E8D:0003 in 255
enumerations, BL2 0E8D:2000 with signed downloads and 1949:02B0 after
a signed agent. These are sibling observations only. Neither absence nor
presence transfers to AO5. An identifier cannot establish a boot command,
write authorization or recovery after a post-handoff hang.

## Decision order

1. **Resolve both gates on paper first.** Seek an authorized signing path
   for A and a supported pre-p1 service environment. Prioritize a documented
   independent selector over a bootm error handler. Reject any route that
   requires changing protected firmware, verification policy or indices.
2. **Keep the daily reader unchanged.** Preserve two private verified stock
   copies, one offline, with build records and separate personal backups.
   Reassess compatibility after any firmware change. Rehearse missing B,
   failed load, hung supervisor, interrupted writes and cold default selection
   only on disposable synthetic media. A simulator reset cannot qualify hardware.
3. **Require independent spare evidence before reconsideration.** Match board,
   build and security policy. Require repeatable entry with p1 unavailable
   and after a post-handoff stall, a reviewed p1-only device script, complete
   independent readback, evidence of unchanged protected state and cold boot
   to Home without host assistance. Any write trial needs separate approval.
4. **Owner decision.** Whether to fund a spare or accept potential permanent
   device loss remains the owner's choice. Until both gates close, keep A/B
   experimental work offline and physical apps behind normal startup. If a
   write ever ends in an unknown state while Linux survives, preserve power
   and evidence, stop writes and avoid rebooting away the running environment.
