# Boot area sizes on the PW7

**Each eMMC boot area on this PW7 is 4 MiB.** The original Amaro emulator allocates 8 MiB per area. A separate private build now uses 4 MiB for each one. The [three runs](capacity-return.json) reached the same Linux mounts with these sizes. This narrows a storage difference without testing the physical boot chain.

| Check | Observation |
| --- | --- |
| [Saved partition metadata](../stock/arm32/boot_capacity.py) | Both boot0 and boot1 report 8,192 sectors × 512 bytes, or 4,194,304 bytes each |
| Paused emulator before both Zero launches | One eMMC device, 4,194,304 bytes per boot area, backed by RAM |
| Stock Linux in all three starts | Both boot area announcements say 4.00 MiB |
| User area | 15,758,000,128 bytes and ten numbered partitions, unchanged from the [original control](stock-geometry.md) |

Boot0 and boot1 are separate address spaces. They do not enlarge the user area or back up any numbered partition. Linux reported both read-only at capture time. The block node permissions describe who can open a node. Neither observation establishes how to restore the device when Linux cannot start.

## Three runs

1. Start archived 5.20.3 at U-Boot with the generated ext4 volume in p10. Compare the [stock evidence](zero-readiness.json) through the user and dm-0 mounts.
2. Start the [normal RAM loader](dispatch-return.md). The reader completed 14 frames including a return confirmation. The simulated timer accepted the startup reply. The reader requested one reset.
3. Start the same loader and [interrupt the kernel copy](flight-return.md) at a 480 ms virtual deadline. The observer found 1,492,004 of 3,145,728 kernel bytes, an untouched tree and library, and no completion record or startup reply. A single watchdog expiration restarted the guest.

The [runner](../qemu/capacity_return.py) checks unchanged reader and loader hashes, complete base disk checksums, no traced card access from Zero and the same Linux outcome in each run. Stock wrote only to p10 through the temporary overlay. The reservation and waveform warnings persisted. The Mac selected each initial launch. No host reset was issued.

## Remaining gap

The [builder](../qemu/build_capacity.py) changes the boot area capacity in a disposable copy of the board model. It keeps the virtual storage controller and RAM-backed boot components. It never loads the owner's boot images. The simulation omits the physical ROM and early selection logic, ends before Home and uses a different firmware revision from the reported 5.20.3.0.2. A second boot area alone establishes no automatic fallback. [Independent recovery](../qemu/recovery.md) and a reversible native boot remain unverified.

## Replay offline

The first two commands check the saved evidence and generated fixtures with Python. For the full run, use the local [simulator prerequisites](boot-watch.md#replay-offline), the saved partition report at `target/partition-check/report.txt` and at least 3 GiB of free temporary space after the build. The original emulator stays available for the 8 MiB comparisons.

```sh
python3 tests/test_release_evidence.py -v
python3 -m unittest -v stock.arm32.test_boot_capacity qemu.test_capacity_return

set -e
ZERO_CAPACITY_QEMU="$(python3 -m qemu.build_capacity --source "$(cat target/ao5-lab/build-dir)/src")"
python3 -m qemu.capacity_return --qemu "$ZERO_CAPACITY_QEMU"
```
