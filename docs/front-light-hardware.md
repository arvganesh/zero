# AO5 front light evidence

The saved AO5 device tree and Linux boot log agree on an FP9967 with two
registered channels. Zero still needs a native driver and physical validation.

| Tree child | Linux registration | Tree color | Role in archived Linux source |
| --- | --- | --- | --- |
| `bl@0` | `fp9967-bl0` | 1 | Amber |
| `bl@1` | `fp9967-bl1` | 0 | White |

Both children have `enable = 1` and `mapmode = 1`. Their order matters.
The archived Linux 5.15 driver in `drivers/video/backlight/fp996x_bl.c`
reads children in order (lines 739–781) and passes the color to the front
light subsystem (579–601). The enum in `include/linux/frontlight.h` (39–42)
defines the roles. This interpretation uses the 5.20.3_4977900081 source
archive. Exact source equivalence to the installed firmware is unverified.

## Routing and sleep

* I²C0 uses pins 64 and 65 at 400 kHz in the captured configuration.
  The controller starts at `0x11007000`, DMA at `0x11000080`. Its interrupt
  is SPI 23 (GIC ID 55). Both pin states reference the same bus profile.
* The FP9967 at address `0x26` has active-high enable on GPIO 0 and an
  active-low fault input on GPIO 29 with a falling-edge interrupt. Linux
  assigned the fault IRQ number 63 during this boot. That number is local
  to Linux and can vary across boots.
* The default profile sets adjustment pins 44 and 45 low. The sleep profile
  requests pulled-down inputs on 0, 44 and 45. GPIO 29 remains an input
  with bias disabled in both profiles. These are declared states. The log
  does not establish that suspend or resume selected them successfully.
* The OPT3001 ambient sensor node at `0x44` is disabled. Its physical
  presence and automatic brightness support remain unknown.

## Offline check

From the project root, run `python3 -m unittest -v qemu.test_light_map`
with `dtc` installed. The [tests](../qemu/test_light_map.py) use synthetic
fixtures and compare the private capture when both files are available.

[light_map.validate(tree, log)](../qemu/light_map.py) accepts DTB and dmesg
bytes. It requires the captured routing, successful GPIO lookups and both
registrations in sequence. Changed or missing evidence raises `ValueError`.
The result exposes only fixed fields and keeps `hardware_ready` false.
Bus ownership, current limits, calibration, fault response, actual light
output and sleep current still need independent verification.
