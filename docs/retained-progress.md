# Reading through a warm reset

If a trial freezes just after adding a bookmark, Zero's fallback reader shows Home with the saved progress. Tapping the book reopens the marked page. If the next page was already visible but the save was interrupted, the fallback opens the last complete page instead. In this experiment the simulator retains RAM across the reset.

**Power loss erases this journal.** No part of the test depends on a Kindle connection, a storage device, a stock bootloader or a Mac service confirming saves. The physical PW7's RAM ownership, reset behavior and independent recovery remain unverified.

## Run the test

Use the [amaro32 simulator](../qemu/README.md) from the Zero source directory. The first command needs the saved tree and memory inventory. The tests use synthetic inputs and the bundled sample books.

```sh
python3 -m qemu.retained_trial
python3 -m unittest -v qemu.test_retained qemu.test_retained_guest qemu.test_retained_trial
```

Find the results under `retained_progress` in the [readiness report](zero-readiness.json). The recovery reader must match the checked [high RAM build](high-ram.md) byte for byte. The three trial readers contain deliberate stops compiled in temporary source trees. They share the ordinary [RAM recovery ROM](slot-restore.md). The simulated watchdog triggers one reset in each case.

| Trial | Stop point | Expected recovery | Next check |
| --- | --- | --- | --- |
| `first_cut` | 64 bytes into saving the first open | Empty state, no phantom bookmark | Open, turn, bookmark and reach generation 3 |
| `bookmark_saved` | After confirming the page-two bookmark | Generation 3 and the same marked page | Turn to page three and back, reaching generation 5 |
| `turn_cut` | During generation 4, after page three is visible | Ignore the partial copy and recover generation 3 | Retry the turn, match page three, then return to the bookmark |

The [observer](../qemu/retained_trial.py) compares the guest framebuffer, DMA staging area and simulated display. Each case ends with standby and a touch wake to the identical marked page. The observer checks all 32 KiB at entry, at the stall, on return to Home, after wake and at exit. It checks both neighboring guard pages too. The bank must match the expected bytes even when two different failures would display the same recovered page. These snapshots cannot rule out transient writes between observations.

Two further [guest checks](../qemu/test_retained_guest.py) change the previous record before a write and damage the new record before readback. The reader must report the failed save, allow further reading and leave all journals untouched after the failure. A fresh ordinary reader must then recover the surviving copy and retry successfully.

## What survives

Only the high RAM reader with a `ZERORAMJ1` shelf uses this mode. The [shelf builder](../qemu/retained.py) derives a key from each prepared edition, including its chapter and page layouts. Duplicate keys are rejected. The immutable book headers contain the keys and zero-filled pairs. The writable copies live outside the reader's 30 MiB work area, which the ROM clears on restart.

The bank spans `0x49800000` to `0x49808000` exclusive. Only the reader task maps its eight pages, with non-cacheable, non-executable read/write access. Each of up to 32 books gets two 512-byte blocks at its shelf index. The [record format](journal.md) carries the page, text size, night mode, opened flag and up to 48 bookmarks. A changed or reordered shelf has no migration mechanism. Keep the exact shelf and bank together.

The [reader](../src/bin/room_journal.rs) waits for display completion before saving. For a fresh pair it writes the first block in order so a reset can leave a recognizable prefix. On retry it clears that prefix in reverse. For later saves it invalidates the older copy, writes its replacement, waits for the writes to complete, and publishes the first word last. It reads both blocks back and checks the new generation and unchanged survivor before acknowledging completion. A corrupt pair with no safe choice leaves saving disabled. The checksum detects accidental damage. The protocol assumes ordered, aligned word stores and retained RAM in the simulator.

For progress that survives closing QEMU, use the [guest-managed simulated journal](cold-progress.md) or the separate [Mac-backed journal](journal.md). Each mode uses separate storage.
