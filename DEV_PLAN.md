# Zero development plan

**First release goal** — Open a local, DRM-free text EPUB, read forward or backward, jump chapters, change type size and resume at the same passage after sleep. Keep page turns responsive without wasting work between taps. The first runnable reader targets the Mac. The 2026 Paperwhite (PW7) is a conditional hardware target.

**Architecture decision** — Keep one portable Rust reader core and three ARM64 test environments. Use Linux for the first complete reader and keep the experimental microkernel as a measured alternative. Decide on a hardware OS after measuring the same workload with comparable services. A fast message round trip alone doesn't settle the choice.

## Current milestone · December 25, 2026

The first usable Mac reader is [a standalone HTML app](Zero.html) with the Rust cache compiled to WebAssembly. That lets us test reading and caching independently of board support. Linux remains the first **native** reader candidate. The microkernel remains an instrumented ARM64 research path.

### What shipped locally

- [x] Boot the microkernel and minimal Linux under QEMU. Isolate the two task stacks, check access to the pixel region, and validate replies across both guests.
- [x] Measure cache selection, draw time, display handoff, background preparation, simulated backlog and empty IPC separately. Add a Linux futex transport alongside sockets.
- [x] Keep the original workload. Add forward, reverse, jump and rapid-burst traces. Exercise independent page windows from 3 to 21 packed buffers. Count used, evicted and pending predictions.
- [x] Verify the direct-write packed renderer against an independent grayscale path. Test reverse navigation, chapter jumps, stale frame avoidance and one-use uploads. Archive raw case rows, probes, serial output, source hashes and ranges across six boots of each configuration.
- [x] Ship a desktop and mobile browser prototype with per-book anchors, text-only EPUB and TXT, table of contents, search, map, bookmarks, stats controls, reader themes, guest fixture and a wireless inbox helper. Include a script-free portable export.
- [x] Test 1,000 rapid changes and compare the final browser image with its requested cache entry. Test portrait and desktop widths. Audit dependencies and [native rendering options](docs/engines.md).

### Architecture subgoal · Evaluate a unikernel

- [x] Run a single-address-space ARM guest and the two-task kernel on matched inputs. Alternate boot order, compare median, tail and total work, and require matching frame digests.
- [x] Decide which configuration to carry forward. Include parser and radio isolation, display-driver work, power management, hardware compatibility and recovery. Keep simulated results separate from hardware measurements.

See the [unikernel decision and paired results](docs/architecture.md).

### Decision from the measurements

[New benchmark report](docs/measurements.md) · [Graphs](benchmarks/transport/comparison.svg) · [Original benchmark](benchmarks/qemu-baseline.txt)

The seven-slot Smart policy achieved 95% hits and 204 renders on the mixed trace. It meets the initial 85% and 211-render goals. It also did no speculative renders during the measured random jump trace. On the microkernel, a mixed turn took 30 µs at the median and 50 µs at p95. Both guest packages remain specific to the virtual machine. The tests do not establish a battery or panel speed improvement.

### Next development priorities

1. **EPUB fidelity and parser isolation.** Move parsing off the UI thread, enforce memory and time budgets, compare rbook with COSMIC Text against a reference reader, and validate five redistributable titles. Include bidirectional text, font fallback, oversized images, a long single chapter and malformed input. Recover after a failed worker without losing the current position.
2. **Interruptible work.** The prototype yields between speculative pages. Add row-level cancellation, explicit in-flight frame ownership, generation tags and delayed consumer tests. Track peak resident memory, cancellations and stale frames for a thousand reversals. Reject stale frames even after a font change.
3. **Power measurements.** Bound browser canvases by measured memory pressure, compare average work on a quiet host, rotate intra-boot policy order, and evaluate standby and energy on a supported board. Keep the simulator’s queue estimate separate from real interrupt timing.
4. **Hardware feasibility.** The [cross-generation comparison](docs/generations.md) and [ARM tests](benchmarks/hardware/qemu-panel.txt) cover source compatibility, pixel conversion and touch mapping. Next, compare the [eight-plate test](docs/panel-test.md) with a stock reader. Follow the [board checklist](docs/hardware.md) before any firmware work. The exact board, authorized alternate startup, independent recovery and a complete hardware port remain open.
5. **Release readiness.** Follow the [source checklist](CONTRIBUTING.md), pick a license, test real wireless transfers on physical devices, establish a private reporting channel and run a week-long reading trial. Verify progress across 100 sleep/wake cycles and interrupted writes before calling the reader ready for daily use.

## Hardware checklist and decision

1. **Confirm the board.** Record model, firmware and available public hardware documentation. Establish whether a supported application runtime or alternate boot path exists. PW7 support remains unverified. Keep the original installation intact.
2. **Prove recovery and basic I/O.** Before any persistent changes, require a documented recovery route for that exact board. Demonstrate storage, touch, E Ink updates, frontlight and battery reporting. If PW7 support remains unavailable, continue on the Mac and QEMU. An alternative E Ink board would be a separate validation target.
3. **Measure what the reader experiences.** Timestamp input, frame readiness, driver submission and completion. Use high-speed video for first visible change and settled text. Test partial and full refreshes with a fixed text/image sequence. Inspect ghosting after 100 turns.
4. **Measure energy separately.** Compare the same book, frontlight, radio status, temperature and turn cadence against the stock reader on the same hardware. Use an appropriate power monitor for energy per 100 turns and a separate eight-hour standby trial. Repeat each run three times. Track wake sources and distinguish runtime idle from deep suspend.
5. **Choose the stack.** Prefer Linux if it meets the budgets with functioning drivers. Promote the microkernel only when it supports equivalent I/O, isolation, recovery and sleep, and a repeatable hardware benefit justifies maintaining those drivers. Keep results for each board separate.

### Proposed hardware budgets

| Metric | Initial target | Measurement boundary |
|---|---:|---|
| Awake cached turn | p95 under 10 ms | Input received to display submission, excluding panel time |
| Visible page turn | At least as fast as stock at p95 | Physical tap to settled image with comparable ghosting |
| Memory | Under 64 MiB | Peak reader and service working set for a text EPUB, count shared pages once and report kernel memory separately |
| Idle | Zero recurring reader wakeups | Ten minutes on a static page, radio off |
| Energy | No increase over stock | Joules per 100 turns and eight-hour standby measured independently |

These are proposed engineering targets. QEMU answers questions about algorithms and correctness. Only a working board can validate the physical targets.
