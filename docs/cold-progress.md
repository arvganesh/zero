# Reading after a cold restart

Zero's ARM32 reader can save its own progress through a dedicated simulated storage device. Each launch creates new RAM and runs the [reset ROM](slot-restore.md). The reader checks both saved copies, returns to Home and opens the book at the last confirmed page when tapped. Zero tracks the page, text size, night mode, opened flag and up to 48 bookmarks per edition.

**This is a simulator feature.** The storage device is a QEMU model backed by a small private Mac file. The physical Kindle has no known equivalent at the simulated address. No Kindle storage controller, boot partition or USB device participates.

The [stock recovery experiment](save-return.md) also uses this journal on an isolated Bellatrix4 board. The emulator disconnects its register window before stock Linux starts. This covers a partially written sector followed by a reader freeze and a return to stock.

## Read on this Mac

From the project root, use the [AO5 build](../qemu/README.md) containing the journal device and the locally saved device tree and memory inventory. Run the same command again to reopen the sample shelf.

```sh
python3 -m qemu.cold_reader --profile "$HOME/Zero Cold Samples"
```

Press **r** to read, **n** for the next page, **b** to toggle the bookmark, **z** to sleep and **q** to quit. Tapping the cover and the bookmark icon works too. Add `--headless` for terminal input and serial logs only. Supply one or more local DRM-free EPUBs with repeated `--book` arguments and a separate profile for each shelf.

### Read when saving is unavailable

If a saved profile cannot be synced, add `--read-only` to the command for that exact library. For the sample books, run

```sh
python3 -m qemu.cold_reader --profile "$HOME/Zero Cold Samples" --read-only
```

Home warns **Progress will not be saved**. The title bar says **Saving disabled**. You can still open another book, turn pages, change type or light settings, toggle bookmarks and put the reader to sleep. Changes last until you quit. Once storage is available, reopen the original profile without the flag.

- The profile must already exist. Keep the same books, order and layout. The launcher accepts owner-only directories (0700 or 0500) and regular files (0600 or 0400) for this mode. It rejects links, competing readers, mismatched shelves, ambiguous records and damaged light settings. Missing light settings use defaults.
- The Mac locks the profile, reads both slots per edition, and copies only valid slots into the [read-only shelf](../qemu/frozen_shelf.py). The separate ARM32 build checks the records again, recovers the latest valid generation and disables saves from startup. No profile handles or block drives are passed to QEMU. The source stays locked and is checked again at exit.
- The reader can show valid bytes from an earlier unconfirmed save. It cannot establish that those bytes would survive loss of power. The Mac still needs room to prepare books, compile the reader and create temporary simulation files. Guest memory includes books and reading state. Keep the simulator work directory private.
- This mode applies to the simulated cold reader's `journal.nvm`. It cannot start or repair a physical Kindle.

The [three-boot test](../qemu/snapshot_trial.py) confirmed a page 2 bookmark, terminated the first VM and simulated a full disk during the next journal sync. The read-only reader then removed the bookmark, turned to page 3, slept, woke, changed the light and opened another book. The normal reader reopened page 2 with the original bookmark and light. Compared with the read-only frame, the only changed pixels were in the title bar. The [saved report](read-only.json) covers 18 display submissions. The original journal and light file retained their contents, identity, permissions and modification times.

Run `python3 -m qemu.snapshot_trial` with the local AO5 setup to replay it. The [tests with a generated device tree](../qemu/test_frozen_shelf.py) also exercise the full 32-book index, missing records and damaged snapshots.

### Optional battery indicator

```sh
python3 -m qemu.cold_reader --profile "$HOME/Zero Cold Samples" --mac-battery
```

This option shows the **Mac’s** internal battery percentage and enables [low-battery standby](low-battery.md). The default gauge is unavailable. The ROM installs the first sample after clearing and checking RAM. A background monitor then updates one word in the relocated reader’s existing RAM every 30 seconds, after the ROM reports a successful start. Sampling leaves the page and sleep state alone. The next redraw picks up the value. The Mac reading stays out of the journal.

### Keeping progress

