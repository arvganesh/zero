# Why the Paperwhite simulator lost library files

**We reproduced a fault in the Bellatrix4 memory map.** A register bank intended for a color display occupied 32 bytes of the monochrome Amaro's first RAM page. Stock Linux sometimes used that page for a directory. The disk supplied the correct bytes. When the CPU read a directory field as a byte or a halfword, the simulator returned zero.

The [model builder](../qemu/build_watch.py) now leaves that memory as RAM on Amaro. It preserves the other boards, including Julep, which also identifies as AO5. Rebuild the simulator to get the change. The original source checkout, existing binaries, Zero kernel, archived firmware and physical Kindle are unchanged.

The [foreground watchdog test](inherited-trial.md) kept Zero alive through 35 seconds of simulated standby. A frozen reader and a failed first frame both triggered automatic resets. This tests a QEMU-only profile. The physical timer and recovery path remain unverified.

## A repeatable test with the CPU stopped

A [previous run](toprgu-return.md#failed-starts-and-false-positives) reported 20 directory errors in block 298579 of the simulated system partition (p8). At byte offset 224, Linux saw inode 29620 with a record length of zero. The archived record has that inode and a length of 24. The Linux log alone lacked the physical address of the page.

In the reviewed QEMU 11.0.2 tree, `hw/arm/mt8113-bellatrix4.c` mapped the display mailbox over `0x400000d0` through `0x400000ef`. Its handler in `hw/display/mt8113_hwtcon.c` accepts only 4-byte accesses. The directory field at page offset `0xe4` is 2 bytes wide.

The [test](../qemu/msdc_trial.py) wrote the eight-byte directory header into two addresses in a dedicated, stopped VM. A separate VM was used for every live boot. No test data was injected into a running kernel.

| Read from the stored header | Neighboring RAM, both models | First page, original | First page, corrected |
| --- | ---: | ---: | ---: |
| Inode, 32 bits | 29620 | 29620 | 29620 |
| Packed fields, 32 bits | 0x00100018 | 0x00100018 | 0x00100018 |
| Record length, 16 bits | 24 | 0 | 24 |
| Name length, 8 bits | 16 | 0 | 16 |
| Bytes in the RAM backing file | Match | Differ | Match |

The original model logged two invalid reads at the overlapping registers. This explains how a full-width transfer check could pass while the directory parser failed.

## What happened in Linux

The [saved comparison](msdc-trial.json) includes every attempt in both six-start series. Each start used a fresh overlay. Each series verified the hash of its generated base before and after the runs. The systems used the same archived 5.20.3 root filesystem and the same two-CPU configuration.

| Experiment | Early startup (`sy51`) | Observation |
| --- | ---: | --- |
| Original map | 4 of 6 | Both other starts reported a missing `libnih.so.1` and panicked |
| Corrected map | 6 of 6 | No rejected accesses to the mailbox |

The two failures each had twelve rejected reads following a transfer to physical address `0x40000000`. The [trace checker](../qemu/msdc_trace.py) parsed the corresponding directory fields in the archived image.

| p8 block loaded at the first page | Record length | Filename length | Failed accesses per field |
| --- | --- | --- | ---: |
| 314939 | 24 at offset 208 | 15 at offset 210 | 6 |
| 314880 | 32 at offset 216 | 22 at offset 218 | 6 |

In five of six corrected starts, Linux also used the first page for system data. The absence of a failure was therefore observable even when the physical page was in use. Scheduling and allocation varied between boots. The samples cannot establish a reliability rate or explain every earlier failure.

## Return from Zero with the corrected map

The three extended trials reached the late `sys99` service milestone, continued through at least 35 seconds after the system mount and included two periodic Linux watchdog reloads. The two Zero cases used the same reader binary as the [earlier timer trial](toprgu-return.md). Neither issued storage commands while Zero ran. Neither needed a host reset.

| Launch | Virtual reset time | Completed p8 transfers |
| --- | ---: | ---: |
| Direct stock control | None | 6,363 |
| Zero, user-confirmed restart | 2.343 s | 6,318 |
| Zero, inherited six-second watchdog in standby | 6.008 s | 6,307 |

**Two risks remain.** Zero still loses the reading session when an inherited watchdog expires. All three long runs also reproduced 2 GiB of discard coverage across the initially blank p5, p7 and p9. Correcting the map did not remove the [cross-partition restore risk](toprgu-return.md#can-a-record-on-p5-change-what-happens-to-p7).

Across all fifteen live launches, 28,796 completed p8 transfers totaling 282,274,816 bytes matched the archived image. The [observer](../qemu/zero-msdc.inc) records the read command range, a digest of each returned segment and whether immediate bus readback matches. The checker pairs each segment with a backend read and checks the digest against the same offset in the archive. No guest wrote to p8 in this series. One early corrected run logged a new 4 KiB command after the pause marker with no transfer. The report records it separately and excludes it from the completed totals.

The audit also counted unrelated accesses rejected by unnamed regions of the simulator. Their presence, the differences from the physical storage driver, and the earlier waveform and memory warnings limit the conclusions. We have no interactive stock Home verification. The model starts at the bootloader and uses generated disks. It cannot establish native entry, independent recovery or the behavior of the physical device running 5.20.3.0.2. The [hardware decision](readiness.md) remains **do not flash**.

## Reproduce offline

The release checks and synthetic trace tests require only Python.

```sh
python3 tests/test_release_evidence.py -v
python3 -m unittest -v qemu.test_msdc_trial qemu.test_watch_return qemu.test_toprgu_return
```

For full runs, follow the [local emulator prerequisites](boot-watch.md#replay-offline) and [stock startup setup](toprgu-return.md#replay-offline). Use a populated, trusted Bellatrix4 tree and reserve at least 4 GiB of free temporary space after building. The `--legacy` binary exists only to reproduce the defect. The ordinary `qemu.build_toprgu` builder applies the correction without the additional p8 observer.

```sh
set -e
SOURCE="$(cat target/ao5-lab/build-dir)/src"
ORIGINAL="$(python3 -m qemu.build_msdc --source "$SOURCE" --legacy)"
CORRECTED="$(python3 -m qemu.build_msdc --source "$SOURCE")"
python3 -m qemu.msdc_trial --legacy "$ORIGINAL" --corrected "$CORRECTED"
```

The runner creates the disks itself and accepts simulator executables only. It uses local socket pairs. There is no physical USB step. Keep raw logs, firmware and device captures private.
