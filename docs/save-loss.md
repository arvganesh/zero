# Reading when Zero cannot save

If the reader cannot trust its progress file, the page heading changes to **Saving disabled**. You can keep reading. Before a restart, Zero warns **Unsaved changes will be lost on restart.** In the [recorded trial](save-loss.json), an attempt to save page 3 failed and the next launch recovered page 2 with its bookmark intact.

[View the page after a failed save](room/save-disabled.png) · [View the restart warning](room/unsaved-restart.png)

This behavior was tested in the monitored ARM32 reader in QEMU. [Do not flash this build](readiness.md). The progress controller and the restart mechanism exist only in the emulator.

## Five launches with one progress file

Each launch used fresh RAM, the same three sample books and a new simulated stock disk. The starting file held a confirmed page 2 bookmark at generation 3. The third case changed a cover in a different book to check whether the reader detects a mismatch even when the first book is identical.

| Launch | Progress available to Zero | Sector reads | Result |
| --- | --- | ---: | --- |
| No journal requested or attached | None | 0 | Opened at page 1 and turned to page 2 |
| Old serial save marker | None | 0 | Ignored the saved order and appearance without selecting the old writer |
| File belongs to a different library | None | 0 | Checked the first identity word once per book and stopped |
| Matching file rejects the first write | Confirmed page 2 | 8 | Tried page 3 once, returned to page 2 with the warning and kept the previous save |
| Healthy file after restart | Confirmed page 2 | 6 | Reopened the bookmark without another save |

The [trace checker](../qemu/save_trace.py) distinguishes a device header read during setup from a reader sector request. In the fourth launch the reader read both slots for each of three books and rechecked the first pair before saving. The device rejected the write before changing any bytes. Its flush counter stayed at zero. The original 33,280-byte file kept its contents, identity and modification time throughout. The [interrupted save trial](save-return.md) covers a different failure where part of the record reached the file.

The [test](../qemu/save_loss.py) compared the denied and healthy page 2 images. Only the caption changed. The four warning dialogs had identical interiors. Against the ordinary restart dialog, every changed pixel was on the warning line. All five runs restored the same page after closing and opening the cover on battery, while charging and back on battery. The power model recorded 90 register reads and zero writes across 15 cover cycles.

## What the restart establishes

The reader requested one reset per launch. The watchdog stayed quiet. Zero issued no stock card reads or writes. Archived 5.20.3 Linux reached init and mounted the generated user store and dm-0. Linux writes stayed in the disposable overlay for partition 10. The stock disk checksum held. The [startup checker](../qemu/stock_geometry.py) rejects reported filesystem, journal and disk errors during the observation window, including a read-only remount after a successful mount.

The test ends before Kindle Home. The simulated reservation and waveform warnings remain. The first case supplies a library with no journal binding. A [separate regression test](../qemu/test_save_loss.py) starts the same machine with a library that expects the missing controller. On this emulator it displayed the same warning and completed the same restart. The trace counts device callbacks. It cannot rule out CPU loads to an unmapped address. Neither case tests loss of a controller during an active save or a physical power cut. The real PW7 runs 5.20.3.0.2 and still needs independent recovery and a reversible boot.

## Replay offline

The saved reports and generated trace tests need no USB connection.

```sh
python3 tests/test_release_evidence.py -v
python3 -m unittest -v qemu.test_save_loss qemu.test_loss_trace qemu.test_stock_geometry
```

To repeat the live guest runs, follow the [4 MiB emulator setup](capacity-return.md#replay-offline) and use the local archived firmware and board inputs. The optional screenshots directory must be new.

```sh
python3 -m qemu.save_loss --qemu "$ZERO_CAPACITY_QEMU" --screens target/save-loss-screens
```

After exporting `ZERO_CAPACITY_QEMU`, run the separate missing-controller test with the same local inputs.

```sh
ZERO_TEST_SAVE_LOSS=1 python3 -m unittest -v qemu.test_save_loss.StorageLoss.test_expected_controller_missing_at_start
```