The launcher creates a private directory with mode 0700. Its `journal.nvm` file uses mode 0600. The file is unencrypted. Keep it together with the same EPUBs, order, covers and pagination when backing up. A different prepared shelf has a different identity. The [profile manager](../qemu/cold_store.py) refuses a mismatch before launch and preserves the old file. Return to the original shelf or [copy progress to a changed library](shelf-change.md) in a new profile. This store is separate from the SQLite, KOReader and [host-confirmed journal](journal.md) profiles.

The Mac creates the initial image under a temporary name, syncs it, checks every byte, then renames it in one step that fails if the destination already exists. Before each writable guest launch it syncs the locked file and the directory and verifies the journal. If a sync fails, writable startup stops. Keep the file and use the read-only command above until storage is available. A completed image can be retried without replacing it. This differs from the [interactive journal's full-storage fallback](journal.md#full-storage-and-interrupted-saves).

Only one process may open the profile. The writable launcher passes QEMU two already-open handles for the same regular file, one for the initial probe and one for reading and writing. It checks ownership, private permissions, length, link count and the shelf binding. A profile with no usable record for an edition and no recognizable interrupted first save fails validation. Keep that file for diagnosis.

## What was tested

```sh
python3 -m qemu.cold_trial
python3 -m unittest -v qemu.test_cold_store qemu.test_journal_device qemu.test_nvm_guest qemu.test_cold_trial
```

The first command uses the saved AO5 tree and memory inventory. The tests use synthetic data. The [rehearsal](../qemu/cold_trial.py) creates six QEMU processes with fresh, empty working state, the same read-only shelf and one private journal. Compare `cold_progress` in the [report](zero-readiness.json).

| Launch | Simulated event | Last complete generation |
| --- | --- | --- |
| First open | Only the first 64 bytes reach storage, then the process is killed | 0 |
| Retry | Open, turn to page two, bookmark, then kill the process after confirmation | 3 |
| Write failure | Reopen page two, refuse the page-three write before changing the file | 3 |
| Interrupted turn | Write only 64 bytes of the replacement block, then kill the process | 3 |
| Repair | Reopen the marked page, turn forward and back, sleep and wake | 5 |
| Reopen | Reopen the same marked page, sleep and wake with no new writes | 5 |

The partial writes are deliberate device faults. The process is killed after the model flushes the prefix and the guest reports a failed save. Another forced exit follows a confirmed write. The tests do not remove power from the Mac or interrupt a real flash controller.

The observer compares the full file against independently encoded bytes after each change. It verifies the sector command sequence, device counters, framebuffer, display staging and actual simulated panel pixels. The prior marked page must match across processes and after touch wake. It checks the separate warm-reset bank remains empty and the peripheral trace contains no MMC access. Tests also exercise unreadable media, changes between reads, bad readback, the last book and the last sector.

## Storage contract

The `sim-journal` Cargo feature extends the [high RAM reader](high-ram.md) and embeds its own ELF marker. Only this profile maps the synthetic 4 KiB page at `0x110ff000`, only in the reader task. Ordinary high RAM builds deny access. The [mapping test](../qemu/high_isolation.py) rejects 28 deliberately incorrect descriptors before peripheral access. The [ELF audit](../qemu/native_image.py) accepts this profile with `--sim-journal`.

The [model](../qemu/hw/arm/amaro.c) accepts a writable, flushable raw file of exactly 33,280 bytes. The first 512 bytes contain `ZERONVM1`, the 32-byte shelf ID and zero padding. The guest cannot modify that header. The remaining 64 sectors form two 512-byte records for each of 32 books. A guest request names a single slot from 0 through 63. It cannot supply a host path, DMA address or byte count. The controller requires all 128 words before a write and consumes the selection on completion.

The [guest driver](../src/bin/room_nvm.rs) verifies the device and shelf ID, reads both copies, checks the current generation, writes the older slot, and waits for synchronous completion. The model calls the QEMU block flush operation before returning success. The reader re-reads both copies and verifies the changed and unchanged blocks before advancing its generation. Any ambiguous save stops later writes for that session and shows a warning. Reading remains available. The [decoder](../src/journal.rs) selects the newest complete, edition-matched record on restart.

A successful flush in this model establishes process restart behavior on this Mac. It offers no evidence about physical eMMC write ordering, endurance, power-loss protection, Falcon firmware behavior or recovery of stock Kindle software.
