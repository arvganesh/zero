# Display addresses in the Zero simulator

The saved AO5 device tree describes a display controller attached to an IOMMU. An IOMMU translates device addresses into physical memory addresses. A CPU pointer that works in one emulator can therefore select the wrong memory on a Kindle.

Zero has an optional QEMU mode that gives the panel different addresses from the CPU. The values below are deliberately synthetic. **They are unsuitable for hardware.** The tree describes [which devices are connected](display-map.md) but supplies no live mappings.

## Run locally

Use the project root, the [amaro32 development machine](../qemu/README.md) built with the current HWTCON model and the local AO5 device tree. The interactive command uses the sample books without a saved profile.

```sh
python3 amaro.py reader --ram-shelf --translated-dma --samples --no-state
python3 -m qemu.native_image --translated-dma target/amaro/iova-arm32.elf
python3 -m qemu.iova_trial
```

If Cargo has a custom target directory, replace `target` in the audit command with that path. The translated mode requires the diskless ARM32 reader. The launcher pairs the `amaro-iova` ELF with `-global amaro-hwtcon.translated-dma=on`. The ELF marker catches accidental profile swaps. It provides no authenticity guarantee. Without the option, the default display addresses remain unchanged.

The public tests build their own device tree and run without a Kindle.

```sh
python3 -m unittest -v qemu.test_ao5_dma qemu.test_handoff_trial qemu.test_iova_trial
```

## What the tests establish

The [ARM32 startup code](../src/bin/ao5_dma.rs) checks the device-tree references linking HWTCON, its reserved pipeline, M4U, both local arbiters, the common memory interface, RDMA and WROT. The reader checks provider identity and port order even if the numeric handles change. Eight altered routes must each stop with code 7 before the reader initializes writable data or accesses a modeled peripheral. The startup parser uses stack memory.

The [panel driver](../src/bin/hwtcon.rs) copies a frame into the [staging buffer](dma.md) and uses [typed device addresses](../src/panel_dma.rs) for controller registers. The transfer checks lengths, alignment, overlap and 32-bit address bounds.

| Object | Default device address | Translated device address | Backing in amaro32 |
|---|---|---|---|
| Input | `0x41000000` | `0x88000000` | 2,157,312 bytes at guest address `0x41000000` |
| First work plane | `0x44d00000` | `0x90000000` | Private emulator plane |
| Second work plane | `0x4511d600` | `0x9041d600` | Private emulator plane |

The [QEMU controller](../qemu/hw/display/amaro-hwtcon.c) accepts the exact translated base and checks the entire strided rectangle before accessing input RAM. Both work addresses identify internal planes. Neither authorizes arbitrary guest memory writes.

The [comparison](../qemu/iova_trial.py) uses identical trees and books. It checks the register sequence, staged bytes and displayed pixels across ten screens, including sleep, wake, a bookmark, night mode and a second book. A positive control saves page two in a temporary profile. Each deliberately mismatched reader and controller must stop on the first refresh of a page-one shelf, issue no scan or checkpoint and leave page two saved. All trials check for virtual card activity. See `translated_display` and `diskless.handoff.dma_rejected` in the [report](zero-readiness.json).

## Remaining hardware work

The emulator implements two fixed windows. It omits M4U page tables, invalidation, stream isolation, translation faults and physical cache behavior. The [independent Bellatrix comparison](cross-display.md) uses a different plane layout and identity addresses. Touch and battery DMA remain separate. Physical display power, waveforms, charging, deep sleep, a reversible boot and independent recovery still require hardware evidence.
