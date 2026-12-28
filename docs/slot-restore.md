# Restoring the relocated reader after a failed trial

In the amaro32 simulator, Zero can now recover from a failed trial using a separate copy of the reader in retained RAM. The [simulated ROM](../qemu/slot_rom.rs) selects, copies and verifies the image on each boot. A watchdog can start that process again even if the first ARM32 instruction stalls. The Mac supplies the initial bytes once. No QEMU loader device reloads the reader on reset.

**This does not restore Kindle firmware.** The fallback is the [high RAM Zero reader](high-ram.md). Both sources disappear on loss of RAM. The experiment relies on a synthetic reset ROM, a virtual watchdog, known RAM ownership and QEMU's reset behavior. None of these establishes a reversible boot on a PW7. Keep the physical device unchanged.

## Run the checks

Use the [AO5 simulator prerequisites](../qemu/README.md) on the development Mac. The first command uses the saved tree and Linux resource list. It runs headlessly in disposable directories. No Kindle connection or disk image is needed.

```sh
python3 -m qemu.slot_trial
```

The following tests use a generated device tree and the bundled sample book. One map comparison also runs when the private capture is present.

```sh
mkdir -p target
rustc --edition 2024 --test -Dwarnings qemu/slot_logic.rs -o target/slot-tests
target/slot-tests
python3 -m unittest -v qemu.test_slot_map qemu.test_slot_watch qemu.test_slot_trial
```

In the [readiness report](zero-readiness.json), compare `slot_restore.reader_sha256` with `high_ram.reader_sha256`. The full rehearsal requires them to match. The earlier [one-attempt diagnostic](boot-once.md) uses a smaller test program and QEMU loader devices. This test runs a full reader candidate and can observe an interrupted copy before the candidate starts.

## What the ROM owns

The [host validator](../qemu/slot_map.py) checks the ARM32 ELF, the Linux resource map, device tree reservations and the packed shelf. Each source contains the initialized load segments in a zero-filled 3 MiB window. The test starts the active 30 MiB area filled with a recognizable byte pattern and leaves the first 48 MiB bank full of test data. Addresses below are specific to the simulator. End addresses are exclusive.

| Start | End | Role |
| --- | --- | --- |
| `0x44000000` | `0x44080000` | Device tree slot |
| `0x45800000` | `0x45820000` | Request, selection history, ROM stack and guards |
| `0x46000000` | `0x46300000` | Active image, with ARM32 entry at `0x46008000` |
| `0x46300000` | `0x47e00000` | 27 MiB of task, frame, DMA and unused working memory |
| `0x48000000` | `0x49000000` | Shared shelf |
| `0x49000000` | `0x49300000` | Audited fallback |
| `0x49400000` | `0x49700000` | Trial reader |
| `0x49800000` | `0x49808000` | Reader journal, unused in these twelve cases |

The [selection logic](../qemu/slot_logic.rs) checks the entire fallback, tree slot and shelf against CRC32 values fixed in the generated simulator ROM. CRC32 detects accidental damage and provides no authenticity guarantee. The request holds a marker, candidate checksum and their complements. It supplies no addresses or lengths. The ROM invalidates the marker first, clears the remaining words and reads back the result before considering the candidate. It checks all 3 MiB of the chosen copy and verifies the cleared 27 MiB work area before entering the reader. The candidate and fallback share the same tree and shelf. Damage to either shared input stops both paths.

## What counts as recovery

The [observer](../qemu/slot_watch.py) checks for an initially paused CPU at the ROM entry and no attached disks. It compares the CPU instruction at each deliberate stall, the watchdog event, reset reason, independent expiration counter and completed ROM decisions. A timeout or a silent console alone cannot pass. The [trial](../qemu/slot_trial.py) maps simulated RAM read-only on the Mac during execution. It compares both source images, the first bank, stack guards, tree and shelf at each checkpoint. It checks the selected executable and a private marker to distinguish the test reader from its fallback. Writes restored between snapshots may escape detection.

| Case | Expected result | Watchdog resets |
| --- | --- | --- |
| No request, torn request or changed candidate | Select the fallback immediately | 0 each |
| Healthy candidate | Run the trial once with the request cleared | 0 |
| Candidate waits on its first instruction | Observe the wait and a clean work area, then start the fallback | 1 |
| Candidate loops after displaying page two | Observe the exact branch and trial marker, then start the fallback without that marker | 1 |
| Reset after clearing the request marker | Observe three residual words. The next boot recognizes a torn request | 1 |
| Reset after copying half the image | Verify the first half against the trial and the untouched second half against the original pattern. The next boot replaces the partial image | 1 |
| Damaged fallback, tree or shelf | Remain in the ROM without changing the execution window or accessing peripherals | 0 each |
| Changed bit between copy and readback | Detect the altered destination and stop in the ROM before ARM32 execution | 0 |

Three separately compiled diagnostic ROMs interrupt request clearing, interrupt the copy or flip a destination bit. The ordinary ROM has none of these hooks. A reset during the ROM can occur before any decision is published. The report lists completed decisions separately from the observed resets.

Each running reader must display Home, open the sample, move to page two, add a bookmark, sleep and wake to the identical marked page. The fallback opens at Home. The post-reset reading test creates a new bookmark. The separate [warm-reset progress test](retained-progress.md) checks whether an existing bookmark survives in retained memory. The simulated deadline expires at most once per machine. It cannot demonstrate recovery from a second failure, a cold power loss or a physical watchdog fault.
