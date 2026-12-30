# Drawing a native Zero page

The ARM32 Reading Room draws into a 1272 × 1696 grayscale frame. A dark
page now starts on black paper. The renderer complements the color of each
primitive, avoiding a second pass over all 2,157,312 pixels. The 15-step
alpha blend rounds to nearest, so complementing both inputs also complements
the output. KOReader supplies an already rendered image and retains its own
final inversion.

Rectangles and glyphs share a clipping routine. Glyphs use two four-bit
coverage values per byte, with no padding between rows. A clipped row can
start on the low nibble or end on the high one. The middle of the row skips
transparent pairs, writes solid pairs directly and blends mixed pairs.
Jackets expand both pixels from each byte. Library thumbnails use only the
high nibble on alternate rows. Title fitting stops at the first glyph that
would overflow and always returns a UTF-8 boundary.

## Measured draw work

These are **millions of simulated instruction equivalents per draw**.
The baseline was a frozen working copy before this display pass, including
the two-line Home title and the existing horizontal glyph clipping.
Both builds used Rust 1.90.0, the release `ram-shelf` profile, the same
locally generated atlas and the same three bundled EPUBs. Five runs of
each build gave identical averages at the precision shown.

| View | Distinct states | Before | After | Reduction |
| --- | ---: | ---: | ---: | ---: |
| Read, light | 58 | 6.858 | 4.087 | 40.4% |
| Read, dark | 58 | 17.776 | 4.087 | 77.0% |
| Home, light | 6 | 16.476 | 9.558 | 42.0% |
| Home, dark | 3 | 27.421 | 9.570 | 65.1% |

The uninstrumented ARM32 `.text` section shrank from 197,104 to 161,368
bytes. Keeping a single copy of the rectangle routine avoids duplicating
clipping and fill logic at many call sites. Static `.bss` stayed at 114,688
bytes. The renderer allocates no additional frame or glyph cache.

## Repeat the checks

Run from the InkLab root on a Mac with the [reader prerequisites](reading-room.md),
the local AO5 QEMU and cached Cargo dependencies.

```sh
export CARGO_NET_OFFLINE=true ZERO_SYNTHETIC_DTB=1
export CARGO_TARGET_DIR="$(mktemp -d)"
python3 -m unittest -v qemu.test_room.ReadingRoom.test_ink_pixels \
    qemu.test_room.ReadingRoom.test_navigation qemu.test_native_faults
python3 -m qemu.reader_trace > "$CARGO_TARGET_DIR/before.json"
# After the change, with the same fonts and simulator
python3 -m qemu.reader_trace --compare "$CARGO_TARGET_DIR/before.json"
```

The host tests check all foreground, background and alpha combinations,
66,846,720 packed pixels across widths 1–255, cover nibble order and UTF-8
boundaries. The navigation test compares every displayed RGB channel between
light and dark Home, Library and Read screens. Use the same
[trace](../qemu/reader_trace.py) on both revisions for the
[whole interaction measurement](kernel-iteration.md).

### Reproduce the isolated draw measurement

1. Use disposable source copies. Read `inklab::counter()` immediately before
   and after `s.draw(...)` in `src/bin/room.rs`. Log the difference and
   `inklab::frequency()` alongside the subsequent `ROOM` state. Keep hashing
   and serial writes outside the interval. For this run, 32-bit FNV-1a over
   the complete grayscale frame before submission matched in all 137 distinct
   states, including bookmarks and menus. Additional runs with Times New Roman
   Italic and Courier New as the body font matched in 133 and 149 states
   respectively.
2. Use the synthetic tree and RAM shelf from `qemu.reader_trace.measure`.
   Run the local QEMU 10.0.0 AO5 machine with TCG, `-display none`,
   `-serial stdio` and `-icount shift=0,align=off,sleep=off`. Supply serial
   keys directly so the extra timing lines do not interfere with the trace
   parser.
3. For each book send `r-` to start at the smallest size. For each layout
   of N pages, send `n` N−1 times, `d`, `p` N−1 times and `d`. Send `+`
   between sizes. The sample page counts were 8/10/16, 4/4/4 and 4/4/4.
   Finish each book with `bcttjhdhd`. Select the next book with `l2`, then
   `l3`, and quit with `q` after the last book.
4. Convert ticks to millions of instruction equivalents with
   `ticks × 1000 / frequency_hz` (13 MHz here). Take the median for each
   repeated state, then average the distinct states per view and polarity.
   Use unmarked pages for Read.

These estimates include the guest work inside the draw call. They exclude
the display transfer, journal, physical panel refresh and optical response.
Simulator instruction counts cannot predict hardware latency or battery life.

## How much of a frame changes?

A separate run used uninstrumented RAM guests with a static battery gauge.
At each page in each polarity, toggle the bookmark on and off. Sleep and
wake at the start of each pass and on each book’s Home screen. After each
confirmed frame, compare the active Y8 slot with DMA staging, then compare
each 1,272-byte row with the preceding frame. Use slot 1 during standby
and slot 0 otherwise.

All 410 frame hashes (SHA-256) and serial states matched across builds.
Staging matched the active slot every time. All 21 wakes restored the
pre-sleep frame exactly.

| Transition | Samples | Span from first to last changed row |
| --- | ---: | ---: |
| Toggle bookmark | 232 | 35 rows |
| Turn a page | 98 | 1,455–1,470 rows |
| Switch polarity | 18 | 1,696 rows |

Each bookmark toggle changed 724 pixels within x=1159–1181 and y=57–91.
Those 35 full-width rows contain 44,520 bytes. Two further checks show why
the key alone cannot determine which pixels to submit.

- Changing the simulated gauge from unavailable to 71% charging while
  bookmarking changed 1,621 pixels, extending the affected area to x=763.
- On a 49-page fixture with 48 saved bookmarks, the next attempt opened the
  Notebook warning. The change spanned 1,610 rows in both polarities.

The book reader still stages the complete frame. The sample reader’s partial
transfer starts at row 192, below the bookmark.
