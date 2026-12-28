# Interrupting stock Linux after leaving Zero

**After an early reset, the next Linux boot detected an unfinished mount, reported ext4 recovery complete and mounted both filesystems.** The file data block we checked stayed intact. The [recorded test](remount-return.json) runs in QEMU with archived 5.20.3 firmware and generated storage.

[Do not flash this build](readiness.md). These results say nothing about restoring a damaged kernel on the physical PW7 running 5.20.3.0.2.

## Why the reset timing matters

The [reader](guest-return.md) opened a book, bookmarked page 2, slept, woke and returned to the library. It requested one restart after confirmation. The host then interrupted Linux once. Each experiment kept one emulator process, the same temporary disk overlay and all its changes across both restarts. Each began with a fresh 15,758,000,128-byte virtual card and two simulated 4 MiB boot areas.

| Observation | Early interruption | Later interruption |
| --- | --- | --- |
| Point of interruption | Linux reported the loop0 user filesystem mount | Linux reported the dm-0 system mount |
| System partition read by Linux before interruption | No | Yes |
| Bytes written by Linux before interruption | 4,096 | 36,864 |
| User filesystem recovery flag before reset | Set | Clear |
| Same flag just after reset, CPUs still stopped | Set | Clear |
| Second startup log | Recovery complete before mounting loop0 | No loop0 recovery message |
| Bytes written during second startup | 36,864 | 8,192 |
| At the second system mount | Both mounts reached, flag clear | Both mounts reached, flag clear |

The first run interrupted the user volume while it still needed recovery. Waiting for the system mount would have missed that condition. Linux wrote to the internal journal header during the second startup in the early case and during the first startup in the later case.

## Which recovery ran

The [boot-stage check](../qemu/recovery_stage.py) found the recovery menu text in `bin/recovery-util` inside the archived AO5 boot image's initial filesystem. The archive's `/init` is a symbolic link to that program. The serial check requires the prompt once per Linux boot, after the kernel reports starting `/init` and before the loop0 mount. No menu item was selected.

This distinguishes two uses of the word recovery here. Linux prints a menu prompt early in startup. Later, ext4 can recover a volume that needs attention. Both depend on the kernel running. Neither demonstrates an [independent way to recover a damaged kernel](../qemu/recovery.md).

## How we checked the result

The [observer](../qemu/remount_return.py) uses the generated ext4 volume to locate its internal journal and the data block for a short text marker in `/edata/ZERO.BIN`. It checks the filesystem starts clean and that the corresponding blocks exist in the generated card.

The host inspected two 4 KiB blocks at each of three pauses. A read-only QEMU export used a Unix socket in a private temporary directory. It had no network listener. The filesystem header passed its checksum and identity checks. Its entire 4 KiB block matched across the reset. The original sample data block matched at all six observations across both experiments.

The [trace checker](../qemu/remount_trace.py) separates those host reads from guest requests by run state, block handle, disk identity, address and length. Zero issued no card transfers or storage controller accesses. Each Linux boot read the primary superblock and the internal journal header before updating the filesystem. All Linux writes stayed within the generated ext4 volume, past the protected 8 KiB prefix. The base disk retained its checksum. The reservation and waveform warnings seen in the [stock control](stock-geometry.md) remained at the end of the second boot.

The recovery message and flag transition show that Linux ran filesystem recovery. We did not establish that there was a pending committed transaction to replay. Comparing one data block cannot verify a complete library, directory metadata, encryption behavior or application state. A simulator reset leaves the virtual disk backend running. A physical power cut can lose cached writes. Neither experiment ran through Kindle Home or tested a physical boot selector.

## Repeat offline

The [release checks](../tests/test_release_evidence.py) need only Python. The generated ext4 tests also use e2fsprogs.

```sh
python3 tests/test_release_evidence.py -v
python3 -m unittest -v qemu.test_remount_trace qemu.test_remount_return qemu.test_recovery_stage
```

For both full experiments, follow the [local 4 MiB model setup](capacity-return.md#replay-offline) through the command that sets `ZERO_CAPACITY_QEMU`. The test needs the archived firmware, saved board inputs, e2fsprogs, `qemu-img` on PATH and permission to bind a local Unix socket. It accepts only an emulator path.

```sh
python3 -m qemu.remount_return --qemu "$ZERO_CAPACITY_QEMU"
```
