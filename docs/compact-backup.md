# A partial PW7 backup that fits in one MTP batch

**Physical tests are paused. No user-area bytes have been recovered from the Kindle.** The [ARM32 rehearsal](compact-trial.json) used generated data. The [two existing boot-area copies](readiness.md) are separate from the ten numbered partitions. The new tools cannot restore a device or establish a safe flash path.

The saved AO5 report showed the framework process running as UID 9000 without group 6. The user-area device was owned by root and group 6 (disk), mode 0660. Ordinary Unix permissions therefore predict a read failure. Previous access to a separate boot area does not establish access here. MTP only transports files already available on shared storage.

## Scope

The [plan](../stock/arm32/compact.py) selects four regions from the [recorded layout](../qemu/ao5-emmc.csv). The first and last regions let the Mac check both candidate GPT copies. The actual disk metadata remains unconfirmed.

| File | Start in bytes | Length in bytes | Purpose |
|---|---:|---:|---|
| `mmcblk0.head.img` | 0 | 1,048,576 | Bytes before p1, including primary metadata |
| `mmcblk0p1.img` | 1,048,576 | 13,631,488 | Kernel partition |
| `mmcblk0p2.img` | 14,680,064 | 8,388,608 | Waveform partition |
| `mmcblk0.tail.img` | 15,757,983,232 | 16,896 | Last 33 sectors, including backup metadata |

The images total 23,085,568 bytes. Partitions 3 through 10 account for the remaining 15,734,914,560 bytes. The four-line `SHA256SUMS` adds 326 bytes. One five-file set fits the 32 MiB batch limit. Reading each file twice transfers 46,171,788 bytes plus protocol overhead.

## Local checks

Run these commands from the project root. Only the first command works without any local backup. Use separate directories for independently acquired sets. Each directory must belong to the current user with mode 0700 or 0500 and contain exactly five ordinary, single-link files with mode 0600 or 0400. Keep them outside the source and build directories, away from cloud sync.

```sh
python3 -m stock.arm32.compact --plan
python3 -m stock.arm32.compact --audit "$HOME/PW7-local/before"
python3 -m stock.arm32.compact --audit "$HOME/PW7-local/readback"
python3 -m stock.arm32.compare_backup --compact \
  --before "$HOME/PW7-local/before" --readback "$HOME/PW7-local/readback"
```

* The audit requires exact sizes, receipts matching each image, both GPT copies and the expected layout. Exit 0 with `matched` means the subset passed these checks. Exit 2 with `review` means the bytes matched the receipts but a content check raised a warning. Exit 1 means unverified, with zero bytes credited.
* The [comparison](../stock/arm32/compare_backup.py) checks the two sets and compares every included byte. Exit 0 means equal, 2 lists differing regions and 1 means unverified. Equality cannot prove independent capture, origin or consistent contents across time. A second download of one folder only repeats the transport.
* The [full backup checks](user-area.md) still classify the subset as partial. Neither operation determines whether stock will boot.

## What the optional collector would do

The standalone [stock shell source](../stock/arm32/compact.sh) is separate from the reader. Nothing here installs or launches it. It requires an already authorized reader. Its `--check` mode checks the board, disk identity, permissions, logical sector size, all ten partition names and extents, shared mount and at least 32 MiB free. It reads no raw bytes and cannot prove a subsequent open will succeed.

Explicit `--export` also creates a fresh `Zero-AO5-XXXXXX` directory under `/mnt/us`. It reads each range, verifies length, hashes the copy, rereads the source to hash it again, then writes the receipt file last. It makes no raw writes. **Creating the export does write shared storage** and may affect userdata. These files may contain private device data. FUSE and MTP can expose them despite the restrictive umask. An interruption may leave sensitive incomplete files. No automatic cleanup or automatic retry occurs.

## Future transfer of an existing export

Only after the owner resumes physical tests, and only if a complete export already exists, use the [Mac downloader build instructions](PW7-MTP-for-DeepSeek.md). Quit OpenMTP and use the exact generated folder name. The example below requires a preexisting owner-only 0700 parent on a private local volume with at least 32 MiB plus eight filesystem blocks available and no same-named child.

```sh
python3 -m stock.arm32.compact --receive Zero-AO5-ABC123 --into "$HOME/PW7-local"
```

This is the only mode of the Mac tool that opens MTP. It starts one `target/mtp-pull` process without a separate discovery command. Both downloads of each file must agree before the downloader publishes the folder. It then audits the local set. A timeout after 180 seconds or a forced interruption may leave a private staging directory. A failed audit can leave a private unverified copy. Keep both the original and any local data private until independently checked. The downloader never deletes remote files.

## Reproduce the offline rehearsal

```sh
python3 -m unittest stock.arm32.test_compact stock.arm32.test_compact_compare qemu.test_compact_trial
python3 -m qemu.compact_trial
```

The first command uses generated files and a fake MTP backend. The transport tests require a C compiler, pkg-config and libmtp headers. The second requires QEMU, debugfs and three local inputs excluded from the source package, `target/Image`, `target/ko/lib/busybox` and `target/firmware/extracted/rootfs.img`. Set `ZERO_TEST_COMPACT=1` to include the guest in the unit tests.

The [guest](../qemu/compact_trial.py) runs the archived 5.20.3 ARM32 shell and utilities under AArch64 Linux. It substitutes a sparse RAM file, simulated metadata and a regular file identity check. A user without disk group access was denied and created zero output files. The VM owner then passed the checks, including a read through sector 30,777,343. All four digests matched independently generated expectations. The test cannot reproduce the actual block driver, FUSE policy, USB behavior, launcher lifetime or installed 5.20.3.0.2 build. The [recovery requirements](../qemu/recovery.md) still apply.
