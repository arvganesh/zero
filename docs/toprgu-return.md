# Does stock Linux keep running after Zero exits?

**In the simulator, yes.** Three launches reached archived Linux and serviced a virtual watchdog for more than 35 seconds after the system mount. That extra time exposed a storage risk. On the first boot of the generated layout, stock Linux issued discard requests covering **2 GiB** across three partitions. Earlier tests that ended at the system mount observed writes only on p10.

**Keep Zero off the physical partitions.** The tests used a separate emulator, generated disks and archived 5.20.3 software. They establish neither the reset destination nor the contents of the owner's PW7 running 5.20.3.0.2. They also give no backup credit. See [readiness](readiness.md).

The [foreground watchdog test](inherited-trial.md) kept Zero alive through 35 seconds of simulated standby. A frozen reader and a failed first frame both triggered automatic resets. This tests a QEMU-only profile. The physical timer and recovery path remain unverified.

## A running reader can still time out

The [recorded runs](toprgu-return.json) used a new [TOPRGU model](../qemu/zero-toprgu.inc). The earlier Bellatrix4 stored register values and implemented a software reset. It had no countdown attached to those registers. The separate [Zero startup timer](boot-watch.md) stayed disarmed throughout this experiment.

| First program | Starting time left | What happened | Linux worker intervals |
| --- | ---: | --- | --- |
| Stock only | Off | No Zero launch. First mount on the generated disk | 15.317 s and 15.317 s |
| Stock again | Off | One host interruption of that stock control, same disk overlay | 15.316 s and 15.317 s |
| Zero in standby | 6 s | Timer fired at 6.003 s. The guest reset at 6.005 s | 15.317 s and 15.315 s |
| Zero with explicit restart | 31 s | Reader completed 14 frames and requested a reset at 2.196 s | 15.318 s and 15.318 s |

Both reader cases used the same high-RAM ARM32 executable with no traced eMMC accesses. Zero made no TOPRGU register accesses. The six-second run reached Home, displayed the confirmation dialog, cancelled it and entered standby. A responsive reader in this state **does not maintain an inherited watchdog**. No host reset was issued in either reader case. A timer reset losing volatile progress is still a failed reading session.

The initial 6 and 31 seconds were test inputs. A modified emulator assumes a prior owner set a 31-second period, resets on first expiry and clears the countdown on reset. Only the initial virtual boot can inherit a budget. The model omits dual-stage interrupt delivery, secure firmware handling, clock gating, physical reset retention and live migration. Zero does not change a Kindle watchdog setting. The [saved log](watchdog-map.md) cannot tell us how much time a real handoff would have.

## Evidence after reset

The [runner](../qemu/toprgu_return.py) checks reset events, the same temporary overlay, a 4 MiB in-memory boot pair, console milestones, block I/O and the generated base disk's full checksum. The ARM32 entry passes the stock tree at `0x44000000`, the address previously used by the reader. At the first system mount the observer found a different, parseable 86,144-byte tree in that slot. Its watchdog properties match the capture. Its storage binding is MediaTek MMC while the PW7 capture uses Falcon. Status properties also differ on three I²C sensors and four virtual sensor nodes. The report excludes device identifiers and boot arguments.

The [trace validator](../qemu/toprgu_trace.py) separates the stock bootloader's disabled mode writes from Linux activity at CPU entry. Linux programmed the length, reloaded the stopped timer, enabled it, marked the kernel stage and reloaded again. Two more reloads occurred after the system mount. For each, the validator compares the scheduled deadline, virtual clock, Linux log and stopped-machine timer state. The virtual periods are close to the 15.5-second cadence in the saved hardware log. Neither signal measures real power use.

Each stock boot in the published results reached the `sys99` milestone. This is a service startup marker. We did not establish an interactive Kindle Home screen, correct display operation or successful recovery of a damaged installation. The earlier memory reservation and waveform warnings remain.

## Why the mount checkpoint missed discards

The [generated card](stock-geometry.md) supplies the archived kernel and system plus a synthetic ext4 user volume. It initially leaves p5, p7 and p9 blank. Before the first system mount, all stock writes stayed within p10. Continuing that same run produced the following behavior.

| Partition | First boot on blank supporting partitions | Second stock boot on the same overlay |
| --- | --- | --- |
| p5, persistent settings | 512 MiB discarded, filesystem created | Ordinary writes only |
| p7, hibernation snapshot | 1 GiB discarded | No writes or discard |
| p9, local state | 512 MiB discarded, filesystem created | Ordinary writes only |
| p10, user storage | Ordinary writes | Ordinary writes |

The first stock-only boot, automatic return and explicit return each showed the same 25 TRIM commands. The controller reported 2,147,491,840 requested bytes. Two repeated 4 KiB ranges account for the difference from 2,147,483,648 unique bytes. In this version of QEMU, `hw/sd/sd.c` handles eMMC TRIM as zero writes with permission to unmap. The validator counts flags `0x6` separately from ordinary data, merges overlapping ranges, and checks the totals against the eMMC counters. These are virtual requests. They do not establish how flash cells would be erased.

The second boot follows a deliberate interruption of the stock control. Its temporary disk retained the new state. With the same underlying stock image and no further Zero launch, the TRIM counters stayed unchanged. A raw backup that omits persistent settings can therefore miss dependencies between partitions.

## Failed starts and false positives

The comparison also exposed startup failures. The reports describe individual successful runs. We have no estimate of boot reliability.

