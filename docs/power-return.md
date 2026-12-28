# Standby and recovery with a virtual charger

**Zero restored the exact book screen after all 20 simulated cover closures.** The bookmarked page, the interrupted-save warning and the progress file survived the same recovery sequence as the [trial without a charger](save-return.md). The [recorded run](power-return.json) used a private Bellatrix4 emulator on the Mac.

**[Do not flash this image](readiness.md).** The emulator supplied the charger states and cover events. Physical charging, battery capacity, suspend current, wake signals and recovery on the PW7 remain unverified.

## What the reader shows

A connected cable and active charging are separate signals. The bolt appears only when the charger reports charging and the battery sensor is valid. The power chip model supplies no verified state of charge. Zero therefore draws a dash in the percentage field, even when the charger reports full. Voltage alone cannot settle the percentage.

| Unplugged | Connected and discharging | Charging |
| --- | --- | --- |
| ![No external input](room/power-unplugged.png) | ![Connected with no bolt](room/power-connected.png) | ![Active charging with a bolt](room/power-charging.png) |

| Full | Charger temperature alert | Battery sensor open |
| --- | --- | --- |
| ![Charger reports full](room/power-full.png) | ![Temperature warning](room/power-alert.png) | ![Temperature unavailable and bolt suppressed](room/power-sensor.png) |

These are six unedited emulator screenshots. The model supplied 4,000 mV and 25.0 °C for the five readings with a valid battery sensor. For the last input it reported charging and a disconnected sensor together. Zero suppressed voltage, temperature and the bolt. The charger temperature alert is a separate status from the battery temperature reading.

## What survived

| Launch | Cover cycles | Display transfers | Last confirmed generation | Restart |
| --- | ---: | ---: | ---: | --- |
| Bookmark page 2 | 7 | 18 | 3 | Watchdog after a deliberate freeze |
| Interrupt the page 3 save after 64 bytes | 3 | 10 | 3 | Watchdog after a deliberate freeze |
| Reopen page 2 and replace the damaged record | 3 | 13 | 5 | Confirmed by the reader |
| Reopen page 2 without saving again | 7 | 19 | 5 | Confirmed by the reader |

Each cycle selected a sensor state **before** closing the cover. The [test](../qemu/power_return.py) checked the standby display, sent a page turn while closed and verified the original screen on reopening. During active charging it also waited for at least two input-loop heartbeats with the cover closed. This exercises a quiet reader with periodic wakeups. The [later standby trial](standby-return.md) changes power while the cover stays closed using an updated reader and the 4 MiB boot area model. Neither run measures deep sleep.

All four independent launches reached the same archived 5.20.3 Linux mounts as the [stock control](stock-geometry.md), including its reservation and waveform warnings. The reader used a separate 33,280-byte journal and made no traced accesses to the stock card. After reset, Linux wrote only to partition 10 in the disposable overlay. The base disk retained its checksum. These checks stop before Kindle Home. The physical device reports 5.20.3.0.2.

## How the checks work

- The optional `sim-live-power` profile adds read-only [power telemetry](pmic-evidence.md) to the reader with the [watchdog](live-watch.md) and journal. The reader and the separate test build that can freeze each rejected 13 altered device trees before device access. One tree reserved the telemetry buffer page.
- The [private emulator extension](../qemu/zero-power.inc) offers six fixed inputs through the host monitor. The reader sees the usual I²C registers. The host restores the disconnected state before returning to stock.
- The [trace check](../qemu/power_trace.py) follows the touch and power transfers separately. Each sample selects six registers on the primary power chip and receives eight bytes. Register selection sends the address only. The 20 cycles returned 160 bytes across 120 register reads with zero PMIC data writes. DMA used the separate page at `0x47a02000`.
- The [release tests](../tests/test_release_evidence.py) check screenshot checksums, the sensor histories, the stock mounts and the chain of saved progress against the earlier run. The frame hashes in the report describe the reader's grayscale pixels. The screenshot checksums describe PNG files.

## Repeat the trial offline

From the project directory use the populated local QEMU 11.0.2 source tree and private inputs described in the [startup trial](boot-watch.md#replay-offline). Allow at least 3 GiB of free space after building the emulator. Choose a new directory for the optional screenshots. The source archive excludes the private inputs.

```sh
set -e
ZERO_POWER_QEMU="$(python3 -m qemu.build_power --source "$(cat target/ao5-lab/build-dir)/src")"
export ZERO_POWER_QEMU
python3 -m qemu.power_return --qemu "$ZERO_POWER_QEMU" \
  --screens target/power-screens > target/power-report.json
```

The following checks use the published results and synthetic traces. They need no Kindle connection or firmware.

```sh
python3 tests/test_release_evidence.py -v
python3 -m unittest -v qemu.test_power_return qemu.test_power_trace
```
