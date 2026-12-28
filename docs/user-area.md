# PW7 user-area backup checks

The [user-store boot test](user-store.md) uses the offset and mount type from the saved logs. Its disposable card contributes zero bytes to backup coverage.

The [saved AO5 inventory](../qemu/ao5-emmc.csv) spans **15,758,000,128 bytes**. That is the entire eMMC user area, including the partition table, operating system and personal data. The separately verified boot0 and boot1 files cover none of these bytes. An MTP copy of visible books also cannot establish raw partition coverage.

These offline tools inspect existing local files and disposable emulator fixtures. They contain no hardware capture or restore command. **An independent recovery path and a reversible boot remain unverified.** Keep raw backups and receipts private and outside the project and Cargo build folders.

The [extended stock boot](toprgu-return.md) found a dependency between persistent settings on p5 and the hibernation snapshot on p7. Restoring only the OS and books can leave these volumes inconsistent.

For a separate four-region check, see the [compact backup guide](compact-backup.md). That subset covers only the head, p1, p2 and tail.

## Check existing files on the Mac

The [verifier](../stock/arm32/user_area.py) takes an explicitly selected local path. It accepts an owner-only directory with mode 0700 or 0500 and owner-only regular files with mode 0600 or 0400. It rejects links, device files, size mismatches, changes during verification and unsafe permissions. A private local external volume with Unix ownership support works. The verifier never discovers or contacts volumes on its own. It omits file paths, identifiers, payloads and hashes from its JSON output.

Print the expected byte offsets, sizes and filenames for each format without opening any backup files.

```sh
python3 -m stock.arm32.user_area --plan whole
python3 -m stock.arm32.user_area --plan split
python3 -m stock.arm32.user_area --plan regions
```

| Format | Expected images |
|---|---|
| `whole` | One exact-size `mmcblk0.img` |
| `split` | Sequential `mmcblk0.img.000` through `mmcblk0.img.014`. The first fourteen are 1 GiB each. The last holds 725,614,592 bytes. |
| `regions` | `mmcblk0.head.img`, `mmcblk0p1.img` through `mmcblk0p10.img`, and `mmcblk0.tail.img`. The head covers 2,048 sectors. The tail covers 33 sectors. |

A [compressed split backup](packed-return.md) uses the same 15 original receipts and stores each part as one gzip file. The bundle verifier and full comparison detect that layout automatically. The three plans above always report uncompressed sizes.

### Check available space

To estimate space for one new bundle on a Mac, select an existing private directory you own with mode 0700. Use its direct path, without symlinks or `..`. For example, if you already have a private local folder named PW7-local under your home directory, run the following.

```sh
python3 -m stock.arm32.user_area --plan split --check-space "$HOME/PW7-local"
```

The optional check reads only directory and filesystem metadata. It counts available blocks for the current user and rounds each piece and its shared checksum file to the reported allocation unit. It prints the estimated bytes, largest file size and shortfall. Exit 1 means the estimate exceeds available space, the volume is read-only or the check could not run. Allow extra space for metadata, temporary files and other applications. Splitting reduces the largest file to 1 GiB while keeping the same total payload.

A pass reserves no space and cannot verify quotas, maximum file size, actual writes or recovery. The report excludes the destination path. No estimates count as verified backup data.

### Check the source receipts

A bundle includes `SHA256SUMS` from the source of the backup. Each line contains 64 lowercase hexadecimal characters, two spaces, a canonical filename and an LF line ending. File order is irrelevant. Do not replace a missing source receipt by hashing the destination and treating that as independent evidence. Never mix snapshots. Matching receipts cannot prove when the files were captured, which device they came from, or whether a mounted filesystem was consistent.

With an existing local backup, substitute its directory and filename in the following commands.

```sh
python3 -m stock.arm32.user_area --table-only "/path/to/private/mmcblk0.img"
python3 -m stock.arm32.user_area --bundle "/path/to/private"
python3 -m qemu.readiness --user-backup "/path/to/private"
```

