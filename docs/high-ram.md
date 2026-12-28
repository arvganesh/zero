# A diskless reader outside the saved PW7 kernel ranges

Zero's `high-ram` profile runs the ARM32 reading room from a different part of a fresh amaro32 virtual machine. The original reader collides with Linux kernel code and data in the saved PW7 memory map. This one moves the executable, task stacks, page tables, frame pool and driver buffers 96 MiB higher. It uses the existing sample shelf and device tree.

**Do not flash this build.** The saved Linux map identifies some owners of RAM. It cannot identify every live allocation. No Kindle firmware has supplied these pages to Zero, started this reader or returned to stock after running it. The test creates a new machine and supplies its entire startup environment.

## Run it locally

Use the [AO5 QEMU setup](../qemu/README.md) and the saved `hardware.dtb` and `iomem.txt` in the private diagnostics folder. The first command runs the headless reader test. The second runs tests with synthetic inputs, including deliberate page table faults. One additional map check uses the saved capture if available.

```sh
python3 -m qemu.high_trial
python3 -m unittest -v qemu.test_high_map qemu.test_high_trial qemu.test_high_isolation
```

To audit an existing build without starting QEMU, use `python3 -m qemu.native_image --high-ram PATH_TO_ELF`. The [RAM map command](ram-map.md#reproduce-the-check) also accepts `--high-ram` and requires the saved `--iomem` file for that profile.

The [full rehearsal](readiness.md) uses the same shelf bytes for both readers. Its [report](zero-readiness.json) records the new profile under `high_ram`. The older `memory` and `diskless` sections still describe their original images. The Mac launchers, card ROM, USB reader, power telemetry and translated display tests retain their existing layouts.

The [retained RAM recovery test](slot-restore.md) uses this exact high reader as the fallback. The ROM can replace a stalled candidate from a separate checked copy while the first bank remains protected.

A separate [cold restart trial](stock-return.md) uses `high-ram,bellatrix-mdp` on Bellatrix4. That build uses the gap below the driver stacks for DMA output. The original high RAM reader and its fallback trials keep the gap unused. Specify both `--high-ram` and `--bellatrix` when checking this combined profile with the ELF and layout tools.

The [ARM loader](dispatch-return.md) uses an additional 128 KiB window at `0x45800000` and a 20 MiB source window at `0x4c000000` in a separate test. No physical RAM has been allocated for either.

## Which bytes move

Addresses in the table are physical. End addresses are exclusive. The host [ELF audit](../qemu/native_image.py) checks the four loadable segments, their permissions, zero-filled bytes, entry point and a unique profile marker. The [memory audit](../qemu/ram_map.py) checks the entire 30 MiB window including gaps, the whole DTB slot, shelf and journal bank against the tree and named Linux resources. Missing map evidence stops the high placement check. The card packer rejects this profile.

| Start | End | Purpose |
| --- | --- | --- |
| `0x40000000` | `0x43000000` | First 48 MiB bank, filled with a test pattern and left unmapped by the reader |
| `0x44000000` | `0x44080000` | Existing DTB slot, including its 128-byte reservation shortfall |
| `0x46000000` | `0x46008000` | Simulator EL2 entry and padding |
| `0x46008000` | `0x46200000` | ARM32 code, read-only data and padding |
| `0x46200000` | `0x46300000` | Kernel state, page tables and terminal fault record at `0x462fffc0` |
| `0x46300000` | `0x46800000` | Kernel, reader and checksum stacks |
| `0x46800000` | `0x47000000` | Frames and padding |
| `0x47000000` | `0x47400000` | Display DMA staging |
| `0x47400000` | `0x47800000` | Unmapped gap in the original reader. DMA-only output on the high MDP build |
| `0x47800000` | `0x47e00000` | Display and input services plus an unused driver slot |
| `0x48000000` | `0x49000000` | Read-only RAM shelf |
| `0x49800000` | `0x49808000` | Reader-only [warm-reset progress](retained-progress.md), untouched on a plain shelf |

## Evidence and limits

The [guest test](../qemu/high_trial.py) seeds the first bank before the loader runs. It checks that bank after loading, after each of seven screens and after exit. The protected snapshots also cover the tree slot, immutable image and shelf. A write restored between checks could go undetected.

The test opens the first book by touch, turns to page two, adds a bookmark, enters standby, wakes by touch and switches to night mode. It compares each display capture with the frame and the staging buffer. The wake image must match the bookmarked page. The peripheral trace must show the shifted display and touch buffers and zero MMC activity. This uses the simulated panel and input controller.

The host and guest reject eleven conflicting reservations. A separate tree with a reservation at `0x47e00000` must still boot. Rejection requires code 7, unchanged kernel data and fault area, and zero observed MMIO. The guest already needs scratch stack space to parse the tree. The simulator reserves it before execution. A future caller must establish memory ownership before loading any segment or using that stack.

Before enabling translation, Zero [checks the descriptors](../src/bin/high_map.rs) in all four task address spaces against the expected fixed layout. It then probes the effective mappings in assembly. The [isolation test](../qemu/high_isolation.py) compiles a separate diagnostic copy with a selector absent from the normal reader. A clean control must read, sleep, resume and exit. Twenty-one bad mappings cover stale low addresses, a foreign page table, DMA aliases, an exposed card controller, cache attributes writable shelf data and unsafe journal mappings. Six of the cases check the journal for caching, executable access, a shelf alias, a ninth page, access from another task and an oversized block. Each must produce kernel fault 10 before the interrupt controller starts, with an empty MMIO trace and the first bank intact.

The test has no drive, stock Linux instance or physical recovery mechanism. A clean run cannot establish whether the real board can enter this CPU state, use these DMA addresses, survive a reset or resume the stock system.
