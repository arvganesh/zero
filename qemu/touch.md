# Touch input on the AO5 ARM32 machine

Run `python3 amaro.py reader`. In the QEMU window, click the right half
to advance and the left half to go back. A leftward drag advances and a
rightward drag goes back. The sample waits for release before turning.
The reader classifies taps as displacement of at most 48 coordinate units
on each axis. Horizontal swipes require at least 128 units of horizontal
travel and more horizontal than vertical movement. These thresholds are
reader policy.

## Delayed touch at startup

The r16 PW7 boot recorded the init wrapper at 0.504072 s, FocalTech
input registration at 7.687201 s, ID verification at 7.963420 s, IRQ
registration at 7.963583 s and the first `TP Ready` at 7.972083 s.
Further readiness messages continued through 8.374415 s. These are
stock Linux driver milestones from one boot. They don't establish when
the hardware first accepts a tap or how quickly another OS could use it.

Use `-global amaro-touch.input-delay-ms=8000` to exercise a five-second
menu that may receive no touch. Time starts at each virtual machine reset.
The model discards early button edges, including an entire early tap,
and ignores a release for an early press. It retains pointer coordinates
and accepts a fresh press at the deadline. I²C ID reads, UART, and
display timing are unchanged. The default delay is zero.

Run both headless tests from the project root with the separate local
macOS build. No DTB or guest image is needed. The second test covers
the exact boundary, held input and reset.

```sh
(cd qemu/delayed-input && QTEST_QEMU_BINARY=./qemu-system-aarch64 \
  ./inklab-epd-test -p /aarch64/inklab-epd/amaro32-touch \
  -p /aarch64/inklab-epd/amaro32-touch-delay)
```

The interactive demo requires the [reader prerequisites](README.md),
including a separate saved AO5 hardware DTB. Set `AO5_DTB` to its path.

```sh
AMARO_QEMU="$PWD/qemu/delayed-input/reader-qemu" \
  python3 amaro.py reader --demo --dtb "${AO5_DTB:?Set AO5_DTB first}"
```

