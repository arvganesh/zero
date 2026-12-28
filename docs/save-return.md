# Keeping a bookmark through a return to stock

**Zero recovered the last confirmed page and bookmark after an interrupted save and two simulated watchdog resets.** The page 2 image matched pixel for pixel across four reader launches. The last launch reopened the book without writing anything to the progress file.

The [recorded trial](save-return.json) used a 33,280-byte test file on the Mac. Each launch started in a fresh Bellatrix4 process with new RAM and a newly generated virtual stock disk. The Mac prepared each one-time launch. No physical device participated. [Do not flash this build](readiness.md).

The [power trial](power-return.md) repeats these four launches with cover changes, charger and battery sensor inputs.

The [storage failure trial](save-loss.md) checks missing or mismatched progress and failed writes with the newer reader.

The [failed page turn](panel-power.md#a-failed-turn-with-a-saved-bookmark) tests a stale display completion immediately after saving the bookmark and checks the next cold launch.

## What the reader did

A generation counts one complete, verified progress update. The first launch used an empty journal. Subsequent launches checked both copies before opening the book.

| Launch | Interaction | Generation | Progress bytes written | How stock Linux started |
| --- | --- | ---: | ---: | --- |
| Save | Open the first book, turn to page 2, add a bookmark | 0 → 3 | 1,536 | Foreground freeze, then watchdog |
| Interrupt | Reopen page 2, turn to page 3, interrupt the save, show the warning | 3 → 3 | 64 | Foreground freeze, then watchdog |
| Repair | Reopen the bookmarked page 2, turn to page 3 and back to page 2 | 3 → 5 | 1,024 | Confirmed restart |
| Reopen | Reopen page 2 and verify the bookmark | 5 → 5 | 0 | Confirmed restart |

The second launch displayed page 3 before saving. The controller flushed only the first 64 bytes of its 512-byte update and reported failure. The reader redrew the page with a warning and disabled saving for the session. The watchdog reset came **after** the warning. This separates the simulated partial write from the later reader freeze. It does not model a physical power cutoff.

On the third launch, the damaged copy failed validation. The earlier copy still contained page 2. Turning the page again replaced the damaged copy with a complete generation 4. Returning to page 2 stored generation 5. The fourth launch read both copies for all three books and left the file byte for byte unchanged.

## Storage isolation

The optional `sim-live-journal` build combines the [runtime watchdog](live-watch.md) and the [two-copy progress device](cold-progress.md). It has its own build marker. Earlier profiles retain their original behavior. The restart prompt in this profile explains that only confirmed saves survive.

- The [builder](../qemu/build_save.py) uses the existing [amaro32 controller](../qemu/hw/arm/amaro.c) in an isolated copy of Bellatrix4. The [adapter](../qemu/zero-journal.inc) maps it only when a separate progress drive is supplied.
- The [private file](../qemu/cold_store.py) contains an immutable shelf identifier and 64 progress sectors. The controller accepts only fixed-size sector operations. It cannot address the stock disk. An exclusive lock protects the file across each VM run. The trial removes its temporary files on exit.
- The [ARM reader](../src/bin/room_nvm.rs) checks the active copies before changing the older one. A successful save requires a flush, readback, unchanged alternate copy and valid generation. The [Mac observer](../qemu/save_return.py) compares every file byte against an independent calculation, including after stock startup and VM exit.
- At the first restart the emulator disables the progress register window. The observer checks that it stays disabled through the stock mounts. The [trace validator](../qemu/save_trace.py) checks the identity, sector selections, commands, data words, return status and block backend separately from the virtual stock card. The reader had zero traced accesses to that card. It also left the separate warm-reset journal in RAM empty.

After each reset the archived 5.20.3 system started Linux, found ten partitions and mounted the generated user volume and dm-0. The result matched the [independent formatted control](stock-geometry.md), including its existing warnings. Stock writes were confined to partition 10 of the temporary overlay. Each full base image retained its SHA-256. The test ends before the stock Home screen.

## Replay on the development Mac

Use the same populated local QEMU 11.0.2 tree, firmware inputs, saved hardware tree and memory map as the [startup trial](boot-watch.md#replay-offline). The runtime-only emulator lacks the journal adapter. Leave at least 3 GiB free for the sequential sparse disk tests after building the emulator. The source ZIP excludes firmware and private captures.

```sh
set -e
ZERO_SAVE_QEMU="$(python3 -m qemu.build_save --source "$(cat target/ao5-lab/build-dir)/src")"
export ZERO_SAVE_QEMU
python3 -m qemu.save_return --qemu "$ZERO_SAVE_QEMU"
```

The executable test is also available with `ZERO_TEST_SAVE=1 python3 -m unittest qemu.test_save_return qemu.test_save_trace` after exporting the emulator path. To review the stored evidence with Python alone, run `python3 tests/test_release_evidence.py -v`.

The simulated controller has no verified physical counterpart. The real device is reported as 5.20.3.0.2. No Kindle partition was written or backed up by this trial. A physical storage location, independent recovery, a reversible boot and real power interruption behavior remain unverified.
