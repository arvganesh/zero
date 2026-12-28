# ARM32 Reading Room standby

Tap **Sleep** on Home or in the book title controls. You can also press
`z` in the terminal or leave the reader idle for two minutes of simulated
time. Tap the panel or send a navigation key to wake. The first input wakes
the reader and is consumed. A second tap can turn the page.

The [runtime watchdog trial](live-watch.md) uses a separate build that wakes the input task for a brief progress check at least once per guest second during a quiet wait. These checks leave the panel alone and preserve the original inactivity deadline. Standard standby still uses an indefinite interrupt wait. No physical suspend current was measured.

The [power and recovery trial](power-return.md) shows the six standby screens. In this build a bolt appears only when the simulated charger reports charging and the battery sensor is valid.

The [magnetic cover simulation](cover.md) uses `{` to close and `}` to reopen. While closed, only the open event resumes the reader. The optional [virtual battery check](pmic-evidence.md) reads input status, charger mode, voltage and [battery temperature](thermal.md) as the standby screen is drawn.

The [simulated front light](front-light.md) switches off before drawing the standby screen. Power updates leave the light off. Wake restores the exact brightness and warmth before the saved page refreshes.

The [standby policy](../src/bin/power.rs) draws a neutral screen into
frame slot 1 while keeping the current screen in slot 0. It waits for
the entire standby refresh to finish before announcing `POWER standby`
on the serial console. After a wake press, it redisplays slot 0 and sends
a gesture cancellation to the current view. The wake release cannot
complete a tap that began before standby. The original screen and book
state remain in RAM. Standby provides no access control or data erasure.

At 5% or below while the Mac is discharging, an input can trigger [low-battery standby](low-battery.md). It warns once per observed low period. This handling also runs in the diskless reader.

Simulated power reports and redundant cover-open events do not restart the two-minute inactivity deadline, even when the front light controls are open. The native reader keeps one deadline across those events. KOReader checks the time of the last user input during mailbox polls and background notifications. During a [virtual USB import](usb-cable.md) the reader handles a queued cover close after the USB driver stops. The USB simulator refreshes the standby screen when a cable change alters the external power reading. Plugging or unplugging does not wake the reader. External power alone does not establish that the battery is charging.

## Input during wake

After confirming the restored frame, the reader uses SVC 20 to discard touchscreen reports queued during redraw. The input service masks the touch pin and leaves UART bytes alone. It accepts up to 32 reports and checks a 250 ms budget between transactions. An in-flight transaction has its own timeout. If the bus fails or the queue remains stuck, Zero reports that touch is offline and keeps keyboard navigation available.

