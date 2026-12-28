# Native progress recovery

Use the [guest-managed sector journal](cold-progress.md) to test cold restarts with a private simulated storage device. For the diskless fallback experiment that keeps checkpoints entirely in guest RAM, see [Reading through a warm reset](retained-progress.md).

Use the optional journal to test interrupted saves in the ARM32 RAM reader. The default [SQLite profile](persistence.md) and KOReader keep their existing behavior.

```sh
python3 amaro.py reader --ram-shelf --samples --journal-dir "$HOME/Zero Journal"
```

Read a few pages, add a bookmark with **b**, then quit with **q**. Run the same command and press **r** to resume. To use your own books, replace `--samples` with `--library "$HOME/Zero Library"`. Select the same books each time. You can rename a file or reorder the shelf.

If **Saving disabled** appears, you can keep reading. Make a note of your position before quitting. Check available space and access to the journal folder, keep both files, then reopen the same books. A save that timed out may have reached disk. On restart Zero reads both slots and chooses the newest valid checkpoint.

Choose a separate private local directory. Zero creates it with mode 0700 and locks it for one reader at a time. Files are private, unencrypted and named by edition digest. Keep both copies together. The edition identifier covers EPUB bytes, the page layouts and the duplicate occurrence. A changed edition starts fresh.

This mode saves page, text size, night mode, opened status and up to 48 bookmarks with their locations in all three layouts. Night mode is per book. Library selection, sorting, collections and imported highlights are session-only. For KOReader notes, highlights and reading history, continue using the standard profile. The two stores are independent.

## Full storage and interrupted saves

If the Mac reports a full journal or an exceeded quota during setup, Zero opens the books using the available copies. The terminal warns immediately. The first edit or page turn that needs a save brings up **Saving disabled**. Further progress stays in memory for all books until you restart. Keep the files together, note your page, free some space and reopen Zero.

