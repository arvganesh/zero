# Zero Paperwhite AO5 development machine

Run from the project root on this Mac with the bundled QEMU 10 executable,
dtc, fdtget, fdtput and Rust targets `armv7a-none-eabi` and `aarch64-unknown-none`. The Paperwhite
microkernel defaults to ARM32. QEMU starts the Cortex-A53 in AArch64.
The [reset ROM](boot.md) loads the ARM32 kernel and live tree from virtual eMMC.
The private live DTB defaults to `../pw7-diagnostics/live/hardware.dtb`.
Use `--dtb PATH` for another copy. It is excluded from source packages.
The [running USB import](../docs/usb-books.md) uses a separate Bellatrix4 executable and a local Mac display window.
The [front light](../docs/front-light.md) adds independent light and dark preferences and follows standby. The interactive reader needs the updated [HWTCON model](hwtcon.md).

The separate Bellatrix4 comparison now includes an [Amaro RAM correction](../docs/msdc-trial.md). New builds through `qemu.build_watch` leave the first 4 KiB of monochrome RAM free of the color-display mailbox. Rebuild older binaries before comparing stock startup.

The [cold restart trial](../docs/cold-progress.md) tests ARM32 progress recovery using the private simulated journal device.
The [PW7 storage trial](../docs/user-area.md) checks a synthetic partition layout without using a real backup.
The [user-store test](../docs/user-store.md) adds a generated ext4 filesystem and checks loading, fallback and interrupted copies. It requires `e2fsprogs`.
Use the [translated display trial](../docs/iova.md) to test separate CPU and device addresses.

```sh
python3 amaro.py check
python3 amaro.py reader
python3 amaro.py reader --book samples/The-Crossing.epub
python3 amaro.py reader --demo
python3 amaro.py check --cocoa
python3 amaro.py bench
python3 amaro.py check --arch arm64
python3 qemu/test_entry.py -v
python3 -m unittest -v qemu.test_boot_once qemu.test_watchdog_map
python3 qemu/test_arm32.py -v
python3 qemu/test_boot.py -v
python3 qemu/inspect_ao5.py --live ../pw7-diagnostics/live/hardware.dtb
```

See the [reading room](../docs/reading-room.md) for the default library, touch
controls, required local fonts, FreeType and optional KOReader service.
Run `python3 amaro.py reader --ko` to enable it.

The Mac window opens with a visible pointer and scales the display to fit.
Drag a corner to resize the reader. The guest keeps its 1272 × 1696 panel
and touch coordinates.

In the classic ARM32 Cocoa window (`--classic`), click the right half for next or the left half
for previous. Drag left to advance or right to go back. With Terminal focused,
press **n** or space for next, **p** for previous, **m** to alternate
packed monochrome and 8-bit grayscale, and **q** for PSCI shutdown.
The default ARM32 reader loads three original EPUBs from a temporary
[emulated eMMC card](storage.md). Supply `--book PATH` for another local,
unencrypted EPUB. Use `--pick` to select several in the macOS file picker or `--library DIR` for a folder. The Mac prepares covers and paginates the text. The guest reads
and renders each page from FAT32. Use `--demo` for the original synthetic
workload with a fixed header and no storage.
ARM32 waits in WFI until UART RX or touch triggers an interrupt. The ARM64
comparison target polls UART only. The check runs headlessly by default.
Use `check --cocoa` to show the window during automated input.
QMP checks the ROM, read-only kernel bytes and entire DTB in memory on card boot.
It injects gestures, compares screenshots across inputs and pixel formats,
and saves the demo frames in `target/amaro/` and the sample book frames
in `target/amaro/book/`. Checks with a custom `--book` use temporary
screenshots. The benchmark uses the same board, checks 37 cases and five probes, and writes `bench.log`.
Timing reflects TCG, host copies and synthetic delays.

## ARM32 boot path

