# Stock Linux on a PW7-size virtual disk

**The archived 5.20.3 system started Linux, discovered ten partitions and mounted dm-0 in QEMU.** The owner reports 5.20.3.0.2 on the Paperwhite. The experiment starts inside the virtual machine at U-Boot and ends shortly after the dm-0 mount. It does not test the physical ROM, the Home screen, an alternate OS or a recovery environment.

The [earlier comparison](../qemu/native-entry.md#stock-firmware-comparison-in-qemu) used an 8 GiB virtual disk. Zero used a separate 16 GiB demonstration disk. Neither layout matches this Kindle. The [new stock test](../qemu/stock_geometry.py) uses exactly 30,777,344 sectors of 512 bytes each. It places each partition at the corresponding start and end in the [PW7 inventory](../qemu/ao5-emmc.csv). Both GPT tables, partition identities and unpopulated regions are synthetic.

The [4 MiB capacity trial](capacity-return.md) repeats the formatted control and two Zero return paths with both boot areas sized from the saved PW7 report. The original control below uses 8 MiB per boot area.

The [two-start experiment](remount-return.md) interrupts a stock boot after Zero exits and checks which filesystem changes survive a reset in the same virtual machine.

**The observation window matters.** In [longer simulations](toprgu-return.md), Linux issued discard commands covering 2 GiB on p5, p7 and p9 after this test had already stopped. Some attempts also failed during init.

## Reading the boot log

Linux can announce initramfs `/init` while the MMC worker discovers the storage device. The [serial check](../qemu/stock_geometry.py) validates both branches. It requires the kernel version before either branch, the ten partitions and init before the first loop capacity, both boot areas before the system mount, and the user-store outcome before dm-0. It rejects duplicates, failed init and an out-of-order storage sequence. It also checks the captured log for disk errors, journal failures and read-only remounts on the tested devices, even after a successful mount. A later failure would fall outside this observation window. The [timing experiment](flight-return.md) tests this under instruction counting.

## What changed the boot outcome

The two runs share the same archived kernel and system bytes. Each starts with a fresh disk. The sole intentional input difference is the contents of p10.

| Observation | Empty p10 | Generated ext4 volume inside p10 |
| --- | --- | --- |
| Complete 10,658,807-byte boot image read from p1 before ARM32 entry | Yes | Yes |
| Linux 5.15.41-lab126 listed p1 through p10 and started /init | Yes | Yes |
| loop0 capacity after removing 16 sectors | 23,879,631 sectors | 23,879,631 sectors |
| User storage | Mount failed | Mounted in ordered data mode |
| Read from p8 after kernel entry and successful dm-0 mount | Yes | Yes |
| Guest block writes observed by the stopping point | None | p10 |
| Base disk matched its complete pre-boot SHA-256 | Yes | Yes |

The volume uses the [archived format settings](user-store.md#why-an-mtp-upload-is-insufficient) and an 8,192-byte partition prefix. No device-specific contents or encryption policy are present. The offset agrees with the [saved mount evidence](user-store.md#what-the-saved-kindle-logs-establish). The correct offset and a usable filesystem mattered to the virtual stock OS even though it could start Linux with an empty user partition.

**A boot can change the bytes being checked.** For an independent [readback comparison](user-area.md#compare-an-independent-readback), compare the restored storage before allowing an OS to mount it read-write. A later mismatch cannot by itself distinguish a failed copy from a legitimate OS change. These two trials use disposable overlays. Deleting a VM overlay has no physical counterpart here.

The [paired boot test](stock-return.md) adds a Zero session before stock startup. It uses the formatted case here as an independent control.

## What remains different

* The [earlier tree comparison](../qemu/native-entry.md#where-the-emulator-differs-from-the-physical-pw7) found different storage bindings. The owner’s Linux uses Falcon. Selecting the production profile does not establish matching physical boot conditions.
* The original emulator reports 8 MiB per hardware boot area. Each retained physical boot-area image is 4 MiB. The model supplies boot components in memory. Neither physical boot area is opened.
* U-Boot logged a reservation failure for the 4 MiB range starting at `0x5f000000` in both runs. The [saved tree](../qemu/ao5-live.csv) labels this range `consys-reserve-memory`. Zero continues to exclude that range. The warning does not establish that this memory is available.
* Both runs logged a waveform unmount warning. p2 is blank. Neither trial demonstrates a working panel. All partitions except p1, p8 and the optional p10 volume begin empty.
* The tests stop early. They cannot establish later write behavior, the cause of a physical boot failure or the ability to recover when the installed kernel is unavailable.

## Repeat on this Mac

The test requires the local Bellatrix4 executable, Python 3.11 or newer, e2fsprogs, sparse temporary storage and 3 GiB of free space there. It checks five archived release components under `target/firmware/extracted` against fixed sizes and SHA-256 values. Those inputs and the emulator binary are excluded from the source archive. The checks identify the local reference set. They cannot establish which release runs on the Kindle.

```sh
export ZERO_BELLATRIX_QEMU="$(cat target/ao5-lab/build-dir)/build/qemu-system-aarch64"
python3 -m qemu.stock_geometry --qemu "$ZERO_BELLATRIX_QEMU"
ZERO_TEST_STOCK_GEOMETRY=1 python3 -m unittest -v qemu.test_stock_geometry
```

The harness supplies no network backend, monitor, host disk, captured image or input device. Each disk is a fresh temporary regular file with a read-only base and a QEMU snapshot. It compares the full 15,758,000,128-byte base before and after the run. The private temporary directory, raw serial output and block trace are discarded.

The test requires a single serial startup sequence. Adjacent CPU trace records at the same entry address with the expected arguments can occur before the next disk operation. The checker groups adjacent records and rejects a repeated handoff separated by I/O. It identifies the media handle from reads at p1, checks complete boot-image coverage, and separates the snapshot backend's initial metadata writes from guest writes. Six control runs with the virtual CPU stopped showed the same two initial writes of 65,536 and 131,072 bytes, respectively. The test excludes exactly those two setup operations. It never relies on a setup pointer remaining unique. A block request trace alone cannot prove a filesystem mounted. The test also requires the corresponding Linux messages in order.
