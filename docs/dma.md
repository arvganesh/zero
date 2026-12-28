# DMA buffers in the ARM32 reader

The CPU now hands display, touch and optional battery transfers to the simulated controllers through separate non-cacheable buffers. A display submission makes a private copy of the current frame. The reader can continue using its cached pages while the panel scans that copy.

**Physical DMA remains unverified.** The saved AO5 log reports translated DMA. The [display route](display-map.md) includes an IOMMU and associated ports. The default QEMU profile uses guest physical addresses as bus addresses. The [translated display trial](iova.md) gives the panel a separate address window and checks both incorrect pairings. CPU page permissions alone cannot confine a DMA engine or establish its view of RAM. No physical driver or storage test is enabled here.

## Address ownership

| Region | CPU mapping and owner | Transfer policy |
| --- | --- | --- |
| Reader pool starting at `0x40800000` | Cached, writable by reader and read-only to panel and checksum workers | No panel submission points here |
| `0x41000000–0x413fffff` | Normal non-cacheable, writable only by the panel task | One full 1272 × 1696 Y8 frame per submission |
| `0x41400000–0x417fffff` | No CPU mapping | Bellatrix MDP output for its scanout model |
| `0x41a00000–0x41a00fff` | Cached input state | The scheduler clears this page on restart |
| `0x41a01000–0x41a01fff` | Non-cacheable input page | Touch TX at offset 0 and RX at 64 |
| `0x41a02000–0x41a02fff` | Non-cacheable input page in the Bellatrix power build only | PMIC TX at offset 0, RX at 64 and ownership marker at 128 |
| `0x41a03000–0x41a03fff` | Unmapped | Guard between the transfer pages and the rest of the input stack |

The [scheduler](../src/bin/scheduler.rs) uses a third-level page table for the input region. MAIR slot 0 selects cached normal memory, slot 1 device registers and slot 2 outer and inner non-cacheable normal memory. Slot 2 uses attribute byte `0x44`. See the [Linux ARM LPAE attribute table](https://github.com/torvalds/linux/blob/master/arch/arm/mm/proc-v7-3level.S#L90-L104) for the byte encoding. Zero selects its own slot numbers.

Before starting tasks, [ARM32 startup](../src/bin/switch32.S) switches through the task translation tables. It requests user translations for the relevant addresses and checks the physical page number, fault bit, long descriptor format, effective attribute and shareability. Additional probes require access to fail across task boundaries. The checks sample block endpoints and specific pages. They do not enumerate every alias or validate any physical IOMMU mapping.

## Completion and errors

The [panel](../src/bin/hwtcon.rs) expands packed pages or copies full grayscale frames into the same aligned staging area. The copy adds 2,157,312 bytes of data per full grayscale refresh. The service orders writes before triggering DMA and refuses to replace a frame until completion. A failed refresh follows the [panel failure policy](panel-recovery.md). The working planes remain private to the device models.

The [battery service](../src/bin/pmic.rs) consumes permission before each request and returns it only after successful completion, readback of idle state and validation of received bytes. Unsupported controller state, timeout, incomplete data or a driver restart makes telemetry unavailable until the next boot. The emulator's fixed replies never contain `0xff`, so the test can use this byte to detect missing data. A physical register may legitimately contain that value. The driver sends a register pointer to the simulated PMIC and never sends a charger configuration value.

## Reproduce

From the project root with the [macOS build tools](../qemu/README.md) and AO5 emulator, the following tests use synthetic inputs. The PMIC test compiles the actual Rust transaction code against a host model of volatile register and buffer accesses.

```sh
python3 -m unittest -v qemu.test_dma_trial qemu.test_pmic_ownership qemu.test_cross_display.Scanout qemu.test_pmic_trial.Evidence
```

With the saved AO5 device tree, the standard rehearsal also runs the [DMA trial](../qemu/dma_trial.py). Its separate diagnostic build accepts a test selector in disposable simulator RAM. A clean control must read, enter standby, resume and exit. Ten incorrect mappings cover cached or aliased display and touch buffers, incorrect permissions, unintended telemetry access, missing stack guard, incorrect input-state memory type, reader access to input pages and panel write access to reader frames. Each must publish kernel fault 8 with an empty serial transcript and only GIC setup in the modeled MMIO trace. The ordinary reader contains no selector.

```sh
python3 -m qemu.dma_trial
python3 -m qemu.readiness --bellatrix-qemu /path/to/qemu-system-aarch64
```

See `diskless.dma`, `independent_display` and `pmic_trial` in the [saved results](zero-readiness.json). The independent comparison checks every staged byte against the original frame, both controllers' programmed source addresses and the resulting panel pixels. The battery trace checks the order of the DMA and I²C events, including 18 starts, 18 stops and 24 incoming bytes. These tests measure simulated transfers. They cannot establish cache behavior on silicon, real display power sequencing, net battery charging or recovery from a failed physical boot.