* **An early mount hid an init failure.** In one multithreaded stock-only run Linux mounted both volumes and then reported that `init.exe` could not load `libnih.so.1`. The kernel panicked at 3.827 Linux seconds and requested a reset before the virtual deadline. No block request intersected p5 before that reset. Separate attempts reported missing `libdbus-1.so.3` in init and missing `libstdc++.so.6` in the shell. A further reset lacked enough evidence to classify.
* **A scheduling change produced a reset loop.** With both virtual CPUs sharing one TCG thread, Linux logged its two initial kicks but never reached the user mount. At 35.854 and 72.089 virtual seconds the model reported watchdog expiry. A third kernel had started when observation ended. The updated monitor now checks for unexpected QMP events during the wait for the first mount and stops on the first such reset.
* **A running watchdog hid a stalled startup.** In an uninterrupted attempt, the stock guest serviced both periodic deadlines and never reached `sys99` in the 42-second window. Its counterpart reached `sys99` but reported 20 ext4 directory errors on dm-0. Both observations were excluded.

On the archived p8, read-only `debugfs bmap` placed the first 4 KiB blocks of three libraries at the following positions.

| File in `/usr/lib` | Block |
| --- | ---: |
| libnih.so.1.0.0 | 266558 |
| libenvload.so.1.0 | 16788 |
| libdbus-1.so.3.4.0 | 121074 |

The `libnih` panic trace lacked all three reads. The extended checks require all three, a second user-volume mount, continued watchdog service and the late startup milestone. In a separate rejected run, `kinit` reported a missing `/sbin/init` and Linux panicked at 3.937 seconds. The archived file exists. The trace included reads covering block 37 (root directory), 8101 (`/sbin`) and 16165 (the 984-byte init script). A block request alone cannot establish that the loader received the right bytes or could start the interpreter. The [first-page investigation](msdc-trial.md) subsequently reproduced a simulator fault during two library failures and corrected the Amaro RAM map. The older logs lack the address traces needed to attribute every incident.

## Can a record on p5 change what happens to p7?

**Yes, in the archived system.** The [paired experiment](pdata-trial.json) ran stock alone with two fresh overlays. Neither launch ran Zero. With the final readback method, the matching-record trial passed on the first attempt. The first missing-record attempt hit the init panic described above and was excluded. Its retry on a fresh overlay of the same generated base passed. Changing one byte of a directory entry on the generated persistent volume made a matching version record invisible under its expected name. The contents of the record stayed identical.

| Stock lookup on p5 | p7 discard coverage | p7 samples after startup | p9 discard coverage |
| --- | ---: | --- | ---: |
| Found matching record | 0 | All three unchanged | 512 MiB |
| Record missing under expected name | 1 GiB | All three read back as zero | 512 MiB |

The [fixture generator](../qemu/pdata_trial.py) prepares a new ext3 p5, verifies both versions with `e2fsck -fn`, and compares full-disk hashes after normalizing the one byte. Neither case reformatted p5. In both cases p9 began blank. The first mount was marked with a QMP `query-name` event while the two virtual CPUs kept running. After the final pause a read-only export served exactly three 4 KiB reads through a private Unix socket. The test checks the start, midpoint and final block of p7 against distinct patterns. Full coverage comes from tracing the discard commands. Only those three blocks were read back.

The startup jobs in the archived 5.20.3 root filesystem explain the difference.

1. `/etc/sysconfig/platform_variables` and `/etc/sysconfig/paths` define the volumes and settings directory. `/etc/upstart/filesystems_pdata.conf` mounts p5, creating a filesystem if necessary.
2. `/etc/upstart/sys_flags.conf` invokes the version check in `/etc/upstart/flagfuncs`. It compares the digest of `/etc/version.txt` with `/pdata/system/pst/v_h.txt`. A missing record leads to a first-boot-after-update flag and a new record.
3. `/etc/upstart/filesystems_setup.conf` checks that flag and calls the discard operation in `/etc/upstart/hibernate_partition_functions`. Separately, `/etc/upstart/filesystems_var_local.conf` handles the failed mount of blank p9.

This dependency matters for recovery. A good kernel image and a copy of the books say nothing about the consistency of settings and a saved hibernation image. Preserve a coherent set of volumes, and treat a partial restore as unproven. The result gives no reason to edit any version record on a real Kindle.

## Checking the readback itself

An earlier inspector used `qemu-img convert`. On the missing-record run the files contained zeroes but no backend reads appeared after the pause. Testing against an empty qcow2 image reproduced this even with `qemu-img dd`. QEMU's `nbd/server.c` can answer a structured read with a hole. We excluded those runs. The current inspector asks for simple replies over a private local NBD socket and checks the capacity, read-only flag, response IDs, data and trace. A separate empty-disk regression starts no guest CPU and requires three actual reads. The only NBD commands sent after export selection are three reads and disconnect.

## Replay offline

From the project root, the first two commands check the published reports and failure cases without a hardware connection or the private inputs.

```sh
python3 tests/test_release_evidence.py -v
python3 -m unittest -v qemu.test_toprgu_return qemu.test_pdata_trial qemu.test_stock_geometry
```

For full replay, use the [local simulator prerequisites](boot-watch.md#replay-offline), the archived 5.20.3 assets, local PW7 inventory and tree, e2fsprogs, `qemu-img` and at least 4 GiB free in temporary storage after building. The second test needs local Unix socket access. Run them sequentially. The normal runners stop on failure. They never select a physical drive.

```sh
set -e
ZERO_RGU_QEMU="$(python3 -m qemu.build_toprgu --source "$(cat target/ao5-lab/build-dir)/src")"
ZERO_TEST_NBD_QEMU="$ZERO_RGU_QEMU" python3 -m unittest -v qemu.test_pdata_trial.DirectReads
python3 -m qemu.toprgu_return --qemu "$ZERO_RGU_QEMU"
python3 -m qemu.pdata_trial --qemu "$ZERO_RGU_QEMU"
```
