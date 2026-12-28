# PW7 power evidence from stock Linux

The saved AO5 captures show external power detection, battery charging and two touch-controller sleep cycles. They leave whole-system suspend, the source of a system wake and energy use during sleep unverified. This review used existing files on the Mac only. Zero's [simulator standby](power.md) is a separate software behavior.

## Which supply to read

The saved profile contains six snapshots from `/sys/class/power_supply`. All six report **Discharging**. Use the supply name as well as the property name.

| Supply | Observed fields | Interpretation |
| --- | --- | --- |
| `bd71827_bat` | `type=Battery`, `capacity=99`, `status=Discharging`, `current_now`, `current_avg`, `voltage_now`, `temp` | The state-of-charge and current source. All six instantaneous currents are negative. |
| `bd71827_ac` | `type=Mains`, `voltage_now` from 30000 to 155000 in the raw readings | Candidate for external power detection. The sampling script omitted `online`, so availability and meaning on this device remain unverified. |
| `battery_info` | `type=Battery`, `capacity=1900` | Matches the 1900 mAh pack size reported by the stock driver. Never use this value as a percentage. |

The [74 interaction samples](pw7-readings.csv) also all have negative instantaneous current. The [analysis](../stock/arm32/measure.py) uses µA and µV to estimate whole-device discharge power. Those captures cover brief interactions while awake. They cannot establish sleep current or charging power.

The kernel log separately records the MAX20342 charger detector and the charger service switching from offline to online. At 113.13 seconds the gauge reported raw current −113220. At 135.11 seconds the charger came online. At 143.85 seconds the gauge reported +331668, and the reported battery level later rose from 98% to 99%. This is consistent with net charging. Later, at 1741.28 seconds, the gauge reported 100% and −999 before the next offline event. **External power and net battery charge are separate states.** A charger limit in the log is also distinct from measured battery current.

The live tree declares `maxim,max20342`, `rohm,bd71828`, USB VBUS detection and a charger policy with temperature and timer properties. The PMIC appears as BD71828 in the tree and as `bd71827-power` in the power-driver log. The stock driver's decisions cannot be reconstructed from the tree alone.

The [offline summary tool](../stock/arm32/power_evidence.py) groups gauge readings by the last reported charger state. Running `python3 stock/arm32/power_evidence.py ../pw7-diagnostics/dmesg.txt` from the project root found 65 readings in the first online interval, with 22 positive currents and a reported charge change from 98% to 100%. The gauge reached 100% while still connected. The varying current near full charge makes a single sign check unreliable.

## What slept and what came back

| Saved observation | What it supports |
| --- | --- |
| The tree flags the BD71828 PMIC and `pogo-dock-v2` as `wakeup-source`. It describes an `eink_hall` sensor, and Linux reports a power key, lid driver and RTC. | Candidate wake paths. A property or driver registration does not show which event woke the system. |
| The tree lists CPU, cluster and deep idle states. Linux also logs USB controller suspend and resume around charger changes. | CPU idle capability and peripheral transitions. The log contains no matching system suspend entry and exit with a recorded wake reason. |
| At 831.64 seconds FocalTech logged a lock and touchscreen sleep. At 1765.31 seconds the PMIC reported `POWERON_SHORT`, immediately followed by touch unlock. The touchscreen reported ready at 1765.60 seconds. | The power key is a strong candidate for this unlock. Watchdog and gauge messages continue during the locked interval. The interval cannot be counted as time in system suspend. |
| A second lock and touchscreen sleep at 3249.27 seconds preceded a charger reconnect and USB resume near 3359.14 seconds. Touch unlocked at 3359.87 and reported ready at 3360.16 seconds. | The timing suggests a connection-related unlock. No causal wake reason was recorded. Neither sequence establishes tap-to-wake. |

## Validation still missing

- **External power** requires paired online, battery status and current observations while disconnected, charging and full. Leave an unavailable property unknown. A USB data connection alone cannot identify net charging.
- **System sleep** requires a recorded sleep mode, suspend/resume evidence and a matching wake reason for each proposed source, including the power key, cover, USB, timer and touch. A screen lock alone is insufficient.
- **Energy and reliability** require matched awake and sleeping intervals, an independent energy reference or validated gauge deltas, and repeated checks of display, touch and reading-position recovery. A polling loop may itself prevent sleep.

## Evidence locations

The private captures stay outside the source distribution. The supply observations come from `target/zero-profile/profile.sh` and `report.txt`, with separate readings in `target/zero-passive` and `target/zero-quick`. The saved `pw7-diagnostics/dmesg.txt` contains the supply and current transitions at lines 826, 1129, 1189–1192, 1301, 1387, 1627 and 1836. Touch and unlock events appear at lines 1483–1484, 1629–1633, 2775–2776 and 2850–2890. The saved `pw7-diagnostics/live/hardware.dts` describes the detector and PMIC at lines 1150–1161 and 1213–1231, touch at 1443–1459, charging at 2277–2317, idle states at 2509–2540, VBUS at 2703–2709, the Hall sensor at 2809–2816 and dock at 3509–3532.
