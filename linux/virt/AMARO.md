# Zero on the Paperwhite AO5 Linux interfaces

**Status** · The ARM32 reader builds and the Linux interface tests run in a diskless QEMU guest. There has been no physical trial of this code. The build assumes a running Linux system with the matching vendor drivers, calibration, waveform and permissions. It supplies no boot image for a Kindle.

## Hardware profile

The saved live device tree and boot log in the sibling pw7-diagnostics directory narrow the target beyond the list of controllers in the GPL configuration. The live model is `MT8113 Bellatrix device for AO5` with `mediatek,mt8110` compatibility. See the [bring-up notes](../../docs/linux-bringup.md), [touch evidence](../../qemu/touch.md) and [PMIC evidence](../../docs/pmic-evidence.md).

| Component | What the reader uses | What still needs confirmation |
|---|---|---|
| [Display](amaro/display.rs) | hwtcon_v2 fbdev, 1272 × 1696 Y8, rotation 0, non-inverted grayscale. Validates identity, offsets, virtual resolution, stride and mapped length. | Actual fbdev mode and availability, exclusive access, waveform, temperature, visible completion, ghosting and latency. |
| [Touch](amaro/input.rs) | fts_ts type-B evdev. The log identifies FocalTech 0x5452 with two contacts. Reads live axis limits and slot state. Accepts one tap on release, rejects drags over 48 pixels and multiple contacts. Resynchronizes on SYN_DROPPED. | Actual corner mapping, panel orientation, event delivery and wake behavior. Virtual Kindle input mirrors are ignored. |
| [Cover](amaro/hall.rs) | The GPL eink_hall driver undefines HALL_INPUT_EVENT. Listen to kernel HALLSENSOR notifications for that device, then read hall_detect. Check the device path and sender, since the PMIC has a second Hall driver. | Availability of the platform device, notification permissions and physical wake IRQ. |
| [Power](amaro/power.rs) | bd71828-pwrkey, bd71827_bat, fp9967-bl0 and fp9967-bl1. Read the battery at sleep entry. Save, zero and restore both 11-bit light channels, including on rejected suspend. | Real sysfs names, wake permissions, restore behavior and power draw. The kernel retains control of rail sequencing, charging, thermal limits and battery protection. |

The [reader](reader.rs) caches three grayscale surfaces. It compares each new page to the last image in RAM and writes only an outward-aligned rectangle to the mapped buffer. The first image, transitions through Home and every eighth consecutive page update use full GC16. Intervening changes use partial GL16. This cadence is a provisional tuning choice. Unchanged pages avoid unnecessary partial submissions. Only one marker may be outstanding. The reader waits for completion before reusing pixels or considering sleep.

The GPL ABI comes from `include/linux/hwtcon_ioctl_cmd.h`. The driver can silently ignore updates while blanked. In `drivers/misc/mediatek/hwtcon_v2/hwtcon_core.c`, a marker wait can also log a five-second timeout and return zero. The reader stops on an ioctl failure or a returned wait lasting at least five seconds. This elapsed-time check cannot interrupt a stuck driver or prove an optical refresh.

## Reproduce the offline checks

Complete the [normal build](README.md) first to generate BusyBox, shelf.bin and shelf.gray. From the InkLab root run

```sh
linux/virt/build.sh fixture
target/gpl-virt/venv/bin/python linux/virt/amaro_check.py --build --default
```

Omit `--default` to skip the two-minute real-time check. The short suite still includes ten sleep cycles. The test kernel in `target/gpl-virt/fixture-out` includes a [test-only device](amaro_fixture.c) compiled against the vendor header. It enables kernel netlink events without a network adapter. The normal virt and vendor builds omit this device.

The [test runner](amaro_check.py) builds two static ARMv7 executables under `target/gpl-virt`.

- **zero-amaro** is the physical userspace build. It refuses the QEMU virt board. With no arguments or `--probe` on a matching board it only queries capabilities. Probe output includes display metadata, input names and ranges, Hall path, wake settings, lights and battery status. Review each result separately. A completed probe alone does not mean that every power feature is available.
- **zero-fixture** is restricted to QEMU. It uses the same framebuffer, touch, Hall and power code with test paths. A virtual panel checks marker order, update regions and untouched padding on a 1280-byte stride. Only completed regions reach the panel readback. The test compares that readback with the reader and mirrors it to VirtIO for independent QMP screenshot checks against shelf.gray. The extra readback and mirror are absent from zero-amaro. Fixture submission times include both, so they cannot predict physical page-turn latency.

QMP taps feed the Linux multitouch input core. Keyboard events inject a power key or kernel cover notifications. The Linux suspend-to-idle transitions are real guest transitions, with VirtIO providing the wake IRQ. Brightness and battery attributes use temporary files. No real panel, PMIC, physical wake circuit or battery discharge is modeled by this test. Serial logs and screenshots use the amaro prefix in `target/gpl-virt`.

## Before a physical trial

1. Start with discovery only in an authorized Linux environment. Confirm the board, active input nodes, screen mode, light ranges and wake paths. Confirm the panel is unblanked and the original driver has the exact unit's working waveform and calibration. Establish independent process control and exclusive access to the display, input and frontlight before any active test.
2. The explicit `--read SHELF` mode uses the prepared three-book shelf and keeps progress in RAM. It enters light-only standby after 120 idle seconds, a cover close or a power key. Confirm first image, touch at both edges, repeated turns, full refresh, cover and brightness restoration. Do not run it alongside another display or power manager.
3. Reserve `--read-suspend SHELF` for a later test with independently verified recovery and wake sources. It allows Linux freeze only when both the power key and Hall wake settings are enabled, freeze is available and battery telemetry indicates discharging with valid nonzero capacity. Otherwise it uses light-only standby. Physical touch wake is unverified. The reader makes no changes to wake configuration, clock limits or regulators.
4. For the stock comparison use matching brightness, warmth, radio state, books and temperature. Measure current during reading and closed-cover idle, then median and 95th-percentile touch-to-visible-turn latency including periodic full refreshes. Keep the stock comparison open until those measurements exist.

## Local results

The ARM guest passed 44 tap transitions and 17 distinct pixel comparisons. All 45 updates including the opening screen passed panel readback. There were 34 partial updates. Ten accelerated sleep cycles covered idle, key, lid open, closed-cover input suppression and restoration of two unequal light levels. A separate default run entered suspend after 120.03 seconds and the first wake tap advanced one page. The guest also handled a marker error, charging, disabled wake and a refused state write. The physical binary rejected the virtual board before opening its framebuffer.

The existing Amaro and Bellatrix4 tests provide separate checks of the peripheral models. The light trial verified 27 RGB frames over two cold boots. The battery trial restored the page three times with external power toggled. The standalone [GPIO lid trial](../../docs/cover.md) passed on repeat, with a timing discrepancy on the first compatible run. Its recent-open delay measured 2.995408 seconds against a 3-second minimum, then 3.009032 seconds. Both runs recorded six Hall interrupts, four touch reports and no storage activity. Keep this timing check open. The Linux reader relies on the kernel's debounced Hall state and does not run that standalone debounce implementation.