This fallback needs an accessible private profile and enough room for the simulator itself. It covers allocation failures inside the journal. The launcher still rejects unexpected links, permissions, unreadable files and invalid file lengths. The [cold reader](cold-progress.md#read-when-saving-is-unavailable) offers an explicit `--read-only` mode for existing profiles.

The [ten-boot test](../qemu/space_trial.py) ran the ARM32 reader against disposable journal files. It injected short writes, full storage and a quota limit on the Mac. The [saved results](space-recovery.json) include each starting generation and the checksums of the screens and copies.

| Launch | Event | Result |
| --- | --- | --- |
| 1–2 | A first bookmark save stopped after 64 bytes. A different first save then stopped after 54. | No stale bookmark survived the retry. |
| 3 | Open, turn to page 2 and bookmark it | Generation 3 confirmed |
| 4 | On a copy with just one valid slot, quota prevented creating its peer | Page 2 and the bookmark reopened. Reading continued without saving. |
| 5–6 | On the original pair, a full volume rejected a write, then another attempt stopped after 64 bytes | Generation 3 stayed intact. |
| 7 | All page 3 bytes reached the Mac, but the sync failed | Zero reported an unconfirmed save. The bytes remained readable. |
| 8 | Sync of the recovered page 3 copy also failed | Both files stayed unchanged. |
| 9–10 | Sync succeeded, the reader saved page 2 again, then restarted | Generation 5 reopened with the original bookmarked screen. |

In launches 4–7 the warning survived a cover close and reopen. Turning forward and back left the journal untouched. A separate [two-book test](../qemu/test_journal_boot.py) exhausted quota while loading the second book. Both books reopened with their saved positions and bookmarks.

## Recovery contract

The [guest](../src/bin/room_journal.rs) receives both unmodified slots in each book header before entering Home. It runs the [Rust decoder](../src/journal.rs) and emits one new block when the state changes. A redraw, sleep or wake alone emits nothing. Generation 1 uses slot 0, generation 2 uses slot 1, then the two alternate. A complete block includes its own edition identifier, generation, state and CRC-32.

- If only one copy is valid, resume from it. The next changed state replaces the damaged copy.
- If both are valid, the generations must be adjacent. Use the newer one.
- An empty pair or an identifiable interrupted first save starts at the beginning.
- If neither is recoverable, or the generations conflict, show a saving-disabled warning and leave both files untouched. A saturated counter also disables further saves.
- The [Mac transport](../qemu/journal.py) checks the complete serial line, edition, next generation, slot, layout bounds and checksum independently. It compares the current files with the loaded pair before updating the inactive slot. It checks file identity and length as well as content, requests a sync, reads the block back and rechecks the files before acknowledging.

Before the first change to a recovered book, Zero syncs and rechecks the newest complete record. A previous process may have left that record in the Mac's cache after a failed sync. If this check fails, the older copy stays untouched. With a recognizable interrupted first record and a blank peer, the host resets and verifies the unfinished slot before retrying. This prevents a shorter retry from inheriting old bookmark or checksum bytes.

### Interactive save order

1. The display must report a completed refresh before the guest can request a checkpoint. The page can appear while the save is pending.
2. The guest sends one request and waits for the matching reply before reporting the new screen or dispatching the next input. A queued cover close therefore waits for a decision.
3. A matching success reply advances the saved state. A storage error, stale reply or three-second guest timeout disables writes for every book in this session. The reader redraws the warning and continues to accept input. A late reply cannot restart saving. A malformed request stops the host session.

The interactive launcher uses the shelf marker `ZEROACK01`. Requests carry `ZEROJNL2`, a session sequence starting at 1, the zero-based shelf index and one hex-encoded block. The guest clears an aligned 32-bit reply word in shared simulator RAM at `0x40400010` before each request. The host replies with the sequence and sets bit 31 on failure. The battery gauge has a separate word at `0x40400000`. These addresses belong to the QEMU reader task. This protocol does not access a physical storage controller.

The original `ZEROPAIRS` batch fixture still uses one-way `ZEROJNL1` frames to replay interrupted writes after the emulator exits. Both transports share the same on-disk format.

### Block format

The first 508 bytes contain `ZEROJNL1`, a little-endian 64-bit generation at byte 8, a 32-byte edition key at 16, a little-endian page number at 48, four bytes for size, opened, night mode and mark count at 50, and up to 48 triples of little-endian page numbers at 54. Unused bytes are zero. The final four bytes hold the little-endian CRC-32. This detects accidental damage and provides no authentication.

## Verification

```sh
cargo test --offline --locked --lib --features ram-shelf journal
python3 -m unittest qemu.test_journal qemu.test_journal_boot qemu.test_commit_trial qemu.test_persistence.Profile
python3 -m unittest qemu.test_low_battery.LowBattery.test_confirmed_save_across_critical_warning
python3 -m qemu.journal_trial
python3 -m qemu.commit_trial
python3 -m qemu.space_trial
```

The [three-boot rehearsal](../qemu/journal_trial.py) needs the saved AO5 tree and emulator. It writes just the first 64 bytes of the fourth update over the older generation in a disposable directory. On the next boot the ARM32 reader recovers page 2 and its bookmark. Removing that bookmark and changing night mode verifies the recovered state remains writable on a third boot. The [cold boot tests](../qemu/test_journal_boot.py) also kill a live guest and exercise renaming, reordering, truncation and two corrupt copies. A separate SQLite test terminates a process inside a notebook transaction and simulates a full database.

The [confirmation rehearsal](../qemu/commit_trial.py) spans four cold boots. It queues a cover close during a pending save, compares the page before sleep and after wake, injects a storage error and a missing reply, and checks that only the reader header changes on failure. A separate launcher test delays a successful reply past the deadline and checks recovery after switching books. The low-battery test injects a stale reply after a warning and a charging event.

Only the Mac writes files. These trials establish the reader's recovery decisions on the supplied bytes. They cannot establish physical power-cut durability, eMMC cache behavior or independent recovery from a failed boot.
