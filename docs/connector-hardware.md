# AO5 USB connector evidence

The saved stock Linux log contains **seven charging downstream port (CDP)
connections**, each followed by gadget pull-ups, USB reset activity and a cable
removal. It also records six moisture checks before the first connection. There
is no captured dedicated charger or wet connector test. Zero has no verified
connector driver on this board.

## Wiring and ownership

The [connector check](../qemu/connector_map.py) extends the
[MTU3 and PHY check](usb-device.md). The saved tree places the MAX20342 on
I²C0 at 7-bit address `0x35`, on the 400 kHz bus shared with the
[front light](front-light-hardware.md). Linux detected revision 1 and resolved
all three GPIO properties.

| Signal | AO5 tree | What still needs checking |
| --- | --- | --- |
| `chg_det_int` | GPIO 43, active low, input with bias disabled | The enabled keypad also lists pin 43 in its default column group, function 1. Live mux ownership remains unknown. |
| `chg_det_ceb` | GPIO 16, active low | The extcon driver uses this same line as VBUS. Its ID input is absent. Two software consumers of this signal provide only one observation. |
| `sbu_mos_en` | GPIO 17, active high | The archived driver uses this control during moisture checks. Actual switching and protection remain unverified. |

The archived MAX20342 driver requests a low-level, one-shot interrupt for
`chg_det_int`. It leaves `chg_det_ceb` to extcon. An old comment mentions
GPIO 31, but the captured AO5 tree assigns GPIO 16 to both consumers.

## Reading a connection

* **Data-capable port.** The archived driver treats SDP and CDP as candidates
  for a USB data connection. The capture contains CDP only. The charger service
  reports a 3000 mA limit during those connections. Use the
  [battery gauge](pw7-power.md) to assess net charging. Pull-ups and resets
  alone cannot confirm enumeration, MTP availability or a completed transfer.
* **Power only.** The archived driver handles dedicated charging ports (DCP)
  separately from SDP and CDP. External power alone gives Zero insufficient
  evidence to offer a file-transfer session.
* **Moisture.** Linux logged six manual checks with a combined finite/open
  result and a scheduled recheck. That result cannot certify a dry connector.
  The archived driver has a separate wet state. Wet or unknown evidence should
  keep file transfer unavailable. Charger control and protection still need
  independent validation.
* **Timing.** The extcon driver requests 20 ms GPIO debounce on VBUS and
  falls back to delayed work on error. It watches both edges and resamples on
  resume. The initial detector check (4 s), initial extcon sample (5 s) and
  recurring moisture check (20 s before detection) are separate timers. The
  boot log does not establish effective debounce or which mechanism ran.

## What the virtual reader can check

The [ARM32 cable reader](../src/bin/ao5_connector.rs) checks the I²C0 route
before device initialization. A [negative test](../qemu/connector_admission.py)
changes one field at a time in the saved tree. All 22 changes must return
code 7 without MMIO or changes to the writable image. The test includes
conflicts with a second device on the bus and overlapping controller windows.

Only the input service maps the detector controller in user mode. Its
[fixed request](../src/bin/detector.rs) uses the controller FIFO. It checks
that DMA is idle. It sends a single register pointer for each read, skips
the interrupt latches at `0x01` through `0x06` and never programs the chip.

| First register | Bellatrix4 reply in hex | Interpretation in this build |
| --- | --- | --- |
| `00` | `01` | Supported simulated revision |
| `07` | `01 00 15 20 82` | Standard downstream port |
| `07` | `02 00 00 00 80` | Disconnected |

These exact byte strings come from the local Bellatrix4 model in
`hw/i2c/max20342.c`. A different reply or a controller fault retires
the service until restart. A [host fixture](../qemu/detector_ownership.rs)
checks register widths, transfer lengths, polling bounds and retirement.
The [cable trial](usb-cable.md) also checks separate virtual PMIC and detector
inputs. Its moisture state comes from the simulator menu. The guest has no
live moisture measurement, CDP confirmation, hardware interrupt handling
or verified ownership of the physical bus.

## Reproduce offline

Run `python3 -m unittest -v qemu.test_connector_map` with `dtc` installed.
The [tests](../qemu/test_connector_map.py) construct synthetic input and check
the saved evidence when both private files are available. The validator matches
one recorded boot sequence, including the charger service, cable transitions
and moisture worker ordering. A different boot may fail this comparison.
The report contains fixed fields, omits raw lines and timestamps and always
keeps `hardware_ready` false. Neither matching the capture nor passing a
simulator test establishes physical behavior.

Source interpretation uses the local 5.20.3.0.1 Linux archive
`target/pw-4996000002-kernel.source`. The reported device version is
5.20.3.0.2. Relevant paths in the archive are
`drivers/power/supply/max20342_charger_detector.c` (406–458, 687–751,
766–948, 977–994, 1437–1493, 1563–1624 and 2437–2476) and
`drivers/extcon/extcon-usb-gpio.c` (23, 70–119, 166–219 and 289–307).