The default reader boots through the [reset ROM](boot.md) at address zero.
The diskless demo and benchmark use the [EL2 stub](entry32.rs) at 0x40000000
with QEMU loading the kernel and DTB directly for diagnostics. Both paths
enter ARM SVC at 0x40008000 with r0=0, r1=0 and r2=0x44000000.
The [entry guard](../src/bin/entry_guard.S) checks the CPU and boot arguments.
The [entry code](../src/bin/switch32.S) initializes BSS and calls the [DTB validator](../src/bin/ao5_fdt.rs).
The validator requires the expected CPU indices, memory, UART, GIC,
timer, display banks, IRQs, geometry, dual mode, pipeline reservation,
[touch routing](touch.md) and the eMMC resources.
It checks static reserved-memory ranges and FDT header reservations against
the first 20 MiB, driver regions at 0x41800000–0x41dfffff and DTB window. The ROM reports a resource mismatch over
UART. On the direct path, a rejected tree produces a serial exclamation mark.

The guest tests an actual GICv3 virtual timer interrupt at startup, then
runs the [ARM32 task kernel](../docs/kernel.md) with one ASID per task.
Panel, input and card drivers run in separate user address spaces.
The ARM32 build uses soft float with VFP disabled. CPU 1 stays parked
unless the optional KOReader service is active. The headless tests use fdtput to exercise failure paths on temporary
DTB copies. Use `--arch arm64` to run the previous machine without a DTB.
Its output goes to `target/amaro/arm64/`.

## What the machine models

The local 5.20.3 FIT default configuration `conf-mt8113-ao5` selects
`fdt-mt8113-ao5`, model “MT8113 Bellatrix device for AO5”. See the [live hardware report](ao5-hardware.md) for the confirmed differences.

| Resource | Emulation |
|---|---|
| ARM32 card boot | 64 KiB emulator ROM at zero, AArch64 EL2 to AArch32 SVC |
| CPUs | Two Cortex-A53s, EL1 guest, second core available to KOReader |
| RAM | 1 GiB at 0x40000000, four banks matching live /proc/iomem |
| Timer | 13 MHz, physical and virtual PPIs 30 and 27 (INTIDs) |
| GICv3 | Distributor 0x0c000000, redistributors 0x0c080000 |
| Serial | 8250 subset, 32-bit spacing at 0x11002000, SPI 24 |
| ARM32 touch | [FocalTech 0x5452](touch.md), I²C2 at 0x1001e000, DMA at 0x11000180, EINT15, SPIs 86 and 117 |
| ARM32 simulated journal | Optional [private checkpoint device](../docs/cold-progress.md) at 0x110ff000, inert with no backend |
| ARM32 eMMC | [Read-only MSDC subset](storage.md) at 0x11230000, SPI 20, QEMU eMMC and a temporary sparse image |
| Shutdown | PSCI via SMC |
| ARM32 display | 1272 × 1696, [HWTCON v2 subset](hwtcon.md) at 0x14000000, SPIs 172, 184, 183 |
| ARM64 display | Private display page at 0x090c0000, SPI 176 |

The ARM32 reader requests updates through SVC 4. The panel service converts packed
frames, programs both planes and waits on the kernel interrupt broker.
Imported book pages use the whole panel. The fixed-header demo preserves
the top 192 rows after its first frame.
The automated check verifies the rectangles and cleared interrupt status.
The benchmark uses full frames and reports a 100,000 ns simulated scan delay.
The ARM64 comparison device copies full frames directly.

The machine omits multi-touch, Falcon storage firmware, power sequencing, firmware and secure world.
Card boot and system reset are tested. Display state migration is unsupported.

## Native installation status

See the [isolated entry test](native-entry.md), [peripheral checklist](native-peripherals.md)
and [recovery assessment](recovery.md). The [stock Linux app](../stock/arm32/README.md)
exercises the shared page renderer separately.

**Do not flash the ELF.** The stock FIT describes an ARM32 Linux entry
at 0x40008000. The ARM32 guest matches those two fields. QEMU supplies
the initial CPU state, RAM and simulated peripherals. Zero supplies its
own emulator boot code.
A matching address and architecture do not establish that the device
can load this ELF or that the firmware hands off in the simulated state.

