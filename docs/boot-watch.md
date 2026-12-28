# Automatic startup recovery in the simulator

**Five failed Zero starts returned to stock Linux without a reset command from the Mac.** Two working starts returned through the reader's restart button. All seven runs reached the same filesystem mounts as the [stock control](stock-geometry.md). No Kindle was connected or changed for this test.

This test adds a timer to a private build of the Bellatrix4 emulator. It also relies on a one-time launch prepared in virtual RAM by the Mac. Both capabilities remain unverified on the physical PW7. **[Do not flash this build](readiness.md).**

The [ARM loader trial](dispatch-return.md) uses the same reader and timer to check the preceding step. It starts with a single RAM package and tests rejection before the reader can run.

The [Amaro RAM correction](msdc-trial.md) applies to new builds through `qemu.build_watch` and its derived models. Existing simulator binaries retain their original memory map. The measurements below predate that change.

## Seven starts

The [recorded runs](boot-watch.json) used one virtual machine per row. Each kept the same disk overlay across its reset. Times are measured on QEMU's virtual clock from the first reset. The deadline is a test setting. The reset time includes any simulated user interaction.

| Start | Deadline | Frames | Reset at | What prompted the reset |
| --- | ---: | ---: | ---: | --- |
| First instruction loops | 1 s | 0 | 1.011 s | Timer expired |
| CPU waits for an interrupt | 1 s | 0 | 1.012 s | Timer expired while the CPU waited |
| Reader refused an invalid display handoff | 1 s | 0 | 1.011 s | Timer expired after rejection code 7 |
| Working reader without acknowledgment support | 4 s | 2 | 4.011 s | Timer found an empty reply |
| Working reader answered an older request | 4 s | 2 | 4.011 s | Timer rejected the old reply |
| Working reader answered the current request | 4 s | 14 | 5.837 s | User confirmed restart after acceptance |
| User chose restart early | 10 s | 3 | 0.420 s | User confirmed restart while the timer was pending |

In the sixth run, the timer accepted the reply at 4.007 s. The reader then handled cancellation, opening a book, turning to page 2, bookmarking, night mode, standby and wake before the final restart. The [button trial](guest-return.md) describes those gestures. In the seventh run, the restart canceled the pending deadline. The timer armed exactly once in each run and remained inactive during stock startup.

The [trace checks](../qemu/watch_trace.py) distinguish a watchdog action from a guest PSCI restart and a host reset. Zero generated no observed card controller access, block reads or block writes. After reset, archived U-Boot loaded the 10,658,807-byte boot image. Linux 5.15.41-lab126 discovered ten partitions and mounted dm-0 and the generated user store. Only partition 10 received writes in the temporary overlay. Each base disk matched its complete pre-run SHA-256. The reservation and waveform warnings also matched the control. Testing ended before the stock Home screen.

## How a start is acknowledged

1. On its first reset the [virtual timer](../qemu/zero-watch.inc) clears a 32-byte RAM slot at guest address `0x46400200`. It writes a request tag, an attempt number and their bitwise complements. The emulator retains its own copy of the number. With the timer disabled, the slot remains untouched.
2. Only the `sim-boot-watch` reader sends a [reply](../src/bin/boot_ack.rs). It checks the request and the empty reply area after its first successful Home transfer and checkpoint. It writes the attempt number, its complement and the inverse ready tag. An ARM memory barrier precedes publication of the final ready tag.
3. At the deadline, the timer checks all eight words. A match retires the timer. Failure invokes QEMU's watchdog reset action. Every subsequent reset cancels the timer. The [one-time launch](same-vm-reset.md) lets the virtual board take its usual stock path after a reset.

The [standalone test](../qemu/watch_mailbox.py) ran 260 separate emulator instances with an inert CPU loop and no drives. Each of the 256 possible single-bit changes to a complete message caused one expiration. Other controls checked disabled behavior, a valid reply, a missing reply and a prior attempt. The [results](watch-mailbox.json) show no repeat expirations. This checks accidental corruption. The attempt number provides no authentication.

## What remains untested

A hang **after the reader posts a valid reply** can go undetected, even before the timer samples it. This is a one-time startup check. It cannot detect a later freeze, repair damaged stock files or recover from a failed stock boot. The separate [runtime watchdog trial](live-watch.md) covers later freezes in the reader task. The assumed launch path, timer and reset destination all need independent hardware evidence. The [saved Linux watchdog log](watchdog-map.md) reports 31 seconds and leaves the remaining time during a handoff unknown. The test never accesses that physical watchdog.

The archive contains firmware 5.20.3 and the owner reports 5.20.3.0.2. No physical backup coverage was added by this rehearsal.

## Replay offline

From the project directory, use the trusted, populated Bellatrix4 QEMU 11.0.2 source tree from the [local emulator setup](../qemu/README.md). The [builder](../qemu/build_watch.py) checks selected source files, copies the tree to a new temporary directory and builds with downloads disabled. The original build stays intact. The full trial also needs the local firmware inputs and tools for the [stock control](stock-geometry.md), the saved hardware tree and memory map, the ARM32 Rust toolchain, and several GiB of temporary space. Private inputs and vendor software are excluded from the source ZIP.

```sh
set -e
ZERO_WATCH_QEMU="$(python3 -m qemu.build_watch --source "$(cat target/ao5-lab/build-dir)/src")"
export ZERO_WATCH_QEMU
python3 -m qemu.watch_mailbox --qemu "$ZERO_WATCH_QEMU"
python3 -m qemu.watch_return --qemu "$ZERO_WATCH_QEMU"
```

Run `python3 tests/test_release_evidence.py -v` to check the saved reports with Python alone. With the local build above, `ZERO_TEST_WATCH=1 python3 -m unittest qemu.test_watch_return qemu.test_watch_trace` includes both live emulator trials.
