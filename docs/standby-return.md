# Power changes with the cover closed

Zero detected an unplug **14.86 simulated seconds** after the test disconnected power without sending a notification. The cover stayed closed. When the reader woke, its screen matched the page from before standby, pixel for pixel.

This [run](standby-return.json) tests the ARM32 reader in QEMU. **[Do not flash the image](readiness.md).** The simulator supplied power states and wake events. Physical suspend, charge control, battery life and recovery on the PW7 remain unverified.

The [storage failure trial](save-loss.md) uses the same reader build. It checks that the warning about unsaved changes survives wake and appears on the restart screen.

## What changes on screen

The [six reference screens](power-return.md#what-the-reader-shows) show unplugged, connected while discharging, charging, full, a temperature alert and a disconnected battery sensor. Each matched its earlier grayscale frame. The percentage field shows a dash because these registers provide no verified percentage. The [Mac battery indicator](low-battery.md) uses a separate source.

The [reader](../src/bin/power.rs) in the optional `sim-live-power` build rechecks the [power chip](pmic-evidence.md) when a simulated notification arrives during standby. The notification contains no readings. It cannot turn a page or wake the book. A changed reading redraws the cover while preserving the reading buffer. Four duplicate notifications triggered fresh reads without a redraw.

The reader also checks for missed changes on its existing watchdog wakeups once 15 seconds have elapsed since the last sample. The [test](../qemu/standby_return.py) started timing the silent unplug just after verifying the previous charging screen, slightly after the deadline clock started. The monitor saw 6 heartbeats during the wait. This timing is specific to the emulator.

## What survived

| Launch | Samples | Display transfers | Last saved generation | Result on wake |
| --- | ---: | ---: | ---: | --- |
| Bookmark page 2 | 9 | 13 | 3 | Bookmarked page restored |
| Interrupt the page 3 save after 64 bytes | 5 | 9 | 3 | Unsaved progress warning restored |
| Reopen page 2 and replace the damaged record | 6 | 13 | 5 | Bookmarked page restored |
| Reopen after restart and unplug silently | 10 | 15 | 5 | Bookmarked page restored without another save |

The [trace checker](../qemu/power_trace.py) counted 180 register reads, 240 received bytes and zero power chip data writes. Of 30 samples, four drew the initial cover, 21 updated it after a notification, four were duplicates and one detected the silent unplug. The test also sent a tap, a page key and another close event while the cover was shut.

The reader and the test build with deliberate freezes each rejected 13 altered device trees before peripheral access. Progress used a separate 33,280-byte simulated journal. Its checksums matched the [earlier trial](power-return.md) at each restart. No stock card access by Zero appeared in the trace.

All four launches returned to archived **5.20.3** Linux in the [4 MiB boot area model](capacity-return.md). Linux reached init, mounted the user store and dm-0, and wrote only to partition 10 in an overlay. The base disk retained its checksum. The reservation and waveform warnings remained. The test ended before Kindle Home. The owner's installed firmware is **5.20.3.0.2**.

## Key standby with repeated input

In a [separate run](open-standby.json) the reader slept with its cover open. A stream of redundant open signals used to keep the short wait from timing out. Zero now checks elapsed time on every return from that wait. The test announced charging, changed the virtual sensor silently and continued sending redundant events at intervals of about a third of a second.

| Progress case | Silent change | Redundant opens | Time to redraw |
| --- | --- | ---: | ---: |
| Saved | Unplugged | 45 | 14.822 s |
| Interrupted write | Disconnected temperature sensor | 46 | 14.779 s |
| Repair | Temperature alert | 45 | 14.853 s |
| Reopen | Battery full | 45 | 15.018 s |

The 15-second deadline starts at sampling. The table starts after the host verified the charging frame and injected the change. Each case removed the charging icon, stayed asleep and restored its original page or save warning on wake. The trial checked 39 frames, 15 samples, 90 PMIC reads and zero PMIC data writes. Both deliberate stalls and both normal exits returned to the archived Linux user mount in the model. The progress digests matched the earlier trials. This run uses a different binary from the closed-cover results above.

## Replay offline

Check the saved report and test fixtures from the project directory with Python.

```sh
python3 tests/test_release_evidence.py -v
python3 -m unittest -v qemu.test_standby_return qemu.test_open_standby qemu.test_power_return qemu.test_power_trace
```

For the four live simulations, follow the [local model setup](capacity-return.md#replay-offline) through the command that sets `ZERO_CAPACITY_QEMU`. In the same shell run the following command.

```sh
python3 -m qemu.standby_return --qemu "$ZERO_CAPACITY_QEMU"
python3 -m qemu.open_standby --qemu "$ZERO_CAPACITY_QEMU"
```
