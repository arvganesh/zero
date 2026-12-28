# Reading state in the AO5 simulator

Run these commands from the project directory on macOS.

```sh
python3 amaro.py reader --pick
python3 amaro.py reader
```

The first command chooses local EPUBs. The second reopens that selection on Home with the most recently selected book first. Choose **Read** or press **r** to continue at the saved native page. A new selection replaces the visible shelf and keeps previous books' positions. If a file moved, select it again with `--pick`, `--library DIR` or `--book PATH`. Use `--samples` to switch back to the bundled books.

The simulator saves the selected paths, recent order, library filter and sort, night mode, and each edition's native page, text size, opened flag and up to 48 bookmarks. A bookmark contains a page number for each of the three native layouts. KOReader saves its position, typeface, size, weight, line spacing, horizontal margins, bookmarks, highlights and notes. Supply any imported highlight JSON again on the next launch.

## Profiles and privacy

New profiles use `~/Library/Application Support/Zero/reader.sqlite3`. Existing installations continue using `~/Library/Application Support/InkLab/reader.sqlite3` so the rename preserves previous progress. It contains local paths, edition identifiers and reading history in a regular SQLite file. The unencrypted profile includes saved quotes, notes and book titles. Keep it private. The original EPUB and its artwork are separate. Use a separate directory for each simultaneous reader, or bypass the profile entirely.

```sh
python3 amaro.py reader --state-dir ./target/test-profile --samples
python3 amaro.py reader --no-state --book samples/Windfall.epub
```

`--no-state` neither reads nor updates the profile. The low-level Python function `amaro.reading_room` also defaults to no profile, keeping test runs independent.

Each book is identified by a digest of its EPUB bytes and native page records. Renaming or reordering books keeps progress. Changing the EPUB or reflowing its layouts with different fonts starts a separate entry so old page numbers cannot point into a different layout. Changing the selected text size in the reader is supported. Identical duplicates are distinguished by their occurrence order.

The optional [two-copy progress journal](journal.md) lets the native RAM reader choose its own recovery point. The rest of this page describes the standard profile.

## Storage and crash behavior

The Mac builds the same temporary card at each launch. With state enabled it writes an optional `INKSAVE1` extension in the spare space after the shelf index at byte 128 and each saved volume's metadata at byte 2048. The guest checks the order is a permutation and validates page and anchor ranges against the volume before use.

The reader sends one complete `INKSAVE1` or `INKVIEW1` UART line after each screen update. The host validates the fields, commits changed values in a single synchronous SQLite transaction and then forwards the usual `ROOM` status. An incomplete line leaves the last completed checkpoint intact. A crash between drawing and the commit can lose that last interaction. State lives on the simulator host. The guest does not need writable storage or a new system call.

## KOReader locations

For each edition the bridge commits a `ZEROKO1` record on a page or type change. It contains page number, page count, font size and up to 256 bytes of CREngine document position. The Mac stores it separately from the native record and restores it at byte 3072 of the volume header. On the next launch KOReader reapplies the font and resolves the document position. Page number is the fallback for an unavailable or oversized position. Only data passes through this interface. No KOReader sidecar scripts are imported.

## Focus preferences

[Focus](reading-room.md#full-screen-and-page-turns) saves one set of controls for all KOReader books in a profile. A new profile starts with a pinned toolbar, right-side taps and leftward swipes to advance. Each change saves immediately, even while the panel is open. To restore the defaults, choose **Pinned**, **Right** and **Left** in that order. With `--no-state`, changes last until you close the simulator.

Each complete `ZEROFOCUS1` UART line carries a decimal number. The host validates three two-bit fields before replacing the SQLite key `focus`. A missing key uses zero. The guest reads this value from `/zero-focus` at service startup. Interrupted lines leave the last saved value intact.

| Bits | Setting | 0 | 1 | 2 |
| --- | --- | --- | --- | --- |
| 0–1 | Toolbar | Pinned | Auto hide | Full screen |
| 2–3 | Tap for next | Right | Left | Off |
| 4–5 | Swipe for next | Left | Right | Off |

A value of 3 in any field or any bits above bit 5 are invalid. The simulator keeps typography and the reading position separate for each edition. When the page height changes, KOReader reflows the book and uses its document position to resume.

## Export the notebook

Run these commands from the project root. Use a new filename for each export you want to keep. Add `--state-dir DIR` to export a different profile.

```sh
python3 -m qemu.notebook > Zero-notes.md
python3 -m qemu.notebook --format json > Zero-notes.json
```

Exports include all editions with saved entries in this profile. JSON keeps the document positions, quote, chapter, timestamps and note. Markdown groups bookmarks, quotes and notes by title. Use the JSON file with `--koreader` for a snapshot of unique matching quotes in native Text view. That importer does not recreate KOReader bookmarks.

The service publishes a complete `ZERONOTES1` snapshot when annotations or layout change. The Mac validates the fields and replaces one edition’s notebook in a SQLite transaction. Only that edition’s validated JSON is staged in the temporary guest on restart. The notebook limit is 256 KiB per edition, including text and positions. If the limit is exceeded, the previous save remains intact. Remove entries until the warning clears. Use **Zero** to return home or **q** to quit normally after editing. A force quit can interrupt a pending change.

## Verification

```sh
python3 qemu/test_persistence.py -v Profile
INKLAB_TEST_KO=1 python3 qemu/test_persistence.py -v ColdBoot
INKLAB_TEST_KO=1 python3 qemu/test_focus.py -v
```

The host tests exercise malformed input, a truncated frame, an interrupted SQLite transaction, edition identity and UART forwarding. The cold boot test uses two separate QEMU processes and temporary profiles. It changes both books, bookmarks a page, changes preferences, kills QEMU, renames a book, reverses the shelf and checks that reading resumes and the same bookmark can be removed.

## Reading stats and vocabulary

With `--ko`, tap the book title and choose **Reading stats**, or press **i**. Zero counts time with the book visible, pausing for menus and standby. A forward turn of one page after 2 to 120 seconds of reading contributes to the average pace. Chapter and book estimates use that pace and the pages remaining in the current layout.

Press and hold a word and choose **Save word**. Each edition can hold 48 words of up to 64 UTF-8 bytes each. In **Reading stats**, tap a word to return to its passage, tap **Learning** to mark it **Learned**, or tap the cross and confirm **Remove**. Zero saves the original page and up to 256 bytes of document position so it can find the passage after reflow. It falls back to the original page when the position is unavailable.

The local profile stores words and reading totals separately for each edition. Zero sends a `ZEROLOG1` checkpoint after vocabulary changes, forward turns and leaving the page, plus every 15 seconds while reading. An abrupt shutdown can lose time since the last checkpoint. With `--no-state`, the log lasts only for this simulator run. Run `INKLAB_TEST_KO=1 python3 qemu/test_insights.py -v` for the profile and touch tests.
