# AO5 native entry assessment

**Keep the ARM32 reader in QEMU.** The 5.20.3 FIT and the current reader agree on ARM32 and entry address. The saved Paperwhite diagnostics confirm ARMv7 Linux, two processors and a 13 MHz virtual timer. The CPU advertises LPAE, but the installed Linux configuration disables it. Zero uses its own LPAE tables in QEMU. The exact physical entry state, temporary boot method and recovery path remain unverified.

From the Zero root, reproduce the read-only comparison with the private capture available locally.

```sh
python3 qemu/inspect_ao5.py --live ../pw7-diagnostics/live/hardware.dtb \
  --elf target/amaro/book-arm32.elf --reader --iomem ../pw7-diagnostics/live/iomem.txt
```

The [kernel entry checks](../src/bin/entry_guard.S) are also built into an
[isolated diagnostic](entry_probe.rs). Run `python3 qemu/test_entry.py -v`
to test the entry sequence without attaching a disk. The shared checks
reject an unexpected CPU model, affinity, mode or exception state, missing
long-descriptor support, unmasked interrupts, an active MMU or data cache,
unexpected boot arguments and an invalid DTB header before using a stack.
The [interrupt route checks](../docs/entry-audit.md#interrupt-and-shutdown-routes)
then bind the timer and device interrupts to their expected providers.
The diagnostic uses a 16 KiB stack at 0x40014000–0x40017fff after those
checks. It validates the captured tree and reads the CPU counter frequency.
QEMU observes the completion code in registers while the CPU waits. There
is no firmware return path in this test. The test suite verifies that
memory-mapped I/O tracing is silent and uses a separate positive control
to confirm that tracing detects a UART read. Never boot the diagnostic on
the physical Kindle. Its stack and code overlap live Linux too.

The observed inspector exit status **2** is deliberate. The inspector compares selected properties and static reservations. A clear static map says nothing about RAM owned by running Linux.

A separate [call and return rehearsal](../docs/return-trial.md) checks whether a synthetic ARM32 caller can resume after a rejected handoff or a deliberate exception and then launch the RAM reader. It requires its own known stack, vectors and RAM ownership.

## Stock firmware comparison in QEMU

The later [PW7-size stock trial](../docs/stock-geometry.md) follows Linux through the partition listing and dm-0 mount. The original comparison below focuses on the CPU entry and device tree.

Two isolated runs of the archived 5.20.3 U-Boot reached the original
Linux entry point in [Katadelos's MT8113 board](https://github.com/katadelos/qemu/blob/8e2b371ddf45231f499e320dff6cc53e16847952/hw/arm/mt8113-bellatrix4.c).
The test selected the upstream Amaro `device-profile=production` option, 1 GiB RAM, an
8 GiB disposable GPT disk, stock boot and rootfs images, and no guest
network. It started at U-Boot and stopped near the kernel entry point.
The emulator supplies the earlier initialization. This test exercised
neither a physical cold start nor an installation. The unit's reported
firmware is 5.20.3.0.2.

| Observation | Value |
|---|---|
| Program counter | 0x40008000 |
| r0, r1, r2 | 0, 0, 0x44000000 |
| CPSR | 0x600001d3, ARM SVC with interrupts masked |
| Device tree | 86,144 bytes. All 112 exported ranges matched ao5-live.csv, including the 16 MiB display pipeline. |

### Where the emulator differs from the physical PW7

The profile name is misleading for this run. Both trees have the same 442
node paths, but comparing raw property bytes by path and name found 21
changed properties and one present only on the Kindle. The range export
omits the following differences. The saved physical Linux boot log
independently confirms the command line and shows Falcon initializing storage.

| Reported field | Physical 5.20.3.0.2 | Stock QEMU run using 5.20.3 |
|---|---|---|
| `androidboot.unlocked_kernel` | `false` | `true` |
| `androidboot.veritymode` | `enforcing` | `disabled` |
| `androidboot.prod` and `androidboot.secure_cpu` | Both 1 | Both 0 |
| `/mmc@11230000` compatible | `falcon_blk` | `mediatek,mt8518-mmc`, `mediatek,mt8516-mmc` |

These flags describe the reported boot context. They cannot establish
which images the physical bootloader accepts. The two captures also differ
in firmware version, so the comparison cannot isolate the cause. The
Zero reader tests use an emulated storage controller. They do not
exercise the physical Falcon driver.

### Zero entry tests

The original Zero guard rejected r1=0 with code 4. Both Zero launch
paths now use the observed value. The guard also accepts the all-ones
device-tree convention, rejects other IDs and still requires the AO5 tree.
Tests cover both valid and malformed trees for both accepted values.

Zero ran separately in its own emulator with the U-Boot-generated tree.
The isolated entry test passed with the recorded argument registers and
CPSR. The reader passed all eight page checks. Stock U-Boot only started
the stock kernel. No evidence here shows that it accepts Zero.

The private local experiment uses files under `target/ao5-lab`. Compare
the retained tree with the measured map and exercise the reader again
from the Zero root.

```sh
python3 qemu/ao5_map.py --live target/ao5-lab/emulator.dtb --out target/ao5-lab/emulator.csv
cmp qemu/ao5-live.csv target/ao5-lab/emulator.csv
python3 amaro.py check --dtb target/ao5-lab/emulator.dtb
```

## Cross-checking the reader on Bellatrix4

Run [compare_bellatrix.py](compare_bellatrix.py) from the Zero root.
The command below uses the local build of Katadelos QEMU at revision
`8e2b371ddf45231f499e320dff6cc53e16847952`. The default tree comes from
the physical Kindle. Supply `--dtb` to use a different local capture.

```sh
qemu="$(cat target/ao5-lab/build-dir)/build/qemu-system-aarch64"
python3 qemu/compare_bellatrix.py --qemu "$qemu" --board amaro
python3 qemu/compare_bellatrix.py --qemu "$qemu" --board sangria
```

Zero's board boots the direct ARM32 reader via the test ROM and
captures sample book pages. Bellatrix4 boots a second build with the
`bellatrix-mdp` feature enabled by default in this comparison only.
Pass `--direct` to reuse the reference ELF for the negative control.
Bellatrix4 uses its own virtual
EL3 handoff, a four-instruction test launcher and QEMU's ELF loader.
The launcher supplies the three argument registers observed in the stock
emulation. Both boards use disposable generated FAT32 cards. Neither run
uses Amazon firmware or accesses physical storage on the Kindle.

In the first cross-check Bellatrix4 reached user mode, passed the timer
interrupt and touch identification checks, and read all eight pages via
its virtual eMMC. Every page signature and every luminance byte in guest
RAM matched the reference. **All eight Bellatrix4 screenshots were white.**
The command exits with failure on a screen mismatch, even if guest checks
pass. The display reported 16 pipeline triggers, eight waveform triggers,
zero MDP writebacks, zero captures and zero refreshes.

The original Zero driver supplies a direct image address. In the independent
[HWTCON model](https://github.com/katadelos/qemu/blob/8e2b371ddf45231f499e320dff6cc53e16847952/hw/display/mt8113_hwtcon.c#L1348-L1367),
the monochrome image path uses the MDP writeback descriptor to select
the image buffer. A waveform interrupt alone does not establish a displayed
frame. The physical panel behavior and power sequence remain unknown.

With the MDP path, all eight 1272 × 1696 screenshots matched byte for
byte on each of the Amaro (PW7) and Sangria (PW6) emulator profiles.
Both used the same AO5 tree, temporary cards and launcher. This tests a
shared controller model across profiles. It does not validate a PW6
device tree or either device's production boot path.

The [MDP variant](hwtcon.md#bellatrix4-comparison) also writes a DMA surface
starting at 0x41400000. That conflicts with the end of running Linux data
through 0x41480df8. The measurements below apply to the direct build.

## Measured conflicts

All ranges below exclude the end address. The unmasked, saved `live/iomem.txt` reports Linux code at `[0x40008000, 0x41000000)` and data at `[0x41100000, 0x41480df8)`.

| Zero use | Physical range | Conflict with stock Linux |
|---|---|---|
| Reader ELF executable and read-only segments | `[0x40008000, 0x40015a75)` | All 55,925 initialized bytes overlap code |
| Writable ELF segment, cleared at entry | `[0x40200000, 0x4020f110)` | All 61,712 BSS bytes overlap code |
| Stack and frame mappings | `[0x40300000, 0x41000000)` | Entire range overlaps code, including the ROM sector buffer and FIT scratch |
| Display staging mapping | `[0x41000000, 0x41400000)` | 3 MiB overlap data. Expanding one 1272 × 1696 monochrome page writes through `0x4120eaff`, including 1,108,736 bytes of Linux data |

These figures describe the inspected 61,860-byte ELF and [display driver](../src/bin/hwtcon.rs). They rule out loading this layout over the running OS. A fresh boot would still require verified ownership of all memory and quiescent DMA.

The [live DTB](ao5-hardware.md) occupies 86,144 bytes, exceeding its 86,016-byte header reservation by 128 bytes. Preserve the full 512 KiB window at `0x44000000` before the stock initrd. The 16 MiB live pipeline reservation differs from the stock FIT's 18 MiB. Its simulated working buffers fit with 807,936 bytes left, which establishes bounds only.

## What remains to verify

1. **Handoff.** Obtain an authorized boot contract for the exact firmware and a reversible RAM-only trial. The [QEMU ROM](reset.rs) starts in AArch64 EL2 and prepares CPU0 for ARM-state SVC, masked exceptions, r0=0, r1=0 and r2=0x44000000. [Entry assembly](../src/bin/switch32.S) installs vectors and clears BSS after [full validation](../docs/entry-audit.md#full-reader-startup) of the startup arguments, tree and counter. Parsing requires a writable kernel stack before the memory map is confirmed. Verify CPU1 is parked, MMU and caches are in the expected state, and timer, GICv3 system registers and PSCI are accessible. A Linux boot log cannot prove these conditions.
2. **Peripheral ownership.** Validate interrupt routing, clocks, watchdog, storage initialization, DMA coherency and IOMMU mappings independently. The [virtual card](storage.md) uses Zero's own partition layout and FIT. [Display tests](hwtcon.md) assume power and waveform handling. Require board-specific evidence for those sequences before enabling physical output.
3. **Recovery.** Before any persistent change, demonstrate an independent, supported recovery path that works without the installed OS, together with verified restoration media for this exact model and firmware. The emulator ROM, test FIT, disk image and ELF are unsuitable for device installation.
