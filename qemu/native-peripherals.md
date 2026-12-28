# AO5 hardware preflight

**Keep the reader, demo, ROM and virtual disk in QEMU.** No hardware
handoff or restore was tested. In particular, stock Linux mounts
`mmcblk0p2` for the panel waveform. The [emulator disk](book_image.py)
uses MBR partition 2 for the Zero boot container. The [physical partition inventory](ao5-emmc.csv) shows that the
virtual boot container would intersect stock p8. Neither the partition numbers nor the virtual
disk geometry identify safe write locations on the Kindle.

## Evidence

Line numbers below refer to the saved boot log
`../pw7-diagnostics/dmesg.txt` and decompiled tree
`../pw7-diagnostics/live/hardware.dts`, relative to the project root. Driver paths
are within `target/firmware/gpl/linux-5.15.tar.gz` from the 5.20.3 source
package. The device reports 5.20.3.0.2. Source similarity alone cannot
identify the exact running build. See the [live map](ao5-live.csv) for
the emulated register ranges.

| Area | Observations and remaining uncertainty |
|---|---|
| Watchdog | Tree lines 395–401 identify TOPRGU at 0x10007000 with `registered-in-atf` set. Log lines 461–464, 954 and 1011 show Linux running a 31 s watchdog and servicing it roughly every 15.5 s. In `drivers/watchdog/mtk_wdt.c` lines 96–108 and 425–445 the initial behavior depends on existing state and kernel configuration. The log does not establish ownership or time remaining at firmware handoff. QEMU omits this controller. |
| Storage | Tree lines 1848–1872 describe `falcon_blk`, two register windows, supplies and clocks. Log lines 496–507 show the Falcon driver and ten partitions. Lines 773–776 show the waveform mount and selection. See `drivers/falcon/block.c` lines 2224–2242 and `arch/arm/mach-mediatek/falcon_storage_plat.c` from line 136. Zero's [PIO driver](../src/bin/msdc_pio.rs) resets the controller and reinitializes the card even for reads. The emulator enforces a read-only command subset in [its controller](hw/sd/amaro-msdc.c). This protection exists only in QEMU. |
| Display power | Tree lines 1116–1145 and 1337–1342 link the FITI FP9937 display PMIC to BD71828 LDO4 via the supply phandle. Log lines 377–398 and 758–761 identify both chips. The available `drivers/misc/mediatek/pmic/fiti_high/fiti_core.c` identifies FP9935 at line 1428. Its calibration handling at lines 936–944 cannot establish the correct FP9937 programming. The local amaro32 model omits those power buses. The separate Bellatrix4 battery model supports [limited telemetry](../docs/pmic-evidence.md) including a [fixed battery temperature](../docs/thermal.md). |
| Display DMA | Tree lines 1919–1942 describe two HWTCON windows, clocks, mailboxes and IOMMU paths. Log lines 138–139 and 253–255 show translated DMA policy and group assignment. `drivers/misc/mediatek/hwtcon_v2/hwtcon_core.c` lines 1660–1705 check panel power and line 1342 defines temperature handling. The [emulator driver](../src/bin/hwtcon.rs) uses [non-cacheable staging](../docs/dma.md) and offers a [translated simulator mode](../docs/iova.md). Both modes assume powered hardware. A matching frame hash cannot validate bus addresses or panel timing. |
| Touch | Tree lines 1443–1458 describe power, reset and interrupt pins. Log lines 855–860 identify FocalTech 0x5452. [Touch input](touch.md) uses a private non-cacheable transfer page and assumes an initialized sensor and identity DMA. [The reader](../src/bin/micro.rs) probes before rendering and can continue on UART after identification fails in QEMU. A physical fallback console is unverified. |

## Checks before a RAM trial

- [ ] Establish a supported temporary boot method and an independent way
  to restore stock operation if Zero never reaches its first instruction.
  Confirm a diagnostic output channel that works before display startup.
- [x] Verify a [single-use boot request and independent virtual reset](../docs/boot-once.md) with the CPU asleep, busy and reading a book. Compare the saved [watchdog resources and Linux timing](../docs/watchdog-map.md).
- [ ] Confirm watchdog ownership, initial deadline and reset destination
  from evidence specific to this board. Exercise expiry and clean reboot
  in simulation. A reset must return to the known stock installation.
- [x] Audit the [separate minimal diagnostic](../docs/entry-audit.md) in QEMU.
  The successful, rejected, faulting and stalled cases recorded no modeled
  MMIO. Only the tracing control read UART. This check excludes the reader.
- [x] Exercise a stalled virtual CPU and bounded restarts under an
  [external Mac supervisor](../docs/watchdog.md). Physical watchdog
  ownership, deadlines and reset destination remain open above.

- [x] Test a [returning diagnostic](../docs/return-trial.md) at two independently linked addresses in a diskless VM. Verify the synthetic caller can decline a bad tree and continue into the reader after a clean check. Physical return to stock remains open.

## Checks before enabling the reader or considering persistence

- [x] Resolve the [display providers](../docs/display-map.md) in the saved AO5 tree and exercise [lost completion signals](../docs/panel-recovery.md) in the emulator. These checks leave physical panel operation unverified.

- [x] Validate the saved [touch routing](touch.md#hardware-evidence-and-wake) and test startup, in-flight and standby touch failures on the diskless simulator. Real GPIO and supply control remain unverified.

- [x] Capture the ten Linux-visible partition boundaries and compare them
  to the virtual disk. See [storage](storage.md).
- [x] Check [user-area receipts and a synthetic PW7-sized GPT](../docs/user-area.md) offline. Verify the ARM32 inspector stays inside the 67 table sectors and the normal reader and ROM decline the card.
- [ ] Verify partition contents and recoverability from verified backups. Include the waveform
  volume and calibration data. Establish a supported storage interface
  and controller ownership before attempting even read-only media access.
- [x] Check the [FP9937 power route and boot log](../docs/panel-power.md) and reject stale display writebacks before staging in Bellatrix. The recorded timing changed during probe.
- [ ] Obtain matching FP9937 and panel documentation. Validate supply
  ordering, temperature and calibration selection, waveform compatibility,
  power-good timeout and shutdown behavior before driving the panel.
- [x] Check [CPU mappings and DMA staging](../docs/dma.md) for panel, touch and virtual battery telemetry. Exercise bad translations and compare the programmed DMA addresses and displayed pixels across two emulators.
- [ ] Validate buffer ownership, DMA translation, cache maintenance,
  interrupt completion and error handling for display and touch. Test
  each peripheral independently with bounded waits.
- [ ] Demonstrate repeatable temporary boots, clean stock returns and
  independent recovery on the exact model before any persistent change.
