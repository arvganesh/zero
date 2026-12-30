# Zero reader · ARM32 port

Use the sibling workspace’s `Zero-designs/reader.html` and `reader-journeys.md` as the interaction reference. The native reader still opens a dashboard, keeps its toolbar visible and seeks on any bottom tap. Port the native reading path first. Keep KOReader’s own controls separate.

## P0 order

1. **Route input before changing the artwork.** In `src/bin/room.rs`, share bounds between `read_book`, `State::tap` and drawing. Give the active panel first refusal. On Read, check the bookmark corner before top controls, bottom settings and the 32/36/32 previous/controls/next split. Space opens controls. Commit once on release. Reject canceled gestures, vertical drags and holds over 600 ms. Remove invisible legacy targets, including the light shortcut. Preserve wake handling in `src/bin/power.rs`.
2. **Draw only the active surface.** In `room.rs` and `room_ink.rs` under `src/bin`, leave text, percentage and an optional folded bookmark on Read. Reveal the slider and controls on demand. The circle opens the menu. Home is a framed title, author, percentage and separate circle. Tapping the jacket resumes. Route Library through `room_library.rs`. Back pops one level, Done returns to Read. Keep saving failures visible and device actions reachable.
3. **Restore the right place.** Start ordinary native sessions on Read after shelf restore. Keep the Home-only boot acknowledgments in `room.rs` intact for watchdog profiles. Save a per-book return anchor before a committed jump. Slider labels and canceled previews must never seek. Distinguish marks sharing a page and reserve 100% for advancing past the end. Preserve display confirmation before checkpointing.

**Format dependency.** `qemu/room.py` precomputes three layouts. `room.rs` stores three page numbers per anchor. Exact passage recovery across the prototype’s typography options needs stable text offsets and compatible changes to `room_state.rs` and `room_journal.rs`. Test old saves before expanding the format.

## Acceptance

Compare `node Zero-designs/check-journeys.cjs` from the workspace with QEMU taps and scanout in `qemu/test_room.py` (`test_navigation`, `test_pagination`, `test_ink_pixels`). Update old dashboard coordinates together with the input routes. Check both polarities, no turn through a panel, no accidental night toggle, and return after resize. Exercise startup in `qemu/test_ram_guest.py`, wake in `qemu/test_power.py` and interrupted saves in `qemu/test_retained_guest.py`. Verify the same words after restart, not just a page number.
