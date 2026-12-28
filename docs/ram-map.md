# AO5 RAM shelf layout

**The 16 MiB shelf fits in the fresh QEMU machine.** The saved Linux map also lists its entire range as System RAM. That map cannot establish whether any page of the range is available on a running Kindle. The default image, stacks and display buffers have known conflicts with the installed system. The [relocated reader](high-ram.md) avoids those named ranges in a separate simulated layout.

The [host validator](../qemu/ram_map.py) runs before the [shelf loader](../qemu/ram_shelf.py) supplies a file to QEMU. It checks the actual ARM32 ELF, the captured DTB and the packed shelf length. It raises `ValueError` on a layout mismatch. No local disk image is needed.

## Run the diskless reader

From the Zero project folder with the local AO5 emulator and previously captured tree, run either command.

```sh
python3 amaro.py reader --ram-shelf --samples --no-state
python3 amaro.py reader --ram-shelf --library "$HOME/Zero Library"
```

The first command opens the three included samples without using your saved profile. The second uses a [local library](exchange.md) and saves progress and bookmarks on the Mac. Both use the native ARM32 renderer. The KOReader service remains separate. The record limit includes every layout, cover, chapter, highlight and shelf record. If a library exceeds the limit, select fewer books.

The launcher creates private temporary copies of the validated ELF and DTB plus a packed shelf. QEMU loads all three into a fresh virtual machine. No emulated drive or card ROM is attached. Zero starts through the simulator's direct entry stub. It still uses the modeled panel, input, interrupt controller, timers and UART. This test gives no evidence that physical firmware can start the program or return to stock.

## Verify reading, persistence and controller access

```sh
python3 -m unittest qemu.test_ram_guest qemu.test_ram_shelf -v
python3 -m qemu.readiness
```

The tests cover missing and damaged input, boundary reservations, the full 2,047-record shelf, checkpoint restoration across RAM and card modes, and guest translation checks. The [readiness rehearsal](readiness.md) also checks controller activity using QEMU's memory-region trace, including a positive control that reads an invalid virtual boot header. Exit 2 from the rehearsal means installation is withheld.

The packed shelf begins with `ZERORAM1` followed by three little-endian 32-bit values giving record count, payload length and CRC32 of the payload. All remaining header bytes through offset 4095 are zero. Each 8,192-byte record is space-padded and ends in byte 0x0c. The checksum detects accidental damage only.

## Reproduce the check

From the project root, run the offline tests. They compile the RAM reader with Cargo offline, exercise synthetic DTBs and compare the existing private capture when available. They need the local build prerequisites, including the ARM32 Rust target, Mac reader fonts and `dtc`. They do not start QEMU.

```sh
python3 qemu/test_ram_map.py -v
```

The following example uses the test build and the smallest valid shelf length, a 4096-byte header and one 8192-byte record. Set `--shelf-size` to the actual byte count when checking a particular shelf. The loader always supplies that count directly.

```sh
python3 -m qemu.ram_map \
  --dtb ../pw7-diagnostics/live/hardware.dtb \
  --elf target/ram-map-tests/armv7a-none-eabi/release/micro \
  --shelf-size 12288 \
  --iomem ../pw7-diagnostics/live/iomem.txt
```

The JSON output uses integer addresses and **exclusive end addresses**. Omitting the optional saved resource map yields `stock_linux: null`. The result always has `hardware_ready: false`. The size check covers the layout only. The [guest reader](../src/bin/ram_shelf.rs) separately checks the shelf header, CRC and record terminators.

## What the simulator reserves

The [AO5 board model](../qemu/hw/arm/amaro.c) exposes four RAM banks inside the tree's full 1 GiB range from `0x40000000` to `0x80000000`. The shelf occupies eight 2 MiB blocks in the third bank, which extends from `0x45600000` to `0x5f000000`. The full slot stays protected even when the loader supplies only a few records. Up to 2,047 whole records fit after the header.

| Start | End | Purpose |
| --- | --- | --- |
| `0x40000000` | `0x402fffc0` | Image window, including low entry area, code, constants, data, BSS and linker gaps |
| `0x402fffc0` | `0x40300000` | Privileged [terminal fault record](kernel.md#terminal-faults) and padding |
| `0x40300000` | `0x40800000` | Kernel, reader and hash stacks |
| `0x40800000` | `0x41000000` | Frame pool, padding and exchange page guard |
| `0x41000000` | `0x41400000` | [Non-cacheable display staging](dma.md) |
| `0x41800000` | `0x41e00000` | Driver stack and buffer window, including the unused storage task slot |
| `0x44000000` | `0x44080000` | Dedicated DTB window |
| `0x44080000` | `0x44326600` | Stock initrd reservation, left unused |
| `0x48000000` | `0x49000000` | RAM shelf |

The [ELF audit](../qemu/native_image.py) requires the standalone RAM shelf profile and checks all loaded segments including zero-filled memory. Each guest allocation must fit wholly in a single mapped bank. The validator checks the fixed AO5 memory node, two-cell address and size declarations, header reservations, static reserved-memory children and initrd bounds against the [saved map](../qemu/ao5-live.csv). Missing, overlapping, truncated, ambiguous or dynamically sized reservations are rejected.

The saved DTB totals 86,144 bytes. It ends at `0x44015080`, 128 bytes past its own header reservation. The validator recognizes this exact length mismatch and guards the entire 512 KiB slot. All other header reservations remain off limits.

The [HWTCON model](../qemu/hwtcon.md) stores its two work planes privately. Their modeled interval from `0x44d00000` to `0x4553ac00` stays inside the display pipeline reservation. That reservation is an unmapped hole for ordinary guest RAM. The display model provides no evidence about physical DMA.

## Reading the saved Linux comparison

The optional report converts inclusive Linux endpoints to exclusive ends. It requires the four complete System RAM banks and unmasked kernel code and data ranges. The saved map lists no more specific resource inside the shelf slot. This leaves page allocation and ownership unknown.

The ELF segments, kernel and user stacks and frame window intersect Linux's named kernel code range. Display staging overlaps kernel data from `0x41100000` through the exclusive end `0x41400000`. The [hardware prerequisites](../qemu/native-peripherals.md) remain unresolved. The static check only describes a new simulated machine.
