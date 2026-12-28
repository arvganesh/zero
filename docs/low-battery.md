# Low battery standby in the Mac simulator

The interactive Zero reader checks the Mac's internal battery when you press a key or begin a touch. At **5% or below**, an explicit **discharging** reading puts the reader in standby and shows **Mac battery low**. That first action is consumed. Tap or press a key to wake and continue on the same page. The wake action is also consumed. You can quit with **q** while awake at any battery level.

Zero warns once per observed low period. A later key, touch, standby redraw or wake that sees **charging** or a valid reading of **8% or higher** enables a future warning. Moving between 5% and 6–7% does not repeat it. The warning state is local to the running reader. Recovery between inputs can go unobserved.

## Status and persistence

- The Mac monitor takes an initial sample and normally updates the shared gauge every 30 seconds. A sample alone never interrupts reading or wakes a sleeping reader. The cover uses a single sample for the percentage, charging bolt and warning. A redraw removes the low-battery prompt if the Mac is no longer reporting discharge at 5% or below. A missing sample hides the prompt without enabling a repeated warning.
- Missing, malformed, contradictory or unavailable readings cannot trigger standby. A reported percentage without an explicit discharge state cannot trigger it either. The simulator's power demo keys only update the separate simulated status.
- The native reader retains its latest checkpoint. KOReader uses the normal pre-sleep reading-time checkpoint and excludes standby from its pace estimate. Zero restores the last displayed frame after wake. An open text editor still needs its usual save action. Standby does not make unsaved edits durable.
- This policy suspends the reader UI. It does not suspend macOS, shut down hardware or manage a charger. It makes no claim about a physical Kindle battery or power consumption.

The separate [closed-cover trial](standby-return.md) reads the virtual Kindle power chip. That chip has no verified percentage source, so the Mac warning threshold does not apply there.

## Verify offline

The lower-level QEMU launcher starts with an unavailable gauge. Only the interactive monitor opts into live Mac readings. These tests inject synthetic gauge words into private simulator RAM, with zero changes to the Mac's own power settings.

```sh
python3 qemu/test_battery.py -v
CARGO_TARGET_DIR=target/low-power INKLAB_TEST_KO=1 python3 qemu/test_low_battery.py -v
```

The diskless test compares full Home and reading frames with the card reader, simulates a 5% warning on touch, verifies the restored page pixels, then checks that the next touch turns a page and saves progress. The KOReader test requires the normal local simulator assets. Omit `INKLAB_TEST_KO=1` for the native ARM32 reader alone.
