# Power management on the ARM32 virtual board

Open [Zero-Linux.command](../../Zero-Linux.command). Leave a page untouched for two minutes or press **S** to sleep immediately. A tap or arrow key wakes the reader and performs the requested navigation once. Press **S** to wake without turning a page. The displayed page and all three reading positions stay in RAM. Q powers the guest off and discards the session.

The two-minute delay is a starting point for reading, with a short path for normal page turns and a longer wait before suspending the whole guest. To try a different delay, run `./Zero-Linux.command --idle-seconds 300` from InkLab. Zero disables both manual and timed suspend when the delay is 0. The maximum is 86400 seconds.

## How it works

- **While reading**, the reader blocks on input. The Linux kernel uses tickless idle and high-resolution timers. [The reader](reader.rs) updates a shared timestamp on page turns. A [separate worker](power.rs) rechecks its deadline when the previous deadline expires. No polling loop or sysfs access is needed on the page-turn path.
- **Before sleep**, the worker checks the machine type, kernel sleep states and input wake settings. It reads Linux's wakeup_count, checks for more recent activity and writes the count back before requesting `freeze`. The kernel can reject a stale count. A busy transition backs off. If the required wake devices are unavailable the worker stops and the reader stays usable.
- **During suspend**, Linux freezes processes, suspends devices and enters suspend-to-idle. [The QEMU idle driver](virt-idle.c) supplies an ARM wait-for-interrupt callback for this state because the virtual machine has no deeper PSCI idle states. Linux can stop the tick while the CPU waits. The virtual framebuffer remains visible. This is distinct from physical suspend-to-RAM.
- **On wake**, [the VirtIO changes](wake.py) allow the keyboard and tablet interrupts to wake the guest. The worker ignores repeated sleep requests for 500 ms after resume so the wake key cannot immediately put the guest back to sleep. Ordinary navigation has no such delay. Only a test fixture programs the RTC alarm.

These features target the QEMU virt machine. The runtime checks deliberately leave physical Amaro power sequencing unchanged. The actual tablet can generate a wake interrupt on pointer motion even without a click.

## Reproduce the checks

After [building the graphical guest](README.md), run from the InkLab root. The test suite needs the same QEMU 10 ARM trace events as the build Mac.

```sh
py=target/gpl-virt/venv/bin/python
rustc --edition 2021 --test linux/virt/power.rs -o target/gpl-virt/power-test
target/gpl-virt/power-test
"$py" linux/virt/pm_check.py
"$py" linux/virt/pm_check.py --default
"$py" linux/virt/pm_check.py --edges
"$py" linux/virt/pm_check.py --compare --pairs 3
```

The last command needs a baseline kernel and graphical archive in `target/gpl-virt/before-pm/{zImage,demo.cpio.gz}`. This Mac has the pair saved from the previous reader before the power changes. Do not replace it with the new pair. Both image digests are stored with the results.

| Check | Expected evidence under target/gpl-virt |
|---|---|
| Quick cycles | sleep.log and power-cycles.json show two idle and eight manual cycles, distinct keyboard and tablet wake IRQs, unchanged pixels while asleep, the requested page after each wake and zero kernel suspend failures. |
| Default delay | default-pm.log and power-default.json show a full idle interval followed by a five-second suspended window and a page turn on wake. |
| Edge cases | missing-wake.log demonstrates fallback when one input cannot wake. alarm.log shows a one-time PL031 RTC wake. manual-wake.log tests waking with S and cancelling a sleep request with immediate navigation. |
| Paired comparison | power-comparison.json records five-second awake idle windows, per-turn samples, image hashes and pooled medians. Each boot performs 88 measured navigation actions. The order of the two builds alternates across pairs. |

The harness counts acknowledgements of GIC interrupt 27, the virtual timer on this machine. It does not count all power consumers. Frame submission ends at the guest framebuffer write. Host input-to-log time includes QMP dispatch and serial observation but excludes display refresh latency. The screenshot checks separately verify the actual scanout.

## Paired QEMU results

The baseline is the previous Zero guest. QEMU 10.0.0 ran one Cortex-A15 under TCG with 1 GiB of RAM. Three pairs produced 264 active page turns per build. All six boot digests matched the saved artifacts. Median virtual timer interrupt counts over five seconds of awake idle dropped from 500 to 32 (93.6% fewer). The three new counts were 32, 53 and 32. That percentage describes interrupt counts only.

| Metric | Samples per build | Previous median | New median | Previous p95 | New p95 |
|---|---:|---:|---:|---:|---:|
| Cached submission | 192 | 5.03 ms | 4.77 ms | 18.24 ms | 17.58 ms |
| Uncached submission | 72 | 36.92 ms | 36.05 ms | 45.34 ms | 44.48 ms |
| Input to serial observation | 264 | 12.11 ms | 12.24 ms | 46.88 ms | 43.17 ms |

The host polls for the completion line every 3 ms. The small difference in median host latency is below that polling interval. These measurements exclude the first page turn after a suspend. The separate cycle test measures that path from injecting an input event to reading the frame log.

The full timeout triggered after 120.00 s. Both the default and accelerated tests measured zero virtual timer interrupts during five suspended seconds. The accelerated test completed ten cycles with no kernel suspend failures. Wake input to the requested page log took 22.74 ms median and 57.18 ms maximum. The screen matched the expected pixels while suspended and after each wake. Additional checks passed for a disabled input wake path, RTC wake, S-key wake without immediate resleep and a page turn interrupting a pending sleep request.

## What remains on hardware

Only a matched physical comparison can establish better battery life than stock Kindle firmware. Compare the same device, book, frontlight level, radio state, temperature and page-turn schedule. Measure average current while reading and during overnight standby, energy per page, wake reliability and the time from touch to completed panel refresh. Verify the physical touch controller, cover sensor, power key, PMIC rails, thermal and charging protection, watchdog and display completion before relying on device sleep. The vendor build still cannot complete MediaTek initialization on QEMU virt.
