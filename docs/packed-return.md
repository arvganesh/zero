# Rebuilding a complete virtual PW7 user area from gzip parts

**The Mac reconstructed all 15,758,000,128 user-area bytes from 15 compressed parts after the original simulated disk was removed.** The [saved result](packed-return.json) covers a generated disk, archived 5.20.3 software and the [4 MiB boot area model](capacity-return.md). No physical partition data or boot images were used.

## What ran

1. The [test](../qemu/packed_return.py) created a disk with both GPT copies, ten partitions, the archived kernel and system, and a generated ext4 user volume. It wrote distinct boundary markers into seven otherwise empty simulated partitions. A separate pass recorded the whole disk digest.
2. It generated source receipts and delivered the final split file first. Only one uncompressed split file was staged at a time. The first 14 sets earned zero complete-image credit. After the last piece arrived, the verifier checked both tables, all source checksums and the known test identifier.
3. The test removed the original disk and staged inputs. The [local reassembler](user-area.md#rebuild-a-local-copy) replayed each compressed stream into a new sparse file and reread the result against each original split receipt. The test then compared the entire result against the earlier whole-disk digest. It also validated the rebuilt GPTs and ext4 headers.
4. A separate pass read the rebuilt disk in 12 regions, covering the head, p1 through p10 and the tail. All 12 checksums agreed with those computed from the compressed archive.
5. The emulator used separate archived boot components. Linux identified both 4 MiB boot areas and mounted user storage and dm-0. Only p10 received stock writes in the disposable overlay. The underlying disk checksum remained unchanged. The reservation and waveform warnings persisted.

The gzip payloads totaled **565,388,848 bytes**. This disk is mostly zeroes. The figure cannot predict compression on a Kindle with personal or encrypted data. Plan for the [raw size](user-area.md#check-available-space) plus overhead, a source piece and free space for other applications. Use private local external storage when necessary. The tool leaves a 64 MiB margin before each write. Concurrent allocations can still exhaust the volume.

The Mac controlled the temporary storage and selected the startup environment. The experiment ended at the system mount, before Home. It cannot establish a physical recovery path, a reversible native boot or compatibility with installed 5.20.3.0.2.

## Pack existing local split files

The [packer](../stock/arm32/pack_split.py) only handles existing private files. It never connects to the Kindle. Use a source directory and a separate, initially empty destination on a filesystem supporting ownership, private modes and hard links. The destination must be mode 0700. The source can be 0500 or 0700. Source files must be 0400 or 0600. Keep both outside the project, disposable build directories and cloud sync. **Gzip provides no encryption.** Preserve your original independent copy.

The source must have the original complete 15-line `SHA256SUMS` for uncompressed files `mmcblk0.img.000` through `mmcblk0.img.014`. These are the [split layout](user-area.md) names. The packer never creates missing source receipts. To process all available inputs in a complete source directory, run the following from the project root.

```sh
python3 -m stock.arm32.pack_split --source "$HOME/PW7-local/source" --into "$HOME/PW7-local/packed"
```

For one piece at a time, include the same unchanged catalog alongside the currently available piece. This example takes the last piece. Repeat with each available zero-based index. Input order is arbitrary.

```sh
python3 -m stock.arm32.pack_split --source "$HOME/PW7-local/source" --into "$HOME/PW7-local/packed" --piece 14
```

Each piece is hashed while being compressed. The packer reads the temporary gzip file back and checks the uncompressed digest before publishing a new name without overwriting anything. Repeating a piece verifies the existing copy. The final invocation additionally checks every part together. The source is left intact. The destination contains a byte-for-byte copy of the source catalog and one standard gzip file per part, such as `mmcblk0.img.014.gz`. The catalog still refers to **uncompressed** bytes.

| Exit | Meaning |
| --- | --- |
| 0 | All pieces, original receipts and both GPT copies matched, with no content warning |
| 1 | Unverified. Inspect permissions, available space, source catalog and any incomplete files |
| 2 | Every byte matched its receipt but content needs review. The known virtual disk receives this status |
| 3 | The selected piece passed. The full set is incomplete |

An interruption can leave private files behind. A repeat with a different catalog, a corrupt existing part, or unrelated files in the packed directory fails. Preserve questionable evidence separately. For a fresh attempt use a new empty private directory. The [decoder](../stock/arm32/gzip_piece.py) checks the exact size, trailer and CRC, and rejects extra members, trailing data and unexpected expansion. An input file can be at most 1 MiB larger than its uncompressed part.

## Verify without extracting

These commands stream data in memory. The first checks a complete packed directory. The second compares it directly with an independently acquired original or readback, which can use any full layout. Both operate on local files only.

```sh
python3 -m stock.arm32.user_area --bundle "$HOME/PW7-local/packed"
python3 -m stock.arm32.compare_backup --before "$HOME/PW7-local/packed" --readback "$HOME/PW7-local/readback"
```

## Check a second catalog

When only checksums from a separate readback are available, put that complete `SHA256SUMS` alone in a different private directory. Its names can use the whole, split or region layout. For example, a 12-row region catalog can localize disagreements in an archive split into 15 pieces.

```sh
python3 -m stock.arm32.receipt_check --before "$HOME/PW7-local/packed" --receipts "$HOME/PW7-local/readback-receipts"
```

The [checker](../stock/arm32/receipt_check.py) verifies the retained backup and rehashes its full contents using the second catalog’s boundaries. Exit 0 means agreement, 2 lists differences and 1 means unverified. Read `review_required` and `content_warnings` even on agreement. The content checks cover only the retained backup. A stale original receipt invalidates all tentative comparisons. The second disk and its GPTs are never read by this command. Directly compared and verified readback bytes stay at zero. Copying the first catalog into a second directory cannot demonstrate a readback.

## Reproduce the rehearsal

Run the small tests with Python alone. The optional full-size tests use sparse synthetic files. For the full emulator run, follow the [private setup](capacity-return.md#replay-offline) with the 4 MiB model, archived inputs and at least 4 GiB free on a sparse-capable temporary filesystem. The runner accepts an emulator path only.

```sh
python3 -m unittest stock.arm32.test_reassemble stock.arm32.test_pack_split stock.arm32.test_gzip_piece stock.arm32.test_receipt_check qemu.test_packed_return
python3 tests/test_release_evidence.py -v
ZERO_FULL_BACKUP_TEST=1 python3 -m unittest stock.arm32.test_reassemble stock.arm32.test_receipt_check stock.arm32.test_user_area stock.arm32.test_compare_backup
python3 -m qemu.packed_return --qemu "$ZERO_CAPACITY_QEMU"
```
