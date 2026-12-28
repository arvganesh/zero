# Booting Zero from a file in a simulated PW7 user store

**QEMU only.** A simulated reset ROM loads the ARM32 reader and its sample books from one file on a generated ext4 volume. The Mac preloads an independent reader and library in virtual RAM. On the real PW7 we have no verified way to start either reader before stock Linux or to return to stock if its kernel fails. Keep the generated card and reset ROM off the Kindle.

## What the saved Kindle logs establish

The [offline check](../stock/arm32/user_mount.py) matches two sources. The partition report identifies p10 as `userdata` and lists the mounts. The boot log records loop0 setup with an 8,192-byte offset, its capacity change and an ext4 mount in ordered data mode. Stock Linux exposes the shared files through a separate `fuse.fsp` mount at `/mnt/us` with `noexec`.

| Range | 512-byte sectors |
| --- | ---: |
| First sector of p10 | 6,897,664 |
| Prefix left alone | 16 |
| First sector of loop0 | 6,897,680 |
| Loop length | 23,879,631 |
| Exclusive end of p10 and loop0 | 30,777,311 |

The logs leave the physical GPT, superblock, block size, feature flags, journal configuration and directory layout unverified. They also leave the contents of the prefix unknown. The [backup inventory](user-area.md) tracks physical coverage separately.

## Why an MTP upload is insufficient

A file placed at the top of shared storage has no demonstrated path to the reset ROM. Even the simulation that accepts `ZERO.BIN` depends on an independent, preloaded ROM. The physical Kindle has no verified equivalent for Zero.

I checked the locally archived Amaro system image with read-only `debugfs`. It identifies itself as 5.20.3 in `/etc/prettyversion.txt` and as Amaro in `/etc/version.txt`. The owner reports 5.20.3.0.2 on the physical device. The following observations apply to the archived version.

| Archived evidence | Consequence |
| --- | --- |
| `/etc/upstart/userstore` lines 20–40 and `/etc/mke2fs.conf` lines 1–15 | The formatter requests 4 KiB blocks, one inode per 32 KiB, encryption capability, a journal, 64-bit descriptors and metadata checksums. The setup reserves 89,600 blocks and requests a read-only remount on errors. |
| `/etc/sysconfig/board_variables` line 5, `/etc/sysconfig/mntus` lines 7–15 and `/usr/sbin/mntus_functions_ext4` lines 29–34 and 92–95 | The full layout mounts loop0 on `/mnt/userstore` and binds `/mnt/userstore/edata` to `/mnt/base-us`. |
| `/etc/upstart/userstore_common_utils` lines 147–153 and `/etc/fstab` line 10 | Firmware comments describe `edata` as encrypted. FUSE exports `/mnt/base-us` at `/mnt/us` with `noexec`. A superblock feature bit alone cannot establish whether a particular directory uses encryption. |

The `archive_format` test generates a fresh filesystem with these requested features and puts the complete trial file in `/edata`. No encryption policy is installed. The host independently checks both headers, filesystem integrity and the file bytes. The guest reads 67 partition-table sectors and two superblock sectors, rejects this unsupported format and starts the resident reader. It makes no directory or payload reads. This isolates the format mismatch before naming or directory access could matter.

## What runs in the simulator

1. The [builder](../qemu/user_fixture.py) makes a fresh sparse card in a private temporary directory. The simulator reports 30,777,344 sectors. Its backing file rounds up to 16 GiB. The GPT entries, first 16 sectors of p10 and filesystem contents are synthetic. A known pattern protects the prefix.
2. For the basic file boot, the builder fits 2,984,953 complete 4 KiB blocks inside loop0 and leaves seven sectors unused. It runs `mke2fs`, `e2fsck -fn` and `debugfs` on a temporary regular file. The selected profile has extents, directory file types, sparse superblocks and large files. It omits journaling. No filesystem mount is needed.
3. The [reset ROM](../qemu/user_rom.rs) consumes a one-use request and checks its resident reader, library and tree. It verifies the card capacity, simulator marker and both GPT copies before looking inside p10. No on-disk field supplies a destination address.
4. The [read-only ext4 code](../qemu/user_ext4.rs) accepts a narrow layout with an exact root entry for `ZERO.BIN`, 256-byte inodes and file blocks in the first group. It handles up to four extent leaves and reconstructs sparse holes. The executable entry, shelf header and final block must be allocated. The ROM checks the CRC of the whole file before copying the 3 MiB reader and its shelf into their fixed RAM windows. CRCs detect corruption and provide no publisher authentication.
5. The [test harness](../qemu/user_trial.py) checks every card command against the GPT and the read order derived independently from the generated filesystem. It also checks the snapshot write counters, backing file identity and timestamps, reserved prefix, protected RAM, display transfers and final pixels. Saves go to a separate [private simulated journal](cold-progress.md).

## Results

In the [local report](zero-readiness.json), `user_mount` contains only the observed layout and `user_store` describes the generated-card test. The 102-record run used 3,921 sector reads on a successful boot. These comprised 67 GPT and protective MBR reads, 22 filesystem metadata reads and 3,832 data reads. The trace showed zero reads from p1 through p9 and zero card writes.

| Cases | Expected behavior |
| --- | --- |
| Valid request, fresh VM reopening the saved journal | The trial reader opens the sample, saves page two and a bookmark, then recovers both after a cold restart. Sleep and wake preserve the displayed page. |
| Absent or torn request | The resident reader starts without initializing the card. |
| Damaged resident reader | The CPU stops before touching the card or display. |
| Wrong capacity, broken GPT mirror | The resident reader starts before any filesystem read. |
| Intact volume modeled on 5.20.3 | The ROM rejects its feature set before directory lookup and starts the resident reader. |
| Dirty or incompatible volume, wrong filename, bad root or inode, truncated size, out-of-range extent, missing allocation | The resident reader starts before any file data is read. |
| Changed executable or shelf | The file CRC fails and the resident reader starts. |
| Reset midway through the executable copy | The test witnesses a half-copied image and an untouched shelf. A virtual watchdog resets the CPU. The consumed request prevents another card attempt. The resident reader opens a book and passes sleep and wake. |

The reset case depends on QEMU retaining RAM. Power loss can erase that RAM. The cold restart case starts a new VM with a newly supplied request and resident images. Neither experiment establishes a physical fallback.

## Reproduce offline

Use the [AO5 simulator and Rust targets](../qemu/README.md) on macOS. Install `e2fsprogs` if needed. The builder looks on PATH and in both standard Homebrew prefixes. The following tests generate their own tree, memory map and filesystem. A [sector replay test](../qemu/user_replay.rs) also compares the ROM reader against the exact bytes and read order from three generated volumes, including a fragmented file with 384 extents and a file one block below the 19 MiB limit. Removing the last byte of each stream must erase the partial result.

```sh
mkdir -p target
rustc --edition 2024 --test -Dwarnings qemu/user_ext4.rs -o target/user-ext4-tests
target/user-ext4-tests
python3 -m unittest -v stock.arm32.test_user_mount stock.arm32.test_user_superblock
python3 -m unittest -v qemu.test_user_fixture qemu.test_user_trial
```

With the saved AO5 captures present, run the following commands for the mount cross-check and full demo shelf. The source archive excludes the captures.

```sh
python3 -m stock.arm32.user_mount
python3 -m qemu.user_trial
```

The [readiness check](readiness.md) compares the filesystem start, prefix and block count with the saved logs. It also compares both reader hashes and the shelf size with the independent boot tests. A passing run keeps the hardware decision at **DO NOT FLASH**.
