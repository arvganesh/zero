# When Zero stops responding after Home

Zero can report a successful startup and freeze on the next input. The [startup timer](boot-watch.md) would miss this failure. The optional `sim-live-watch` build continues to check that the foreground reader task makes progress.

**This is a virtual board experiment.** The Mac prepares a one-time RAM launch and the emulator provides the timer. Neither capability has been demonstrated on a physical PW7. The ordinary reader has no runtime timer. [Do not flash this build](readiness.md).

The [newer panel trials](panel-power.md#automatic-return-after-an-unconfirmed-frame) exercise the updated reader with stale display signals at startup and wake. The results below describe the earlier build.

## What failed and how quickly stock returned

The times below run from the first observation of the frozen ARM task to the emulator's reset event. Linux startup takes additional time.

| Foreground task | What had happened | Reset delay |
| --- | --- | ---: |
| Restart prompt | Home and a valid count were published before the first deadline | 6.122 s |
| Reading | Page 2 was bookmarked and the timer had accepted three messages | 2.501 s |
| Standby | The panel had switched to standby and the timer had accepted three messages | 2.505 s |

In the first case, the timer accepted the message at the four-second startup deadline. The next check detected the stale count. The other two cases froze just after an accepted check. Each case had exactly one watchdog event, one guest reset and no reset command from the host. All three reached the same mounts as the [independent stock control](stock-geometry.md).

### A quiet page and normal wake

The [recorded healthy run](live-watch.json) used the unmodified monitored reader. It passed 47 timer checks on a quiet bookmarked page and three more while asleep. The observer measured 118.521 virtual seconds between checking the completed page image and receiving the standby message. Its first observation happens after the display comparison, slightly into the reader's idle period. The [clock calculation](#clock-and-power-limits) explains the rest of the timing difference.

Wake restored exactly the page 2 pixels with the bookmark present. On Home, the restart dialog matched its earlier image inside the sheet, and every pixel outside matched the dimmed, updated Home screen. A new press on Restart produced a single PSCI reset. The watchdog never expired. No check caused an extra display transfer.

All four VMs kept their own disk overlay across the reset. Zero produced no traced card controller access or block reads or writes. Archived 5.20.3 Linux identified ten partitions and mounted dm-0 and the generated user volume. The warnings matched the control. Stock wrote only to partition 10 in the overlay and the entire base disk's SHA-256 remained unchanged. Testing stopped before the stock Home screen. The owner reports 5.20.3.0.2 on the actual device.

These trials do not establish that a damaged stock installation can recover. They also cannot detect every UI fault. For example, a functioning event loop could continue to publish a count while showing the wrong page. Reading state in this profile is volatile and is lost on restart. The separate [progress recovery trial](save-return.md) combines the same timer with a dedicated simulated journal across launches.

## How it works

The [reader](../src/bin/boot_ack.rs) responds to the startup request only after presenting Home and checkpointing. Before each input wait it also publishes a count and the attempt number in private RAM at `0x46400220`, with the bitwise inverse of each. The count commits last. The [profile audit](../qemu/native_image.py) checks both a separate build marker and the address pair. The [memory audit](../qemu/ram_map.py) requires the whole 48-byte exchange to fit inside the reader's private bank.

Only the foreground input loop advances the count. A running interrupt handler cannot keep an unresponsive reader alive. During a quiet wait, [the power policy](../src/bin/power.rs) limits each blocking wait to one guest second. Timeouts preserve the original idle deadline. They cause no page turns, cover changes, wake gestures or redraws. This introduces periodic CPU wakeups in the monitored profile, including in standby. The normal build retains its indefinite [standby wait](power.md). Physical sleep current and watchdog operation during suspend remain unknown.

The [emulated timer](../qemu/zero-watch.inc) requires both startup messages at four virtual seconds. It checks the counter every 2.5 virtual seconds thereafter. It accepts forward skips and wraparound, rejects zero and ambiguous half-range changes, and checks the original attempt number. An inconsistent counter and inverse with a valid attempt number gets one more read after 1 ms. A restart retires the timer for the rest of that VM's life, including stock startup.

A reader that stops just after posting a new count can pass one more check. The first timeout can therefore occur up to two check intervals after a freeze during ordinary operation, plus scheduling delay. The first four seconds use the longer startup budget. These settings are test inputs. The [physical watchdog log](watchdog-map.md) describes a different timer.

## Clock and power limits

The ARM counter reports 13 MHz. This local QEMU build calculates whole nanoseconds per tick using integer division. That gives 76 ns per tick, so 1,560,000,000 ticks for the reader's 120-second idle deadline take 118.56 seconds on QEMU's virtual clock before overhead. The model sets the frequency in `hw/arm/mt8113.c`. See `gt_cntfrq_period_ns` in `target/arm/cpu.c` and `gt_get_countervalue` in `target/arm/helper.c` in the populated emulator source. This rounding is specific to the emulator. The [reader counter frequency](../src/bin/irq32.rs) and [idle tick count](../src/bin/touch.rs) remain unchanged.

## Fault injection and timer checks

The [runner](../qemu/live_return.py) creates a temporary source copy for the three fault cases. It inserts a deliberate ARM loop in the input task, compiles the copy offline and checks the resulting ELF. The regular monitored reader contains no fault trigger. Each freeze must show the loop instruction at the recorded program counter, a diagnostic register value and an unchanged message across three samples while the VM is running. The [watchdog trace](../qemu/watch_trace.py) must show the timer action. A host reset or a PSCI restart would fail the freeze test.

The [timer-only tests](../qemu/live_mailbox.py) use QTest to move the virtual clock to one nanosecond before each deadline, then across it. They use no drives or running guest CPU. In [269 instances](live-mailbox.json) all 128 single-bit changes to the message expired at startup, and all 128 expired when repeated during runtime. Controls include a disabled timer, the startup-only profile, delayed completion of a partially written counter, a previous attempt and wraparound. The test process ends after the final counter check. These QTest cases provide no evidence of guest shutdown or filesystem recovery.

## Replay offline

Use the [Bellatrix4 prerequisites](boot-watch.md#replay-offline) and rebuild the isolated emulator from this revision. The older startup-only binary lacks the new timer properties. The full test needs the trusted local firmware inputs, saved hardware tree and memory map, Rust ARM32 toolchain and sparse temporary storage with at least 3 GiB free. Run the disk-backed tests sequentially.

```sh
set -e
ZERO_LIVE_QEMU="$(python3 -m qemu.build_watch --source "$(cat target/ao5-lab/build-dir)/src")"
export ZERO_LIVE_QEMU
python3 -m qemu.live_mailbox --qemu "$ZERO_LIVE_QEMU"
python3 -m qemu.live_return --qemu "$ZERO_LIVE_QEMU"
```

To run both trials as tests, set `ZERO_TEST_LIVE=1` with `ZERO_LIVE_QEMU` exported and run `python3 -m unittest qemu.test_live_return qemu.test_live_mailbox`. A standalone review of the saved evidence only needs `python3 tests/test_release_evidence.py -v`.
