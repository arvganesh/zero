# Zero on two virtual Paperwhite boards

The full ARM32 reading room ran on Zero's amaro32 machine and a separate [Bellatrix4 emulator](https://github.com/katadelos/qemu/tree/8e2b371ddf45231f499e320dff6cc53e16847952) with the Amaro profile. Both used the same locally saved AO5 device tree, the same three EPUBs and identical shelf bytes. Both ran without a disk backend. The [latest comparison](zero-readiness.json) includes per-screen hashes, separate ELF hashes, display transfer counts and the measured memory conflict.

## Reproduce

From the project directory, use the [AO5 prerequisites](../qemu/README.md) and a separate Bellatrix4 QEMU build. The following commands use this workspace's existing local build location. The source archive excludes binaries, fonts and the private device tree.

```sh
second="$(cat target/ao5-lab/build-dir)/build/qemu-system-aarch64"
python3 -m qemu.cross_display --qemu "$second"
python3 -m qemu.readiness --bellatrix-qemu "$second"
```

The comparison exits zero only after both displays and the guest frames pass. The combined rehearsal still exits 2 to withhold installation. Without a second emulator the standard rehearsal reports the independent comparison as unrun.

## What failed and what changed

UART control originally passed all ten screens. A simulated finger tap at the same spot on both Home screens only opened the book on amaro32. Bellatrix sends protocol v2 contact reports. The old reader only recognized the default FocalTech layout.

The [decoder](../src/touch_report.rs) now accepts a single slot-zero contact in either format. V2 counts records even on release, starts the contact at offset four and supplies four fractional bits per coordinate. The vendor driver drops those fractional bits. Zero follows that convention and cancels any unsupported or malformed gesture. The [touch notes](../qemu/touch.md) describe the evidence. A real report from this PW7 has not been captured.

## Screen and input checks

| Screen | Input |
| --- | --- |
| Home | Initial frame |
| Page 1 | Tap Start reading |
| Page 2 | Tap right edge |
| Sleep | Standby key |
| Restored page 2 | Tap to wake, with no page turn |
| Bookmark | Tap the bookmark control |
| Night mode | Contrast key |
| Library | Library key |
| Other book | Select the second book |
| Second book page 1 | Tap Start reading |

The [comparison](../qemu/cross_display.py) reads the selected guest frame, verifies every byte of the [DMA staging buffer](dma.md) and checks every RGB pixel of the simulated screen after each event. It checks that the display is grayscale and nonblank, that the awake frame is restored after standby, and that other states produce distinct frames. The two renderers produce identical 8-bit source frames. Each screen must match its own model before comparison across models.

- amaro32 displays the top four luminance bits expanded to 0–255 in steps of 17.
- Bellatrix's MDP writeback and visible panel must each equal the full 8-bit source. Comparing that screen at the same 16 shades as amaro32 yields identical pixels.
- The last Bellatrix run reported 10 writebacks, 10 refreshes, 20 pipeline triggers, 10 waveform triggers and zero writeback or scanout read failures.

## Hardware limits

These are two emulators using the same application. They share some assumptions about DMA and completed power initialization. Neither communicates with a physical panel. QMP confirms no block backend, and MMIO traces show no guest MMC controller transactions. The Bellatrix machine still models an eMMC controller and initializes synthetic boot area data internally.

The Bellatrix test uses the existing simulation-only [launcher](../qemu/compare_bellatrix.py) in the model's reset slot at `0x44e00000`. That address falls inside the real display pipeline reservation. The launcher runs once before any display activity. Zero's MDP variant also reserves a DMA output window from `0x41400000` to `0x41800000`, intersecting running stock kernel data up to `0x41480df8` exclusive. Neither layout is a physical installation plan. No stock firmware, physical USB, hardware reset, charger, panel voltage or flash operation is part of the comparison.
