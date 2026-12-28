# Checking a PW7 readback against the original

**Physical recovery is unverified.** The two retained 4 MiB boot images cover none of the ten numbered partitions. We have no verified full user-area backup or independent post-restore readback from the PW7.

The [offline checker](../stock/arm32/restore_check.py) can inspect one boot pair or compare two supplied sets. In comparison mode it verifies the GPT copies and receipts, compares both boot areas in order and names any changed user-area regions. It never writes to the supplied files or opens a device.

## Why the file contents matter

The [generated trial](restore-check.json) compares **15,766,388,736 bytes** per case. A 4 KiB test file inside an ext4 volume has a zero sector between nonzero data. The first simulation leaves old data in that sector. Both partition tables validate, both ext4 header checks pass, and `e2fsck -fn` reports a clean filesystem. Reading the file with `debugfs` still returns the wrong 512 bytes. Each side has its own valid checksums.

| Temporary readback | Difference reported | Exit |
| --- | --- | --- |
| One zero sector skipped inside the file | p10 userdata | 2 |
| Correct file, reversed boot images with fresh receipts | boot0 and boot1, reversed | 2 |
| All three areas in order, correct file | Matched, generated disk flagged for review | 3 |

Run `python3 -m qemu.restore_trial` from the project root to repeat the [test](../qemu/restore_trial.py). It requires Python 3.11+, e2fsprogs and sparse temporary storage. It accepts no input paths, creates fresh temporary files, and removes them on exit. It streams over 140 GB of logical data across multiple passes. The synthetic boot images contain patterns, and the generated disk cannot boot a Kindle.

## Check one boot pair

The two retained backups on the Mac passed their original receipts. BL2, U-Boot and TEE matched the archived 5.20.3 components in boot0, and QuickBoot matched in boot1. The remaining boot0 bytes were zero. The first 16,504 bytes of boot1 were nonblank. This last check only distinguishes uniform fill from other data. It says nothing about whether any private values are correct. The report omits private bytes, paths, identifiers and digests.

Use the parent containing both retained directories described below. A user-area image is unnecessary for this mode.

```sh
python3 -m stock.arm32.restore_check --inspect-boot "$HOME/PW7-local/original/boot"
```

Exit 0 means the [reference ranges](../stock/arm32/boot_profile.py) and limited fill checks matched. Exit 3 means the receipts passed but content needs review. Exit 1 discards the profile because the pair or receipts could not be verified. Different firmware can legitimately differ. **A match cannot identify the installed release or establish a working recovery path.**

In a two-set comparison, the top-level `boot_pair_reversed` checks whether one capture reverses the other. Each entry under `boot_profiles` separately checks whether U-Boot and QuickBoot occupy each other's expected locations. That catches the case where both captures have the same two areas mislabeled, even when all bytes agree.

## Checking existing local files

Use different captures from the same unit. A copy of the original can match perfectly while telling you nothing about the restored device. Collecting a readback before normal startup matters because starting the OS can change persistent data. The checker cannot establish who made either capture, when, or whether the storage was idle.

From the project root, with the following four directories already available locally, run

```sh
python3 -m stock.arm32.restore_check \
  --before ./original/user --before-boot ./original/boot \
  --readback ./returned/user --readback-boot ./returned/boot
```

- Each `user` directory follows a [complete user-area format](user-area.md) with its original `SHA256SUMS`. The formats can differ across the two sides.
- Under each `boot` parent, `boot0-backup` holds `boot0.img` and `SHA256SUMS`. The sibling `boot1-backup` holds `boot1.img`, `sha256.boot1.txt`, `mac.boot1.sha256` and `status.boot1.txt`. The checker uses the project's [retained receipt format](../stock/arm32/backup_audit.py). Preserve the original receipts. Generating new ones from suspect files cannot establish their integrity.
- Use owner-only directories (0700) and regular files (0600). Use direct paths without links or parent traversals. Keep captures private and separate from builds and source archives.
- Add `--compact` only if both user bundles are [compact exports](compact-backup.md). This compares 31,474,176 bytes including both boot areas. It omits p3 through p10 and always requires review. There is no automatic fallback to partial coverage.

| Exit | What the result means |
| --- | --- |
| 0 | All selected bytes in a full comparison matched and the limited content checks raised no warning. |
| 1 | Evidence missing, invalid, reused, inaccessible or changed during comparison. The result discards all tentative differences and counts zero bytes. |
| 2 | The receipts validated but some bytes differ. Check `different_regions` and `boot_pair_reversed`. |
| 3 | Bytes match but coverage is partial or a content warning needs review. |

Check `content_warnings` on **both** sides. The checks can flag a generated GPT identifier, erased boot areas, blank kernel, waveform or system partitions, unfamiliar kernel structure and inconsistent user-store headers. Both boot images in a single pair must have distinct contents. A warning about the archived AO5 kernel refers to 5.20.3. It cannot establish what shipped on 5.20.3.0.2.

These checks exclude eMMC configuration registers, RPMB and other state outside the three byte ranges. No exit code demonstrates a way to start the device after a failed boot, validates a payload, or grants [hardware readiness](readiness.md).
