# What the page-turn numbers mean

The recommended default for this experiment is **Smart with seven packed buffers**. On the mixed trace, it reused 228 of 240 pages, drew 204 and left one prediction pending. Three grayscale buffers with fixed next-page prediction reused 216, drew 228 and left one prediction pending. Seven packed frames need 1.77 MiB of active pixel storage compared with 6.08 MiB. The VM still reserves 6.08 MiB so one binary can exercise every case.

## Follow one turn

1. The trace requests a page. Read the ARM virtual counter and look up the page number modulo the slot count.
2. On a hit, reuse the finished pixels. On a miss, draw fixed-layout bitmap text. Packed pixels use one bit per pixel and preserve black/white values exactly. Antialiased text and images need separate quality testing.
3. Send the slot to the display task. Bit 7 identifies packed frames. The consumer samples every 1,009th pixel and replies with a digest. Record the time. This is the end of the measured turn.
4. Prepare any forecast pages before starting the next request. Include that time in **mean work**. It is elapsed time, including blocking, not CPU cycles or energy.

## Results from the transport run

Each number below is the median of six per-boot measurements, rounded to microseconds. Both columns in each pair use the same guest and the same trace. Lower is faster. The comparison changes both the format and the cache, so it cannot identify the effect of either change alone.

| Guest | Median wait, old → Smart | p95 wait | Mean work | Empty round trip |
|---|---:|---:|---:|---:|
| Microkernel | 105 → 30 | 1,025 → 50 | 1,029 → 176 | 11 |
| Linux, Unix socket | 332 → 223 | 717 → 343 | 763 → 344 | 200 |
| Linux, futex | 273 → 160 | 663 → 268 | 720 → 276 | 145 |

The two Linux entries run the same executable with a different transport. The futex version places a message and answer in shared atomic storage. It sleeps on a state word and wakes the other process after publishing. No polling loop runs during a wait. The microkernel uses a supervisor call and switches directly to its single peer. This is a comparison of three specific paths.

**Why seven?** It is a convenient budget for short reversals. A symmetric three-page window got the same 228 hits as a symmetric 21-page window in the mixed trace, but drew 264 vs. 420 pages. Wider windows did extra work after jumps. A seven-slot fixed-ahead cache also reached 228 hits and 204 renders. Smart's advantage becomes clearer on backward reading and random jumps. It remembers a run's direction over a single jump, stops forecasting after repeated jumps and reverses with the reader.

**Where did the rendering gain come from?** The initial packed implementation copied two rows after expanding a glyph. The newer path emits three identical scanlines directly. Median microkernel render time for the packed-only probe changed from 303 µs in the [first series](../benchmarks/first/probes.csv) to 155 µs in the [six-boot series](../benchmarks/transport/probes.csv). These are different runs. The renderer uses intentionally simple fixed glyphs. Nothing here measures EPUB layout or third-party engines.

## Audit trail

The transport and paired architecture manifests point to [pre-reader copies](../benchmarks/pre-reader/) of Cargo.toml, Cargo.lock and src/packed.rs. These three files changed when the host reader joined the workspace. The archived copies came from the earlier source ZIP and match the original SHA-256 values. All measurements and digests are unchanged. To reconstruct the original build, overlay those files at the same relative paths in a clean project copy. The [reader snapshot test](../tests/test_reader_snapshot.py) checks that the original code and guest package versions remain intact.

| Snapshot | Scope |
|---|---|
| [Original](../benchmarks/qemu-baseline.txt) | Original 8-bit prototype, before instrumentation |
| [First](../benchmarks/first/summary.json) | 5 boots each, direct-mapped policies and packed row copies |
| [Intermediate](../benchmarks/current/summary.json) | 5 boots each, direct writes, early Smart version that reset the streak too soon. Retained as a development snapshot. |
| [Corrected](../benchmarks/verified/summary.json) | 5 boots each, correction verified with unit tests |
| [Transport](../benchmarks/transport/summary.json) | Final 6 boots each of three configurations, including the new Linux mailbox |

QEMU TCG uses one Cortex-A72 virtual core and 128 MiB RAM. In the final matrix each boot runs 37 cases of 16 warmup and 240 measured turns, plus five independent probes with eight warmups and 96 measurements apiece. Guest start order rotates across rounds. The within-guest ordering is deterministic and varies by trace, so there may be residual order effects. Counters reset after warmup without evicting warm pixels. The used, wasted and still resident categories partition the predictions made during measurement.

The mixed trace loops a forward run, two backwards steps, recovery and a jump. Forward and backward traces are monotone. Random requests are deterministic, seeded at 73. Bursts simulate eight arrivals 0.5 ms apart then a 20 ms gap. Backlog is calculated from measured elapsed work, and predictions stop while behind. This models a queue, without real input interrupts or mid-render preemption. Fractional medians across six runs are possible. Marginal percentiles and marginal medians do not add. At 95% hits, p95 falls near the boundary between hits and misses, so inspect p99 and ranges as well.

The exact [CSV](../benchmarks/transport/cases.csv) includes component times in nanoseconds. The chart rounds to microseconds. The [runner](../run.py) checks the full result matrix, accounting identities, mixed golden digest and agreement within each trace. The [audit tests](../tests/test_benchmark.py) reconstruct both CSV files and reported medians from serial logs. Host tests independently compare every pixel across all 26 fixture line rotations. QEMU's sparse signature alone cannot prove pixel equality.

## Power and physical latency

Working less is a hypothesis about battery savings. The browser uses bounded cache slots, idle callbacks that stop when predictions finish, cancellation on navigation, and no periodic reader timer. Repeated random jumps can be especially wasteful for a fixed next-page policy. A display driver and power instrument are needed to test energy per 100 turns, wakeups and overnight standby. For an optical test, use equal lighting, identical content and settings, measure tap to first change and settled page, and inspect ghosting after repeated refreshes. See [the board checklist](hardware.md).