The wrapper defaults to 8000 ms. Set `ZERO_TOUCH_DELAY_MS=8400` to try a
later boundary or `ZERO_TOUCH_DELAY_MS=0` for a control. For a fresh
[QEMU build](README.md#rebuild-qemu), point `ZERO_QEMU_BINARY` at the
new executable.

## Evidence and scope

The live tree contains both Parade and FocalTech nodes. The captured
Linux boot log identifies the active controller as FocalTech 0x5452
on I²C bus 2, device 0x38. It reports two possible contacts. The
[ARM32 guest](../src/bin/touch.rs) and [QEMU model](hw/input/amaro-touch.c)
implement one contact on slot zero in the default FocalTech format.

| Resource | Observed configuration | Emulation |
|---|---|---|
| Touch controller | /i2c@1001e000/focaltech@38, coordinates 0..1272 × 0..1696 | ID reads at 0xa3 and 0x9f, 21-byte read at 0x01 |
| Interrupt | GPIO 15, falling edge, EINT base 0x1000b000 | EINT15 status, polarity, edge, domain, mask, acknowledge and SPI 86 (GIC INTID 118) |
| I²C2 | MediaTek MT8512 v1 register layout, 0x1001e000, 400 kHz | Combined write and repeated-start read, completion or error, SPI 117 (GIC INTID 149) |
| APDMA | 0x11000180 | One register byte out and one or 21 bytes in, identity DMA into a non-cacheable page |
| Reset | GPIO 20 | Controller starts ready |

The Linux IRQ number 49 in the boot log is assigned by Linux. The model
routes EINT through its parent GIC interrupt from the device tree.

The reference is the local GPL kernel archive under
`target/firmware/gpl/linux-5.15.tar.gz`. Relevant paths within it are
`drivers/i2c/busses/i2c-mt65xx.c` (v1 offsets, mt8512_compat and WRRD),
`drivers/pinctrl/mediatek/mtk-eint.c` (generic registers),
`drivers/pinctrl/mediatek/pinctrl-mtk-mt8113.h` (GPIO 15) and
`drivers/input/touchscreen/focaltech/` (focaltech_common.h, focaltech_core.h,
focaltech_core.c and focaltech_i2c.c). The FocalTech driver supports
several report formats. The exact wire bytes have not been captured from
this Kindle.

## Report formats

The [shared decoder](../src/touch_report.rs) reads the event type from the upper half of byte 1. The default format uses offsets 2–5, with a contact count of one for down or motion and zero on release. Protocol v2 uses offsets 4–7 for slot zero and an event count of one even on release. The fractional low nibbles in byte 8 fall away when converting to whole pixels. Unknown types, other slots, invalid counts and out-of-range coordinates cancel the pending gesture.

The local 5.20.3 Linux source describes this in `focaltech_core.c` lines 831–837 and 1048–1097 and `focaltech_core.h` lines 77–89 and 145. The [two-emulator check](../docs/cross-display.md) exercises both reports via QMP taps. Run `cargo test --release --locked --lib --features amaro touch_report` for the pure decoder tests.

## Event path

The host uses QEMU absolute pointer and left-button events. QEMU groups
coordinates and button state at input sync so Cocoa can send button state
first. A 32-entry queue coalesces motion and reserves room for release.
Guest SVC 5 checks the chip ID. SVC 3 waits for UART or EINT and masks
both sources during other controller operations. An EINT wake prompts a
combined DMA read. The input service returns the decoded contact to the reader,
which decides whether to turn a page. The reader cannot program DMA or
read the input registers directly.

The emulation uses immediate I²C completion. It omits electrical timing,
power rails, pin multiplexing, reset sequencing, firmware management,
additional touch formats, concurrent fingers and other I²C peripherals.
The queue is a host convenience. Its depth and behavior are independent
of the physical controller.

## Verification

* `python3 amaro.py check` injects QMP taps and drags, including button-first
  order, and checks page pixels against UART input. The same test runs
  with a visible window using `--cocoa`. Events are injected through QMP.
* `python3 qemu/test_arm32.py -v` also checks rejection of incompatible
  I²C interrupts, touch coordinates and pin routing in temporary DTBs.
* The [qtest suite](tests/qtest/inklab-epd-test.c) checks invalid addresses
  and lengths, DMA crossing a reserved hole, device IDs, endpoint encoding,
  queued press/release and status acknowledgments. See the [build steps](README.md).

## Hardware evidence and wake

The [routing check](touch_map.py) follows the I²C controller, DMA, clock, pin, interrupt and supply references in the saved AO5 device tree. The three candidates on bus 2 are Parade at `0x24`, FocalTech at `0x38` and Ilitek at `0x62`. The Linux boot log identifies which one answered. The static tree alone cannot do that. FocalTech uses GPIO 20 for reset, EINT15 for touch, LDO2 for VDD and LDO6 for the I²C supply. The checker also verifies the active, suspend and release pin groups.

The PMIC declares a wake source. Neither the FocalTech node nor its bus has that declaration in this capture. The reference Linux 5.15 FocalTech configuration sets `FTS_GESTURE_EN` to zero. These observations leave physical wake from full suspend unverified. Zero's simulated standby keeps the input task available.

## Touch failure behavior

A failed ID check, I²C error, two-second completion timeout or incomplete simulated transfer leaves touch offline until a new boot. The reader prints `WARN touch offline` and keeps the UART input path, including the idle timer, standby and wake. The current terminal controls include `r` to open, `n` and `p` to navigate, `z` to sleep and `q` to quit. During standby a key wakes the reader without navigating. This assumes a working simulator UART. No equivalent physical control channel has been demonstrated on the Kindle.

The input driver uses a [dedicated non-cacheable page](../docs/dma.md) with separate transmit and receive buffers at `0x41a01000` and `0x41a01040`, outside the page cleared on a service restart. It checks completion, masks the bus interrupt and disables the DMA channel. An uncertain transfer is never retried. The driver fills the receive buffer with a known byte before submission and checks the last requested byte. Both models supply a known final byte for contact reports. This catches a missing suffix in simulation and cannot establish physical DMA completion or coherency.

A complete but invalid contact cancels the pending gesture. Later valid taps still work. Zero forwards a cancellation to KOReader when it has already sent the press. The bridge calls the input handler's `resetState()` to discard slots and gesture timers without manufacturing a release position.

## Reproduce the faults

The [touch trial](touch_trial.py) uses the diskless reader and the updated local Amaro emulator. Rebuild older QEMU binaries using the [source build steps](README.md#rebuild-qemu). Fault simulation is disabled by default. For example, `-global amaro-touch.fault=nack -global amaro-touch.fault-on=4` fails transfer four once per boot. With a successful two-byte identity check that transfer is the first tap's release. No guest build flag is required.

| Case | Required observation |
| --- | --- |
| Normal operation | Two identity transactions and two contact reports turn one page. |
| Incorrect ID, NACK or missing completion at startup | Home opens. Keyboard input and standby work without another I²C request. |
| NACK, timeout or short DMA on release | The pending tap makes no page turn. Keyboard navigation still works. |
| Invalid slot on release | The next valid tap turns exactly one page. |
| NACK during standby | The cover stays visible. A key wakes the reader on the original page. |

Each case must reach clean shutdown, restore the same page pixels after standby, match the control's two page images, and complete the expected DMA and bus transactions with no modeled MMC access. Run the public fixture tests and optional saved-capture checks from the project root.

```sh
python3 -m unittest -v qemu.test_touch_trial qemu.test_touch_map
python3 -m unittest -v qemu.test_power.PowerTests.test_offline_idle
INKLAB_TEST_KO=1 python3 -m unittest -v qemu.test_power.PowerTests.test_ko_cancel
```

The last two commands need the saved tree. The KOReader check also requires the local guest dependencies. The physical panel, touch wiring, supply ordering, DMA and sleep currents remain untested.