Unrecognized control bytes and redundant cover-open signals do not wake the reader. In [monitored standby](standby-return.md#key-standby-with-repeated-input), even a steady stream of ignored input leaves the supply recheck active. The [sensor trial](cover.md#ao5-sensor-trial) also blocks page keys while a close is still being confirmed.

KOReader pauses its one-second exit deadline through standby. It can accept a completed final page and notebook update on the last poll. An incomplete shared frame is discarded and a stopped companion still times out. The [exit tests](../qemu/test_ko_exit.py) use a local simulated companion.

## What waits

The [display](../src/bin/hwtcon.rs), [input](../src/bin/touch.rs) and
[card](../src/bin/msdc.rs) services request interrupt delivery through
[the broker](../src/bin/irq32.rs). Each driver calls SVC 9 with a timeout
in 13 MHz counter ticks and a device source selector. The kernel restricts
the enabled interrupts to the calling service. After clearing the device
status the driver acknowledges the delivered interrupt with SVC 10.
Timeouts require no acknowledgement. When no task is ready, the scheduler
can wait for an interrupt with WFI.

| Operation | Wake source | Deadline |
| --- | --- | --- |
| HWTCON writeback, each plane | INTID 204 | 2 s |
| Frame and LUT completion | INTIDs 216 and 215, either order | 2 s first, 200 ms second |
| Touch I²C read | INTID 149 | 2 s |
| MSDC command or transfer | INTID 52 | 2 s |
| Native Reading Room input, SVC 8 | UART 56 or EINT 118 | Remaining idle time, up to 120 s |
| KOReader input, SVC 7 | UART 56 or EINT 118 | 20 ms |
| Standby or classic input, SVC 3 | UART 56 or EINT 118 | None |

A frame submission still lets the reader do work before waiting. The first
ARM32 `busy()` or `complete()` after submission waits for frame completion
and LUT release. Calling `complete()` after `busy()` does not wait twice.
A [missed panel interrupt](panel-recovery.md) requires exact status confirmation at the deadline.
After a service restart, the reader retries a chip ID or read-only storage
request once. Input events and panel submissions are never replayed. An
in-flight refresh interrupted by a driver fault may still require a machine
reset. The simulator lacks a full HWTCON reset register.

The optional KOReader view checks a shared mailbox on its short timer.
Those ticks do not reset the inactivity deadline. Standby switches to
indefinite input and stops the CPU 0 mailbox checks. Zero records active
reading time before sleeping. When the cover closes while a book opens,
the 45-second launch timeout pauses until wake. Time spent waiting while
awake still counts, including any wait before closing the cover.

On the accelerated Mac, the companion
watcher reads word 49 and pauses the Linux virtual machine through QMP.
Word 50 acknowledges a successful stop or resume. The software-only model
shares one virtual machine with Zero, so KOReader waits in its event loop
and checks for resume every 100 ms. Linux itself continues running there.

## Simulating a power change

Zero shows the Mac’s internal battery level on the shelf, in reading controls and on the sleep screen. The [Mac gauge](../qemu/battery.py) samples `pmset -g batt` at launch and every 30 seconds while the simulator runs. A lightning bolt means macOS explicitly reported charging. A dash means the level is unavailable. The gauge updates on the next redraw so a sample alone never wakes the reader. It cannot read a connected Kindle’s battery. In the [cold restart reader](cold-progress.md), add `--mac-battery` to opt into the same gauge and warnings.

Use these terminal keys
to check the [standby indicator](room/zero-charging.png). These are test
events and never operate a physical charge controller.

| Key | Simulated report |
| --- | --- |
| `]` | Charging |
| `=` | Fully charged |
| `!` | Charging paused |
| `[` | On battery |
| `~` | Unknown, hide the simulated label |

A power change redraws the sleep screen without waking the reader.
An identical report leaves the screen alone. The display keeps the current
page in its other slot. The [stock evidence](pw7-power.md) explains why
USB presence alone cannot establish that the battery is charging.

## Verification

Run `python3 qemu/test_power.py -v` with the same AO5 QEMU binary and
local DTB used by `python3 amaro.py check`. The tests use a temporary card
image and a 100 ms simulated refresh. They compare complete screen pixels
before and after wake, check that the wake tap leaves the page unchanged,
and exercise the inactivity deadline with QEMU instruction counting.
The latter allows virtual time to advance while the CPUs are waiting.
Run `INKLAB_TEST_KO=1 python3 qemu/test_room.py ReadingRoom.test_koreader`
to verify the companion acknowledgements, touch standby, charging state and
pixel-for-pixel restore. The [reading log test](../qemu/test_insights.py)
checks repeated brief naps and a longer pause against time and pace.

This tests software standby in QEMU. The model supplies coherent DMA,
clocks and panel power. It cannot establish physical suspend, PMIC rail
sequencing, touch wake routing on a real PW7, or battery savings.


## Physical PW7 baseline

The Paperwhite ran its stock interface on 5.15.41-lab126 armv7l. Linux exposed an 8-bit hwtcon_v2 framebuffer with virtual dimensions 1272 × 3392. Zero stayed on the Mac. These [74 telemetry samples](pw7-readings.csv) characterize the entire Kindle running stock software, including the monitoring process.

| Interaction | Samples | Memory available | Median battery draw | Range | HWTCON IRQ 171 / 172 increases |
| --- | ---: | ---: | ---: | ---: | ---: |
| Opening a stock book, partial log | 10 | 437.9–452.6 MiB | 0.958 W | 0.145–1.754 W | 62 / 279 |
| Open and close Quick Settings | 64 | 466.0–467.4 MiB | 0.506 W | 0.383–1.267 W | 10 / 85 |

The first capture stopped after 9.54 seconds. It missed most of the planned page turns. The second completed in 8.01 seconds, with the last sample at 7.89 seconds. Display interrupt counts advanced in three groups during startup and the two panel interactions. The middle group spanned samples at 3.68–4.26 seconds. Each update can trigger multiple interrupts. The counts alone cannot establish optical refresh time, ghosting or the number of physical refreshes.

The [analysis script](../stock/arm32/measure.py) converts negative battery current in µA and voltage in µV to discharge power in watts using −I × V / 10¹². These are medians of the sampled values. The fuel gauge repeats some readings. The short captures cannot predict battery life or separate the display's power from the rest of the system. Available memory comes from MemAvailable.

An earlier attempt to display two Zero sample pages via the stock eips utility returned permission denied on fb0. The passive runs used the Kindle's own interface. The original helper was restored and verified, and temporary reports and page images were removed from shared storage. No firmware or boot partitions were changed.
