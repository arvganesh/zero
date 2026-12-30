# Zero kernel implementation plan

This iteration targets the ARM32 QEMU reader and the shared Rust page cache. The baseline is commit `2fddbb2`. Keep the existing service boundaries, panel ownership rules and touch targets.

## Work assignments and acceptance checks

| Owner | Change | Acceptance check |
| --- | --- | --- |
| Cache subagent | Compute a page's slot once and stop looking past either book edge. | Match the baseline's selected pages, slots and hit counts across all six policies. Test the largest allowed page number. |
| Reader design subagent | Wrap long Home titles, size the reading button to its text, show resume progress and draw only the visible page edges behind the cover. | Inspect a short title and a two-line title in QEMU. Verify navigation and book switching. |
| Kernel lead | Skip reader and hash tasks during device interrupt dispatch. Clip glyphs horizontally once and skip fully transparent pixels. | Run scheduler recovery, including watchdog, preemption and driver restart checks. Compare reading frames byte for byte. |
| Integration lead | Exercise the changes together with the synthetic AO5 fixture. | Verify the sample shelf, reading, night mode, touch navigation and pagination. Keep the private capture as the default for existing tests. |

## Repeat the checks

Run from the repository root on the development Mac with the [AO5 emulator](../qemu/README.md), Rust targets, cached dependencies and `dtc` installed.

```sh
cargo test --locked --offline --workspace
ZERO_SYNTHETIC_DTB=1 CARGO_NET_OFFLINE=true python3 -m unittest \
  qemu.test_scheduler qemu.test_room qemu.test_ram_guest qemu.test_ram_shelf \
  qemu.test_native_faults qemu.test_power qemu.test_touch_trial qemu.test_startup_wait
```

The flag selects a temporary device tree for the scheduler, reading room, power and cross-storage tests. RAM guest tests already build their own fixture. Tests that require the saved hardware map or optional KOReader setup retain their own prerequisites. Inspect the screen captures in `target/amaro/room-screens/`.

## First measurements

Local optimized Mac microbenchmarks used alternating baseline and modified runs. Cache timings are medians of 15 runs of 200,000 mostly forward turns with seven slots and full prefetch, excluding rendering. The glyph test used 11 runs of 20 draws of 36 text rows, including clipped text. These measurements isolate CPU work and do not predict panel latency.

| Workload | Baseline | Modified |
| --- | ---: | ---: |
| Symmetric cache | 5.44 ms | 4.29 ms |
| Directional cache | 5.39 ms | 3.86 ms |
| Smart cache | 2.44 ms | 2.34 ms |
| Glyph drawing | 27.67 ms | 22.09 ms |

A separate comparison covered 1,440,000 turns across ten window sizes and six book lengths. No cache decision differed. QEMU scanout matched the baseline byte for byte on the first page, second page and second page in night mode. The Home screen changed intentionally. The ARM32 RAM shelf release ELF grew by 4,096 bytes, from 1,114,580 to 1,118,676 bytes.

## Second pass

Two agents worked in parallel on scheduler and input handling, and on the display path. The comparison starts from the working tree **after** the first measurements above. It includes the new Home layout and the first round of cache and text improvements.

- The [scheduler](scheduler-traces.md) skips redundant timer control writes and updates the two panel interrupt lines in a single distributor write. The dedicated interrupt test records real QEMU register traffic.
- The [renderer](reader-rendering.md) clips once per shape. It reads pairs of packed pixels and applies the night palette as it draws. This saves a full pass over 2,157,312 pixels in dark mode.
- The integration test checks that bookmarks and the current page survive suspend, resume and switching between the RAM and virtual card profiles. Both profiles use a temporary local shelf.
- The standby test now sets a four-byte receive trigger on the emulated UART. This keeps QEMU from jumping 120 virtual seconds between deliveries of an already queued input burst. All 40 repetitions passed with the original deadline assertions. This fixture affects only the test.

### Combined results

| Measurement | Before this pass | After this pass |
| --- | ---: | ---: |
| Guest instructions across 37 actions | 543,487,274 | 259,199,411 |
| ARM32 RAM shelf release ELF, bytes | 1,118,676 | 1,081,812 |
| Timer register writes on the separate five-page trace | 2,416 | 301 |
| Interrupt distributor writes on that trace | 173 | 133 |

Five consecutive comparisons produced the same 52.3% reduction in guest instructions. The initial screen and all 37 subsequent frames matched byte for byte, with identical navigation states. The scheduler and renderer measurements overlap in the combined trace, so the individual percentages should not be added.

The final workspace run passed 25 Rust tests. Of 46 checks in the Python command above, 41 passed and five required the optional KOReader service. A proposed change to prioritize touch over serial input could turn one extra page on a queued cover close. It was discarded. The retained regression test verifies cover priority while a page transfer is underway.

### Timing with a simulated refresh

For a separate wall-clock check, alternate the earlier and revised RAM guests, reversing their order on every round. Run the same 37 actions with the stock emulator clock, without screen captures, and set `-global amaro-hwtcon.refresh-ns=100000000`. Time each command from sending the input to receiving its complete `ROOM` serial line. Exclude boot. The serial line follows display confirmation and checkpoint handling.

| Host time with a 100 ms simulated refresh | Earlier median | Revised median | Earlier p95 | Revised p95 |
| --- | ---: | ---: | ---: | ---: |
| All actions | 150.9 ms | 142.9 ms | 211.2 ms | 197.0 ms |
| Day page turns | 145.1 ms | 141.7 ms | 193.2 ms | 178.0 ms |
| Night page turns | 155.3 ms | 142.2 ms | 283.6 ms | 196.6 ms |

Each build ran 24 times, giving 888 observations per build, including 120 day and 144 night forward or backward turns in Read. Every state matched. Host scheduling and concurrent work affect these timings. The fixed refresh accounts for much of each interaction. These results do not predict a physical screen's response time.

### Comparing builds

Run the [reader trace](../qemu/reader_trace.py) before and after a change with the same simulator, fonts, sample books and release settings. The command creates an isolated synthetic device tree and shelf. It requires neither a physical device nor a saved capture.

```sh
export CARGO_NET_OFFLINE=true
reference="$(mktemp)"
python3 -m qemu.reader_trace > "$reference"
# Rebuild with the proposed source changes using the same trace tool.
python3 -m qemu.reader_trace --compare "$reference"
```

The trace opens the book, turns pages, toggles bookmarks, visits Contents and Notebook, changes type size and polarity, and resumes by touch. It checks the complete RGB scanout and serial reader state after each action. Guest instructions are counted from the first Home frame through the final Home frame. Boot, host screen capture, and physical panel latency are outside the measurement.

## Next experiments

1. **Kernel lead** — Measure wake-to-dispatch time in QEMU for touch and panel completion. Track median and p95 over the same input trace before changing scheduling priorities.
2. **Renderer agent** — Use the [measured dirty rows](reader-rendering.md) to assess partial updates. Include the bookmark limit, where the action opens Notebook and needs a full frame.
3. **Design agent** — Test the Home layout with an unbroken title, accented names, missing authors and 100% progress. Keep the primary action above the Chapters touch region.
