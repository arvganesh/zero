# Battery temperature in the AO5 simulator

**Bellatrix4 supplies a fixed 25.0 °C battery sample.** It measures neither ambient nor panel temperature. The model omits heating, cooling and battery depletion. See [PMIC telemetry evidence](pmic-evidence.md) for the virtual cable test.

## Reading the virtual BD71828

Each I²C1 read at `0x4b` sends only a register pointer before the repeated START.

| Register | Interpretation |
| --- | --- |
| `BAT_TEMP` at `0x6c` | The low three bits equal `7` for an open thermistor. Bellatrix returns zero as a status code. |
| `VM_BTMP` at `0xa1–0xa2` | Big-endian battery ADC word. Linux masks the high byte with `0x0f`. For the supported range, integer division of `(2_000_000 − 625 × raw) / 1000` gives tenths of a degree Celsius. Bytes `0x0a 0xf0` yield 2800 counts and 250 tenths. |
| `VM_VF` at `0xa3–0xa4` | Separate PMIC die sensor. Bellatrix supplies no calibrated reading for it. |

Treat failed or partial transfers, incomplete detection, an open thermistor, unexpected high ADC bits and counts outside 1–3200 as **unavailable**. Linux logs counts above 3200 but can still return a number. Negative temperatures remain unverified. The Linux helper uses `−255` for errors. The simulator driver rejects `0xff` fill bytes to catch partial transfers, potentially hiding a legitimate low byte.

## What the archived Linux driver reports

The archived Kindle driver reports a critical event at or below 3400 mV. At 3401–3500 mV it schedules a check after two seconds. The worker skips checks on external power and reports low battery after four qualifying checks. These notifications establish no safe operating or shutdown limits for Zero.

The driver reads average battery voltage at `0x8c–0x8d` using a high-byte mask of `0x1f`. The header says `0x0f`. All 124 saved gauge readings exceeded 4095 mV, so dropping bit 12 could make a high reading appear critically low. The saved [stock observations](pw7-power.md) lack simultaneous raw ADC bytes.

## Source scope

The four files below matched byte for byte across Linux 5.15 archives for `5.20.3_4977900081`, `5.20.3_4977980081` and `5.20.3.0.1_4996000002`. The [reported installed version](hardware.md) is `5.20.3.0.2`. Physical calibration and the installed driver remain unverified.

- `drivers/power/supply/bd71827-power.c` lines 51–61, 98–101, 660–671, 713–729, 891–925, 1975–1983, 2631–2666, 2841–2848, 3898–3921 and 4019–4032. The shared driver selects a different, single-byte conversion for BD71827.
- `include/linux/mfd/rohm-bd71828.h` lines 198–213 and 253–258, and `include/linux/mfd/rohm-bd71827.h` lines 157 and 188.
- `drivers/mfd/rohm-bd71828.c` lines 628–652 distinguish die temperature.

Bellatrix4 defines and initializes the sample in `hw/i2c/bd71828.c` lines 36, 50, 68 and 313–346.