- The table-only command requires a complete image of the correct length. It reads 34,304 bytes at five fixed offsets and reports zero verified payload bytes. Exit 0 means the candidate GPT profile matched.
- The bundle command streams SHA-256 in chunks of up to 8 MiB. Only the files listed in the catalog contribute coverage. The verifier never constructs a second full copy. A complete match requires every byte and both matching partition tables. Exit 1 indicates partial, missing or contradictory evidence. A checksum mismatch gives the submitted bundle zero credit. A subset with valid receipts can report partial coverage, including the 13 MiB kernel and 8 MiB waveform partitions separately.
- The readiness report keeps the boot-area result at `backups.integrity` and user-area coverage at `backups.user_area`. The default is `not supplied`. The `complete` field refers to the supplied user-area bundle only. A full match leaves `source_verified` and `hardware_ready` false. The overall rehearsal still exits 2 after successful simulation.

A generated GPT identifier in either available header excludes the set from the device coverage totals, even when every checksum agrees. The detailed bundle report retains its byte counts and warning for debugging. Absence of a recognized fixture ID cannot establish a physical origin.

## Rebuild a local copy

The [offline reassembler](../stock/arm32/reassemble.py) accepts a complete whole, regions, split or [compressed split](packed-return.md) directory with its original uncompressed receipts. A compact backup leaves gaps and cannot be rebuilt. The source and destination must be separate. Use private local storage outside the checkout and cloud sync, with ownership, hard links and support for a single 15,758,000,128-byte file. Budget the entire size plus overhead even on a sparse volume. Existing files remain untouched.

For example, start with a private `$HOME/PW7-local` directory and a complete backup in its `packed` subdirectory. Create the empty output directory once. Use direct paths with no links or parent traversal.

```sh
mkdir -m 700 "$HOME/PW7-local/rebuilt"
python3 -m stock.arm32.reassemble --source "$HOME/PW7-local/packed" --into "$HOME/PW7-local/rebuilt"
```

The writer uses disk offsets, so p10 follows p9 even if the receipt rows are reversed. It skips whole zero blocks only in a new file, flushes it, checks both partition tables again and reads back every piece against the original SHA-256. It checks the inputs again before publishing the file as `user-area.rebuilt.img` with mode 0400. The output has no new capture receipt. A hard interruption can leave a private staging file. Use a fresh empty directory for a new attempt.

To check an existing result without writing, leave it alone in its directory and run

```sh
python3 -m stock.arm32.reassemble --source "$HOME/PW7-local/packed" --into "$HOME/PW7-local/rebuilt" --verify-only
```

Exit 0 means the copy matched without a content warning. Exit 2 means the copy matched but needs review, including any recognized test disk. Exit 1 means verification failed. Disregard any output in that case. `verified_bytes` covers only the derived image. Physical backup credit stays zero. The file excludes boot0, boot1 and other eMMC state. **Never use the rebuilt copy as independent readback evidence.**

## Compare an independent readback

For both boot areas as well as the user area, use the [combined comparison](restore-check.md). Both tools now report separate `content_warnings` for each side. The user-only command below keeps its original exit codes even when two blank partitions match.

Use the [readback checker](../stock/arm32/compare_backup.py) when you already have two complete, private user-area bundles. The first should predate any change. The second should come from an independent read of the restored storage before normal startup. This tool cannot collect either bundle or establish its origin. The [stock geometry trial](stock-geometry.md) observed writes to the generated user partition during early Linux startup.

```sh
python3 -m stock.arm32.compare_backup --before "/path/to/original" --readback "/path/to/readback"
```

Both inputs require their own valid `SHA256SUMS` and matching GPT copies. They can use different formats. Two uncompressed bundles on one volume require at least 31,516,000,256 payload bytes. The command reads the streams directly and creates no third image. Each read ends within a partition or metadata region and within both current files.

| Exit | Result | Meaning |
| --- | --- | --- |
| 0 | `matched` | Both receipt sets passed and all 15,758,000,128 bytes agreed. |
| 1 | `unverified` | Same directory, missing part, read error, malformed table, changed evidence or invalid receipt. Discard tentative findings. |
| 2 | `different` | Both bundles validated independently. `different_regions` lists the affected partition labels, head or tail. |

The report omits paths, hashes, raw bytes and device identifiers. The two 4 MiB hardware boot areas are separate. A byte match does not establish that a copy is authentic, complete across all hardware areas, internally consistent at capture time or bootable.

