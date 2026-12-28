# Front light in Zero

Tap the **sun** on Home or above a page in the native reader. In KOReader, tap the book title and choose **Light**. The native **Aa** menu also shows the two current levels. Tap **Done** or **Back** to return to the same screen.

![Zero front light controls with the Bedtime preset selected](room/zero-front-light.png)

Tap a slider or drag along it, then lift your finger to apply the setting. The **−** and **+** buttons move one step. Both sliders run from 0 to 24. Brightness 0 leaves the paper visible in simulated ambient light.

| Preset | Brightness | Warmth |
| --- | ---: | ---: |
| Off | 0 | Keeps the existing value |
| Daylight | 24 | 0 |
| Bedtime | 8 | 12 |

Light mode starts with Daylight and dark mode starts with Bedtime. Change one without affecting the other. The two pairs are shared across books in a profile. Switch modes in reading preferences or press **d** while reading. [Standby](power.md) turns off the simulated light. Waking restores the previous screen and its lighting. The wake tap cannot move a slider.

## Try it on a Mac

Use the [AO5 simulator](../qemu/README.md) built with the front-light display property. From the Zero project directory, run one of these commands.

```sh
python3 amaro.py reader --ko
python3 amaro.py reader --ram-shelf --samples --no-state
```

In the terminal, uppercase **L** opens or closes the controls. Use **−** (the minus key) and **+** for brightness, **,** and **.** for warmth, and **0**, **1** or **2** for the presets in table order. Enter or Escape returns to the previous screen. Lowercase **l** still opens the library from the native reader.

## What is saved

The Mac saves both pairs in a private 16-byte `frontlight.bin` beside the profile. The regular reader, [journal mode](journal.md) and [cold restart reader](cold-progress.md) each use their selected profile directory. With `--no-state` the settings last until quit. When a record fails validation, the reader uses temporary defaults and leaves the file alone. The [reader profile backup](exchange.md) includes the settings file when present. A normal exit checks for a final change. A forced shutdown between an adjustment and the next quarter-second sample can lose that change.

## What the simulator checks

The [ARM32 controls](../src/bin/room_light.rs) send a brightness and warmth pair to the QEMU display on refresh. They publish the preference only after panel completion. Skipping an adjustment at the end of a slider avoids a redundant refresh. The [display model](../qemu/hwtcon.md) colors the visible surface while preserving the grayscale page in memory.

The first command below uses generated fixtures. The second includes the KOReader companion and requires its local dependencies. The third uses the saved AO5 tree and memory inventory with the sample books.

```sh
python3 -m unittest qemu.test_light_model qemu.test_light_map qemu.test_light_profile qemu.test_frontlight
INKLAB_TEST_KO=1 python3 -m unittest qemu.test_frontlight.Controls.test_ko_sheet
python3 -m qemu.light_trial
```

The [cold boot trial](../qemu/light_trial.py) compares every RGB pixel with the expected result from the guest's grayscale buffer on 27 screens across two launches. It checks that the light goes off in standby, the same page returns, both sets of preferences survive a restart and lighting changes cause no extra reading-position saves.

The [saved hardware evidence](front-light-hardware.md) identifies the FP9967 and two registered channels. The simulator uses an illustrative color model. It does not program the physical controller, calibrate brightness, measure current or demonstrate suspend on the PW7. The captured ambient sensor is disabled, so the controls are manual.