The read-only inspector requires `fdtget` from dtc. It compares the local
FIT, RAM reservations and ELF headers. Supply `--fit PATH` to choose a
stock image or `--live PATH` to additionally compare a raw live DTB.
Exit 2 means native installation remains ruled out. No devices are opened.
A documented native entry contract, real peripheral drivers,
a reversible nonpersistent boot test and an independently proven stock
restore path are still needed. The [Jobman tested list](https://github.com/KindleTweaks/jobman#tested-devices-default--recovery-mode)
does not establish PW7 recovery after a failed kernel replacement.

## Concurrent reader builds

Cargo shares the final `micro` output between profiles. The Zero launchers hold a build lock until they have copied the bytes into memory and check the ARM32 feature marker before publishing an ELF. Use `room-arm32.elf` for the native card reader, `ram-arm32.elf` for the diskless build and `ko-arm32.elf` for the KOReader companion profile in the configured target's `amaro` directory. These are simulator artifacts. The build marker identifies the selected features and provides no evidence of firmware acceptance.

## Rebuild QEMU

The existing nested checkout is already patched. For a clean checkout use
QEMU v10.0.0 at `7c949c53e936aa3a658d84ab53bae5cadaa5d59c`. Run these
commands from Zero with a fresh source directory outside paths with spaces.
The patch contains build and virt integration. The seven extra files are
tracked separately so changes survive a fresh QEMU checkout.

```sh
work=$(mktemp -d /tmp/inklab-build.XXXXXX)
git clone --depth 1 --branch v10.0.0 https://gitlab.com/qemu-project/qemu.git "$work/src"
git -C "$work/src" apply "$PWD/qemu/integration.patch"
for file in hw/arm/amaro.c hw/sd/amaro-msdc.c hw/input/amaro-touch.c hw/display/amaro-hwtcon.c hw/display/inklab-epd.c include/hw/display/inklab-epd.h tests/qtest/inklab-epd-test.c
do
    cp "qemu/$file" "$work/src/$file"
done
mkdir "$work/build"
(cd "$work/build" && ../src/configure --target-list=aarch64-softmmu --disable-werror --enable-png)
ninja -C "$work/build" qemu-system-aarch64 tests/qtest/inklab-epd-test
export AMARO_QEMU="$work/build/qemu-system-aarch64"
QTEST_QEMU_BINARY="$AMARO_QEMU" "$work/build/tests/qtest/inklab-epd-test"
python3 amaro.py check
```

The original virt benchmark keeps its 1264 × 1680 timing sink and PL011.
Use `-global inklab-epd.synthetic-ns=100000` for a synthetic delay.
All three machines instantiate their displays automatically.

## Register map

| Offset | Name           | Access | Description                           |
|--------|----------------|--------|---------------------------------------|
| 0x00   | FB_ADDR_LO     | WO     | Guest-physical framebuffer addr [31:0]|
| 0x04   | FB_ADDR_HI     | WO     | Guest-physical framebuffer addr [63:32]|
| 0x08   | FB_SIZE        | WO     | Bytes to consume                      |
| 0x0C   | CONTROL        | RW     | Bit 0: submit, Bit 1: irq-enable, Bit 2: irq-clear |
| 0x10   | STATUS         | RO     | Bit 0: busy, Bit 1: irq-pending       |
| 0x14   | WIDTH          | RO     | Display width (pixels)                |
| 0x18   | HEIGHT         | RO     | Display height (pixels)               |
| 0x1C   | SYNTHETIC_NS   | RO     | Configured pipeline delay (ns)        |
| 0x20   | TICKS          | RO     | Free-running µs counter               |

All registers are 32-bit little-endian.  Access size must be exactly 4 bytes.

## Physical ranges

[ao5-stock.csv](ao5-stock.csv) records the package DTB's 110 physical
register and memory ranges. Ends are exclusive. Overlaps and disabled nodes
are retained. IRQ cells belong to the node, not to individual reg entries.
The model column describes QEMU coverage, not full register compatibility.
The exporter follows root and identity-mapped buses. I²C addresses, CPU
indices and eFuse offsets are not physical memory addresses.
Stock DTB SHA-256 is `c5bf2d8de86a615fc030f5a940e61bc9755b5811865257c0ea37d40ffd6fd59b`.

```sh
python3 qemu/ao5_map.py --out target/amaro/stock.csv
python3 qemu/ao5_map.py --live ../pw7-diagnostics/live/hardware.dtb --out target/amaro/live.csv
diff -u target/amaro/stock.csv target/amaro/live.csv
```