When only a second checksum catalog is available, the [receipt check](packed-return.md#check-a-second-catalog) can hash the retained image in that layout. It credits zero bytes of direct readback.

## Rehearse backup reassembly

The [reassembly trial](../qemu/reassembly_trial.py) builds its own sparse fixtures. It accepts no image paths. Run it without firmware or a device.

```sh
python3 -m qemu.reassembly_trial
ZERO_FULL_BACKUP_TEST=1 python3 -m unittest -v qemu.test_reassembly_trial stock.arm32.test_compare_backup stock.arm32.test_reassemble
```

The test places distinct sector patterns around partition boundaries and 1 GiB split points. It reverses receipt order and checks all three layouts against the same independently calculated whole-image digest. Each output is a new sparse temporary file. Reopening and hashing the full file checks even the zero runs. The test corrupts the final byte of p10 in a separate copy. Both GPTs still pass, but the full comparison rejects that copy before publication. All results are temporary.

The readback test separately compares split and region bundles. Changing the last byte of p1 and the first byte of p2 with updated receipts must report exactly `p1 kernel` and `p2 wfm`. No simulated bytes contribute to the physical backup count.

## Inspect a kernel backup

Use the [kernel checker](../stock/arm32/kernel_profile.py) on a private, existing 13 MiB p1 image or a standalone FIT file. The checker reads from byte zero and stops at the declared end of a bounded FIT. It never runs or unpacks the kernel.

```sh
python3 -m stock.arm32.user_area --kernel-metadata "/path/to/private/mmcblk0p1.img"
```

The comparison uses the local Amaro **5.20.3** image. That file was 10,658,807 bytes. It carried an ARM Linux kernel, a ramdisk and a device tree selected by `conf-mt8113-ao5`. The check follows those references within the file, verifies the component types and placements, checks the [ARM zImage header](https://github.com/torvalds/linux/blob/v5.15/arch/arm/boot/compressed/head.S#L206-L208) and its [size fields](https://github.com/torvalds/linux/blob/v5.15/arch/arm/boot/compressed/vmlinux.lds.S#L110-L112), and checks the ramdisk prefix. It compares the embedded board model, 1 GiB RAM range and 1272 × 1696 display with AO5 expectations.

The archived device tree identifies the storage interface as `mediatek-mmc`. The live tree captured on the owner's device reports `falcon_blk` at the same controller address. These are separate observations. Firmware revisions and boot-time device tree changes can affect this comparison. Use the live capture for the observed runtime binding. Neither observation establishes independent controller ownership.

A structural match gives no assurance about authenticity, exact firmware version or bootability. This command checks no signatures, executes no code and reports zero verified backup bytes. A receipted bundle runs the same check for a fully covered, nonblank p1. An unfamiliar format warrants review and preservation of the original.

## Inspect the user store

The [offline checker](../stock/arm32/user_superblock.py) can read an existing private local file without mounting a filesystem. Choose the command matching what you already have. It does not contact a Kindle or create a backup.

```sh
python3 -m stock.arm32.user_area --store-metadata "/path/to/private/mmcblk0.img"
python3 -m stock.arm32.user_area --store-metadata "/path/to/private/mmcblk0p10.img"
python3 -m stock.arm32.user_area --store-metadata "/path/to/private/primary-superblock.bin"
```

The whole image must match the proposed GPT profile first. A raw p10 image includes the 8,192-byte partition prefix. The primary header occupies 1,024 bytes at offset 9,216 in p10. A detached input must contain exactly those 1,024 bytes. Keep it private because it can include identifying fields. Metadata-only results receive zero backup coverage.

The checker supports Linux revision 1 ext headers with 1, 2 or 4 KiB blocks and standard group sizes. It checks block and inode limits, journal indicators and CRC32C when enabled. For p10 or whole images it compares identity and stable geometry against the spare header in group one. In the 4 KiB profile that header starts at byte 134,225,920 in p10. Free counts and mount state may change independently. No file or directory lookup, journal replay or repair takes place. The checker follows the [Linux superblock layout](https://www.kernel.org/doc/html/latest/filesystems/ext4/super.html) and [metadata checksum format](https://www.kernel.org/doc/html/latest/filesystems/ext4/checksums.html).

| Result | What it means |
| --- | --- |
| `primary only` | A detached header passed the checks. Its location, origin and spare are unverified. |
| `matched` | Both checked headers agree on identity and geometry. File contents, directory policies and restore behavior remain unverified. |
| `review` | Examples include an inconsistent spare, recorded errors, pending recovery and a size discrepancy. Preserve the original. |
| `unsupported` or `invalid` | The input falls outside this checker’s profiles or violates a structural check. |

The feature comparisons distinguish the [archived Amaro settings](user-store.md#why-an-mtp-upload-is-insufficient) from the narrow demo geometry. Neither comparison establishes the origin of a volume. The JSON omits UUIDs, labels, paths, timestamps and raw header data.

## Interpret backup coverage

An exact receipt can describe an erased partition. During the same checksum pass the [content check](../stock/arm32/critical_content.py) flags an entirely zero-filled or FF-filled kernel (p1), waveform (p2) or system (p8) image. `other` only excludes those two patterns. A partial partition stays partial. Only a completely supplied p10 with matching receipts gets a header check. A recognized synthetic GPT identifier also triggers a warning. A checksum failure discards all content results.

After all supplied receipts match, `archive_comparison` reports a separate [reference check](../stock/arm32/amaro_reference.py) against the distributed 5.20.3 components used in the [stock test](stock-geometry.md). The `p1_prefix` field covers exactly the first 10,658,807 bytes, excluding the remainder of the 13 MiB partition. The `p8` field covers the entire 1,280 MiB system image. Each result is `missing`, `partial`, `matched` or `different`. A difference can reflect another release or on-device changes. A match cannot identify the installed 5.20.3.0.2 build or establish an authorized restore path. The comparison adds no reads of the bundle and reports no private digests.

Inspect `content_warnings` alongside `complete`. Exit 0 means the requested check passed without warnings. Exit 1 means incomplete, invalid or unsupported input. Exit 2 means coverage or metadata checks returned a result that needs review. A complete checksum match can coexist with a warning. The separate readiness command always withholds hardware installation.

## Which layout is known

Linux reported 30,777,344 sectors of 512 bytes each, with ten named partitions. The [host validator](../stock/arm32/gpt.py) and [ARM32 validator](../src/ao5_gpt.rs) test a proposed standard GPT 1.0 layout. The actual on-device table format has yet to be captured. Rejection means the image fails this particular profile. Preserve an original even when it fails. Never rewrite a table based on these expectations.

The profile requires a protective MBR and two valid, reciprocal headers. Each table has 128 entries of 128 bytes. Validation checks the CRCs, both copies byte for byte, unique identifiers, reserved fields, the ten labels and extents, and unused entries. Neither implementation follows an address from an untrusted header. Unknown partition types and their feature flags remain opaque.

## Run the ARM32 storage simulation

```sh
python3 -m unittest -v stock.arm32.test_gpt stock.arm32.test_private_file stock.arm32.test_user_area qemu.test_storage_trial
python3 -m unittest -v stock.arm32.test_ext_samples stock.arm32.test_user_superblock stock.arm32.test_critical_content stock.arm32.test_kernel_profile
python3 -m qemu.storage_trial
```

The test commands use generated fixtures. The simulator takes the saved AO5 device tree as hardware description and creates a fresh sparse QEMU disk. Neither supplies a private backup to QEMU. To exercise full-size streaming separately, run `ZERO_FULL_BACKUP_TEST=1 python3 -m unittest stock.arm32.test_user_area` on a filesystem supporting sparse files.

The Zero board model uses a power-of-two backing size. The independent [stock geometry test](stock-geometry.md) uses a different eMMC model that accepts the exact physical size. The [simulated controller](../qemu/hw/sd/amaro-msdc.c) can expose at most 30,777,344 sectors with `amaro-msdc.pw7-geometry=on`. It enforces the boundary on every block read and preserves smaller capacities. The backing file is disposable and attached in snapshot mode. Its bytes beyond the presented capacity never become accessible through the read command.

The [trial](../qemu/storage_trial.py) uses a separate `ao5-inspect` microkernel build. The isolated storage task accepts requests only for sectors 0–33 and 30,777,311–30,777,343. The observer checks the exact controller command words and arguments. A valid synthetic card takes 67 reads. A redirected header is rejected after two. Tests also cover a hybrid MBR, invalid secondary header, altered extent, changed label and independently valid but inconsistent tables. The ordinary reader and reset ROM require the normal emulator capacity and disk marker. They reject the PW7-sized test card before requesting any user-area sector. The inspector cannot be packaged by the QEMU FIT builder.

None of this establishes safe access to the physical controller. Stock Linux uses Falcon. Firmware ownership, real bus configuration, the physical GPT and an independent restore environment remain open.
