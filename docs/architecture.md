# Would a unikernel make sense for Zero?

**Use direct calls inside the trusted renderer. Keep separate protection for imported books and wireless input.** The single-address-space prototype won each boot pair on the mixed trace. It saved about 17 microseconds of median software wait per turn. That is 0.017 milliseconds, roughly 0.17% of our proposed 10 ms budget for input to display submission. Whether a person would notice any difference depends on actual hardware and panel behavior.

![QEMU comparison](../benchmarks/architecture/comparison.svg)

## What changes on a page turn?

In the [two-task guest](../src/bin/micro.rs) the reader prepares pixels, uses SVC to hand the buffer number to the display task, then waits for a second switch carrying the result. The display task sees the shared frame through a read-only mapping.

In the [unikernel-style guest](../uni/src/main.rs), a single program runs in one privileged address space. It calls the display routine directly with a Rust borrow of the frame. There is no process switch. Both implementations read the same sparse pixel samples and return a digest. This is a small experiment with the single-address-space design described by [Madhavapeddy et al.](https://dave.recoil.org/papers/final/asplos2013.pdf). It has no production filesystem, wireless stack, EPUB engine, power management or E Ink driver.

## Results

These are medians across six boots per guest. The paired saving column takes the median of differences within each pair. This can differ from subtracting the two column medians.

| Smart, seven packed slots | Microkernel | Single address space | Median paired saving |
|---|---:|---:|---:|
| Mixed median wait | 23.01 µs | 6.00 µs | 17.01 µs |
| Mixed 95th percentile wait | 55.50 µs | 22.50 µs | 30.49 µs |
| Mixed mean work including prefetch | 136.59 µs | 117.24 µs | 19.64 µs |
| Mixed mean display handoff | 23.93 µs | 6.06 µs | 17.87 µs |
| Random jump median wait | 152.00 µs | 127.00 µs | 25.00 µs |

- **Cache behavior stayed constant.** Both guests reused 228 of 240 mixed requests and drew 204 pages including prefetch. Jumping to a random page usually required a fresh render, reducing the relative gain.
- **Timing varies.** The mixed median savings ranged from 17.01 to 18.00 µs, while the p95 savings ranged from 19.01 to 78.00 µs. A preliminary six-pair run, before swapping the sub-resolution empty call for the jump comparison in the plot, gave 23.5 versus 6.0 µs for median wait. The earlier three-guest report reflects another measurement session. Compare guests within the same run.
- **The timer cannot resolve every empty call.** A zero in the raw direct ping median means the sampled counter did not advance. The six separate batches of 8,192 calls give about 22 ns per direct ping including loop overhead. They measure no page work.
- **Memory and energy need hardware measurements.** Both ELF files measured 131,424 bytes, with the same 128 MiB VM setting and 1.77 MiB active packed frames. File size and configured VM memory do not predict peak RAM. Elapsed guest time does not establish energy consumption.

## Design decision

For a fixed book appliance with only trusted pages and no network, the smaller execution model is attractive. For a reader accepting arbitrary EPUBs, a parser defect or network bug in this prototype would have the privileges of the whole system. The two-task experiment isolates frame access but has no parser sandbox or recovery service either. Neither QEMU target can start the PW7.

For the first full native application I would keep Linux as the hardware integration candidate where supported drivers are available. Give a restricted worker responsibility for imports, pass bounded content to a reader process, and use direct calls for layout, cached rendering and frame preparation within that process. Retain a small controller boundary and wait for a confirmed release of each staging buffer. Test deep sleep, reliable wake, idle power, cleanup on worker failure and actual page latency before choosing a custom OS. See the [device evidence](hardware.md).

## Reproduce

Run `python3 compare_arch.py` from the project directory. The script uses QEMU virt, one emulated Cortex-A72 core, TCG, no network and the same virtual counter. It alternates guest order and measures 37 configurations per boot with 16 warmup and 240 timed turns each. Across twelve boots that is 106,560 timed turns, including 2,880 for the specific Smart mixed comparison. The [build adapter](../uni/build.rs) adds the borrowed-frame parameter to a generated copy of the pinned benchmark. Both guests share the page cache, renderer, consumer logic, probes and trace definitions. They differ in privilege level, dispatch, protection and generated code, so the measured gap includes all of these effects.

The runner checks every trace digest and matching non-burst counters. Bursts can change predictive work in response to simulated backlog. Run `python3 compare_arch.py --check` to regenerate the report from the archive. [Run metadata and source hashes](../benchmarks/architecture/run.json) · [Paired summary](../benchmarks/architecture/paired.csv) · [All cases](../benchmarks/architecture/cases.csv) · [Probes](../benchmarks/architecture/probes.csv).
