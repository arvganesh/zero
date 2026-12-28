# AO5 recovery readiness

**Keep the physical Kindle unchanged.** The owner reports a 2026 Paperwhite
running 5.20.3.0.2, build 5005950001. The [live map](ao5-hardware.md)
confirms AO5 and AArch32 Linux. I found no verified way to boot an owner's
kernel once from RAM or restore stock firmware offline if the installed
kernel cannot start. Neither capability has been demonstrated on this unit.

The [compact backup rehearsal](../docs/compact-backup.md) tests a partial backup on a generated disk. It contributes zero physical recovery evidence.

The [actual kernel report](ao5-hardware.md) rules out the standard ARM
kexec path on this build. See the [Linux 5.15 ARM configuration](https://github.com/torvalds/linux/blob/v5.15/arch/arm/Kconfig#L1680-L1692).
The shell diagnostic ran, but stock Linux denied execution of the
separate reader application from USB storage. That denial does not
identify the underlying access policy or establish bootloader behavior.

## The recovery menu seen at startup

In the catalogued Amaro 5.20.3 boot image, the [initial filesystem](recovery_stage.py)
links `/init` to `bin/recovery-util`. That executable contains the recovery menu
prompt. Across four simulated stock starts in the [interruption test](../docs/remount-return.md),
the prompt appeared after Linux started `/init` and before the loop0 mount.
The menu therefore depends on the Linux kernel in this image. No menu option
was activated. This observation does not test other firmware versions or rule
out a separate earlier mechanism.

## Evidence and limits

| Evidence | What it establishes |
|---|---|
| [Amazon Paperwhite 2026 guide, chapters 1 and 8](https://d1ergij2b6wmg5.cloudfront.net/kug/kindle_paperwhite_2026/v1/en-US/html/kug.html) and [factory reset](https://digprjsurvey.amazon.com/csad/help/node/G4EWAYLEKM2UGFAC) | Restart can address a hang. Reset erases user data. Neither procedure documents restoring a missing or damaged kernel or loading a temporary owner image. |
| [Amazon update catalog](https://digprjsurvey.amazon.com/csad/help/node/GKMQC26VQQMM8XSW?theme=light) and [manual update procedure](https://digprjsurvey.amazon.com/csad/help/node/GFAE5G5UGCYA25DW) | The listing shows 5.20.3 for this model. The documented update requires a working Home screen and Settings. Compatibility with the reported build for offline recovery is unverified. |
| [KindleModding recovery](https://kindlemodding.org/jailbreaking/faq/kindle-recovery.html), [Jobman tested devices](https://github.com/KindleTweaks/jobman#tested-devices-default--recovery-mode) and [VeraDroid 2026 safe mode](https://veradroid.wenjin.jp/guide/docs/jailbreak-2026) | Jobman describes startup troubleshooting and omits PW7 from its tested list. VeraDroid describes disabling its own startup changes. Neither documents restoring an AO5 whose kernel cannot run. |
| [Zero boot](boot.md) and [virtual storage](storage.md) | The emulator supplies its own ROM, FIT and two-partition disk. The live system reports ten partitions. The guest's load address overlaps running Linux. Never copy this disk onto the Kindle or load the guest into live kernel memory. |

## Community cross-check, 26 December 2026

The [KindleModding model table](https://github.com/KindleModding/kindlemodding.github.io/blob/main/static/models_json_generator.py)
calls this platform Platao5 and the board Amaro. [KindleTool](https://github.com/NiLuJe/KindleTool/blob/master/KindleTool/kindle_tool.h)
places PW7 in generation 13. Searches for the seventh generation often return
the 2015 PW3. I checked model, firmware, whether physical hardware was used
and which parts of stock Linux must still run.

| Candidate | Evidence for this decision |
|---|---|
| [Jobman](https://github.com/KindleTweaks/jobman/blob/a64e5820bf0fc8d2243ca321502e719b20859d79/src/main.rs) and [KMRP](https://github.com/KindleModding/kindle_modding_recovery_project) | Jobman's recovery service starts through Upstart. KMRP also runs in user space. This explains why an early recovery screen can precede the progress bar while still requiring a running Linux kernel. Neither can cover a failed kernel handoff. |
| [Katadelos's PW7 emulator notes](https://github.com/katadelos/eink-emulator/blob/main/docs/paperwhite-7.md) | Strongest model match. The experimental Amaro AO5 model imports the signed stock kernel and unchanged bootloaders. It uses a synthetic waveform and an 8 GiB virtual disk. This is useful as a reference for stock startup in QEMU. It demonstrates neither a physical alternate kernel boot nor a device restore. |
| [MobileRead kernel discussion](https://www.mobileread.com/forums/showthread.php?t=322956) | The same missing kexec feature led to a custom-kernel discussion on PW3 with 5.10.1.1. The hardware and firmware differ. |
| [Original Kubrick](https://www.mobileread.com/forums/showthread.php?t=206064) and [2026 compatibility update](https://www.mobileread.com/forums/showthread.php?t=374886) | The original explicitly excludes Paperwhites. The recent change concerns UEFI support on the host PC. The author reports testing a Kindle Touch. |
| [Alpine Kindle](https://github.com/schuhumi/alpine_kindle) and [MinOS](https://github.com/ywtak/minos#other-devices) | Alpine runs a user environment under the existing Linux kernel. MinOS targets older hardware and excludes Paperwhites. |
| [Public Kindle Modding Discord archive](https://www.answeroverflow.com/m/1569804770028298261), [Reddit firmware thread](https://www.reddit.com/r/kindlejailbreak/comments/1ysn8yn/kindle_520302_firmware_jailbreak/) and [2026 model thread](https://www.reddit.com/r/kindle/comments/1yqgn0b/jailbreak_paperwhite_2026/) | The indexed Discord excerpt concerns update management. The firmware match is a 12th-generation owner. The 2026 thread discusses homebrew. None demonstrates a boot or restore on the target hardware. |

This review covers publicly accessible material. Private Discord messages
and the postmarketOS device index were unavailable. Lack of a verified
procedure is an evidence gap, not a claim of impossibility.

### Katadelos PW7 comparison

I checked [revision a991abe4](https://github.com/katadelos/eink-emulator/tree/a991abe423b6f01eb46abe8b36aa759d77ff5d56)
against this unit's [measured partition map](ao5-emmc.csv) and the previously
extracted 5.20.3 update on the Mac. The owner reports 5.20.3.0.2 on the device.
These are different firmware versions.

The [current PW7 guide](https://github.com/katadelos/eink-emulator/blob/a991abe423b6f01eb46abe8b36aa759d77ff5d56/docs/paperwhite-7.md)
supports importing an update package. A physical partition dump is optional.
I checked the five local inputs against the [catalogue](https://github.com/katadelos/eink-emulator/blob/a991abe423b6f01eb46abe8b36aa759d77ff5d56/models.json)
and [import code](https://github.com/katadelos/eink-emulator/blob/a991abe423b6f01eb46abe8b36aa759d77ff5d56/eink_emulator/firmware.py).
The extracted package contains U-Boot, BL2, TEE, the boot image and compressed
root filesystem. Decompression reproduced the existing 1,280 MiB root
filesystem byte for byte. Its version file identifies Amaro. The stock
FIT selects AO5 and an ARM entry at 0x40008000. A subsequent [stock handoff test](native-entry.md#stock-firmware-comparison-in-qemu)
ran the upstream QEMU board twice with an isolated temporary disk. Both
runs reached the stock Linux entry point. No on-device restore was attempted.

| Question | Result |
|---|---|
| Where does the model start? | The catalogue selects `mt8113-bellatrix4` with board `amaro` and boot stage `u-boot`. Zero's bundled QEMU lacks that machine. This configuration cannot demonstrate an earlier physical ROM recovery path. |
| Which geometry matches? | Both models describe 1 GiB RAM and a 1272 × 1696 display. The upstream virtual disk is 8 GiB. The unit reports 15,758,000,128 bytes of eMMC user storage. |
| Does the disk mirror the PW7? | Comparing the [AO5 builder](https://github.com/katadelos/eink-emulator/blob/a991abe423b6f01eb46abe8b36aa759d77ff5d56/eink_emulator/images/ao5.py) and [GPT allocation](https://github.com/katadelos/eink-emulator/blob/a991abe423b6f01eb46abe8b36aa759d77ff5d56/eink_emulator/images/gpt.py) with the live map gives zero matches on both start and length across ten partitions. Even p8, identical in size, begins 681 MiB later in the emulator. |
| What did the emulator establish? | The 5.20.3 stock U-Boot supplied r1=0. The generated tree matched the physical map over all 112 exported ranges. The physical recovery mechanism, acceptance of an owner kernel and panel power sequence remain unverified. |

### PW7-size stock rehearsal

The [stock geometry trial](../docs/stock-geometry.md) supersedes the original 8 GiB disk for comparing partition ranges. It boots unchanged 5.20.3 software in Bellatrix4 with the ten measured extents and a generated GPT. Stock Linux mounted the synthetic ext4 user volume and issued writes into p10 through the temporary overlay. The earlier entry-only comparison remains useful for register and tree checks. Both start at U-Boot. The [4 MiB comparison](../docs/capacity-return.md) also matches the two boot area capacities. The emulator still uses RAM for their contents and a simulated storage controller.

The [reassembly test](../docs/user-area.md#rehearse-backup-reassembly) exercises a complete user-area reconstruction using synthetic storage. The [readback checker](../docs/user-area.md#compare-an-independent-readback) requires separate, existing local copies. Neither tool accesses a physical reader.

### Cold restart and kernel loss

The [same-VM reset trial](../docs/same-vm-reset.md) keeps the virtual disk overlay attached across a host-requested reset. The [automatic recovery trial](../docs/boot-watch.md) adds a one-shot timer to the emulator and checks five failures without a host reset. The [runtime trial](../docs/live-watch.md) keeps monitoring the input loop once startup succeeds. The [progress recovery trial](../docs/save-return.md) retains the last confirmed bookmark in a separate simulator file through those resets. The [ARM loader trial](../docs/dispatch-return.md) checks rejection of damaged inputs and a reset after half a copy. The real watchdog and reset destination remain unverified.

The [power trial](../docs/power-return.md) adds read-only simulated power telemetry and cover cycles to the progress recovery test.

A separate [guest reset](../docs/guest-return.md) reached stock Linux after a tap in the simulated reader. A stalled reader cannot use this control.

The [cold restart trial](../docs/stock-return.md) started archived Linux on
the same generated base after a rejected Zero startup, a stall and a stop
while reading. In a separate [repair test](../docs/stock-return.md#kernel-loss-and-repair)
the Mac restored a synthetic kernel partition after a confirmed U-Boot
header error. The restored disk matched its original checksum. Both tests
depend on a host that can select the next VM and read the whole virtual disk.
The PW7 has no demonstrated equivalent under the current setup.

### Read-only boot-area status

MTP exposes selected user files. The [ten measured partitions](ao5-emmc.csv)
share a 15,758,000,128-byte eMMC user area. Linux documents separate
[MMC hardware boot areas](https://docs.kernel.org/driver-api/mmc/mmc-dev-parts.html).
The [upstream PW7 guide](https://github.com/katadelos/eink-emulator/blob/a991abe423b6f01eb46abe8b36aa759d77ff5d56/docs/paperwhite-7.md)
also treats the first boot area and partitions 1 and 8 as separate inputs.

The recovered root session has since read boot areas 0 and 1 back. The
4,194,304-byte boot-area-0 dump matches a reconstruction from the extracted
firmware byte for byte; digest, layout and caveats are in
[hardware.md](../docs/hardware.md#emmc-boot-area-readback-25-december-2026).
Boot area 1 holds the unit's `beefdeed` IDME table (device-unique identifiers,
calibration and keys; values stay local), one unidentified 2,352-byte blob
(purpose unknown) and a Ubiquitous QuickBoot FIT. That FIT is byte-for-byte
identical to the `quickboot.img` shipped in the update archive (SHA-256
`dd2d74289f38a0ccf3c99fa7487a945948abfaccd2e0c174fcd3918715d1dcae`), so it is
distributed firmware rather than unit session state; U-Boot carries a "fail to
load quickboot partition" diagnostic, and no automatic fallback from boot area 0
to boot area 1 has been demonstrated on this unit. The read wrote nothing, and
no manual `PARTITION_ACCESS` (`force_ro`) or boot-enable change was made; the
dump does not show whether the kernel mmc driver issues partition switching
commands on its own. The dumps came from the unit; the archive holds the
distributed components, not this unit's identity data.

A byte-verified copy is still not a recovery path. It becomes one only with
an independent environment that can execute and write the boot areas back
when the installed kernel cannot run. No such executor has been demonstrated
for this unit; QEMU can discard an overlay from the host but offers no
equivalent for the physical Kindle.

A usable rollback plan must identify everything a proposed change can
affect, obtain consistent verified copies and demonstrate that an independent
restore environment can put them back when the installed kernel cannot run.
For a p1 rollback, that executor must restore the affected partitions
independently of the installed kernel; boot-area restoration is a separate
capability if those areas are affected.

## Local backup check

Run `python3 -m stock.arm32.backup_audit` from the project root to check
the two saved 4 MiB boot areas without USB. The check only reads files.
It compares each retained image with its saved checksum records and checks
the capture log where available. It compares the working copy in
`target/boot-area-backup` when present. The retained copies in the sibling
`pw7-diagnostics` folder survive a Cargo clean. Both locations share one
Mac. File permissions restrict access but do not encrypt these files.

Exit code 0 means both retained files passed and any working copies agree.
Exit code 1 means missing or inconsistent evidence. Neither result verifies
the origin of a capture, the state of the Kindle today or a restore procedure.
The report omits paths, fingerprints and capture identifiers.

The [readiness report](../docs/zero-readiness.json) compares the saved
inventory with two local reports when available. A source-only checkout
reports missing witnesses. A contradictory report stops the check. The
16 GiB virtual card exceeds the physical user area by 1,421,869,056 bytes.
A full copy would reach all ten partitions, including user data. The 2,048
sectors before p1 and 33 sectors after p10 may contain disk metadata.
No writable space has been verified. Neither boot area backs up the 13 MiB
kernel partition, the 8 MiB waveform partition or any of the other eight.

The [offline user-area verifier](../docs/user-area.md) checks an explicitly selected full, split or partition-based local backup. The routine readiness check does not open private user-area payloads unless a bundle is specified. A matching receipt does not demonstrate that firmware can be restored after a failed boot.

The [compressed backup rehearsal](../docs/packed-return.md) also covers one-at-a-time ingestion of split backups and an independent checksum catalog. The emulator uses generated data and separate archived boot files. A successful local rebuild does not supply a physical restore mechanism.

### Question for maintainers

> Has anyone demonstrated either of these on a retail 2026 Paperwhite
> PW7 Amaro/AO5, firmware 5.20.3.0.2, with CONFIG_KEXEC disabled?
> (1) A temporary owner kernel boot followed by a cold return to stock.
> (2) Stock restoration when the installed Linux kernel cannot start.
> If so, could you link a public test report with the exact model, build,
> boot stage reached, whether storage changed and the verified outcome?
> Please omit serial numbers, keys and device dumps.

## Evidence needed before any persistent change

1. **Independent recovery.** Obtain an AO5-specific procedure and compatible
   manufacturer recovery package. Verify the package identity and supported
   build range offline. Require evidence that recovery starts without the
   installed kernel, USB document service, network or Kindle UI. A documented
   read-only device identification and package check should allow cancellation
   and return to stock without writing. A dry run alone cannot prove restore.
2. **Temporary boot.** Require a supported one-time RAM boot contract covering
   CPU state, reserved memory, device tree, storage initialization and reset.
   Verify on matching development hardware that a stalled RAM trial returns
   to stock on cold start without changing boot selection or storage.
3. **Restoration evidence.** Require a successful offline stock restore and
   subsequent cold boot on a matching development unit, with the process
   and resulting build recorded. Do not induce a failure on the owner's
   Kindle to obtain that evidence. Preserve personal documents separately.

These checks remain open. No device action or installation is part of this review.
