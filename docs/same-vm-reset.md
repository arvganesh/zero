# Restarting stock Linux in the same virtual machine

**The Mac requests the reset.** This experiment tests whether archived stock Linux can start after Zero has run or stalled in the same Bellatrix4 instance. QEMU performs a cold device reset. The emulator process, virtual disk overlay and RAM backing file stay in place. The [two-VM control](stock-return.md) discards the first process and its overlay.

The [recorded results](same-vm-reset.json) cover three separate starts. Each case has its own fresh virtual machine and generated disk. No physical Kindle or raw backup participates.

| State when the Mac stops the virtual CPU | Required evidence |
|---|---|
| Rejected startup | A conflicting reservation at the end of the MDP output forces rejection code 7 before peripheral access. The writable image stays unchanged. |
| Stalled first instruction | A disposable reader image branches to itself. The CPU is running at the entry address on three successive observations. The writable image stays unchanged. |
| Active reading | Seven frames agree with the display output. The reader opens a book, turns to page 2, sets a bookmark, sleeps, wakes on the same page and enters night mode. The Mac requests reset while the reader is still active. |

For a working reader, the [interactive return test](guest-return.md) separately exercises a guest-initiated reset.

## Where the reset goes

The [test harness](../qemu/warm_return.py) starts with a private, generated RAM file, an unmodified archived U-Boot image and the [ten-partition virtual disk](stock-geometry.md). It loads Zero, the saved hardware tree and the sample shelf into RAM. While the CPU is still in prelaunch, the harness sets the initial destination in the **emulator's synthetic handoff** to the test launcher. No persistent selector is installed.

At the end of each reader trial the harness stops the CPU and requests one QMP system reset. It makes no further changes to RAM. The emulator must restore its original handoff to U-Boot. Before starting the CPU again the test checks the reset address, the full first 48 MiB of RAM, the three archived firmware payloads, the protected reader regions and the same overlay identity. The reset must leave the simulated panel image intact while clearing the display controller's writeback count. This is why a screen that still shows a page cannot establish that a reader is running.

## How the test distinguishes the two boots

* The [trace checker](../qemu/warm_trace.py) requires the emulator's two overlay setup writes exactly once. It rejects storage activity by Zero, extra starts and any block operation in the gap between the two runs. It also checks the display and touch transfer addresses during active reading.
* The serial collector retains bytes read ahead of the last page. It rejects early stock output, unexpected bytes during reset and duplicate startup or mount evidence. A separate trace must show stock reading the kernel from p1, entering ARM32 Linux and reading the system and user partitions.
* Stock must mount both the generated user filesystem and dm-0. All observed stock writes must stay in p10 in the temporary overlay. The host hashes all 15,758,000,128 bytes of the read-only base before and after the VM and checks file identity.
* The [release checks](../tests/test_release_evidence.py) compare the reader and case digests with the two-VM control. They also compare each stock result, including warnings, with the independent formatted stock boot.

## Reproduce locally

Use the [Bellatrix4 build and stock inputs](stock-geometry.md), the saved AO5 tree and memory inventory, the ARM32 build tools and at least 3 GiB of free temporary space. The source archive omits private inputs and vendor images. The last command checks the published reports with Python alone.

```sh
export ZERO_BELLATRIX_QEMU="$(cat target/ao5-lab/build-dir)/build/qemu-system-aarch64"
python3 -m qemu.warm_return --qemu "$ZERO_BELLATRIX_QEMU"
python3 -m unittest -v qemu.test_warm_trace qemu.test_warm_return
python3 tests/test_release_evidence.py -v
```

Set `ZERO_TEST_WARM_RETURN=1` to include the live emulator in the unit test run. Without it, the two test modules use generated inputs.

## Unanswered hardware questions

The owner reports firmware 5.20.3.0.2. The archived release is 5.20.3. This test uses 8 MiB virtual boot areas, twice the physical size. The [later comparison](capacity-return.md) uses 4 MiB per area. The trial begins at an emulator-provided entry, stops at filesystem mounts and depends on a host that can request a reset even when the first guest stalls. It does not establish physical RAM ownership, watchdog behavior, automatic fallback, recovery from corrupt storage or a usable stock Home screen. It contributes zero bytes of device backup coverage. Keep the [hardware installation decision](readiness.md) unchanged.
