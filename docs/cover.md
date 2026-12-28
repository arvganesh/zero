# Simulated magnetic cover

Start Zero on your Mac with `python3 amaro.py reader` or `python3 amaro.py reader --ko`. Type **`{`** in the launching terminal to close the simulated cover and **`}`** to open it. On a US keyboard these are Shift plus the left and right bracket keys.

Closing the cover saves the visible frame and enters [reader standby](power.md). KOReader checkpoints reading time through the same hook as manual sleep. Opening the cover restores the previous frame and consumes the open event. The next independent tap or key acts normally. Open the cover before pressing **q** to quit.

| Current state | Close `{` | Open `}` |
|---|---|---|
| Awake, cover open | Enter standby | Ignore |
| Asleep, cover open | Stay asleep and require an open event | Ignore |
| Asleep, cover closed | Ignore | Resume |

While closed, taps, motion, releases and ordinary reader keys cannot wake Zero. Simulated supply events can update the power label without unlocking the cover. A [low battery warning](low-battery.md) already on screen stays visible when the cover closes. A close event itself does not count as a battery alert. Repeated events never nest standby or turn a page. The simulator starts each session with its cover open.

## AO5 sensor trial

The separate **sim-lid** build takes its cover state from simulated GPIO14. It ignores both brace keys. In the [diskless ARM32 trial](lid-trial.json), Zero restored the same page twice. A tap while closed, a navigation key during a bouncing close and a false open key all left the page unchanged. A fresh tap after opening reached page 2.

| Operation | Observed in the recorded run |
| --- | --- |
| Stable high until standby was visible | 306 ms |
| High shortly after a brief reopening | 3.017 s |
| Shared interrupt path | 6 Hall interrupts and 4 touch reports |
| Peripheral access | 0 GPIO writes and 0 storage controller events |
| Invalid sensor configurations | 10 rejected before peripheral access |

Times include the standby redraw. The [state machine](../src/lid.rs) cancels a touch on the first high sample and blocks navigation immediately. It requires 250 ms of stable high to close, or a fresh 3 seconds of high after an opening in the last 3 seconds. Low cancels a pending close. The [input service](../src/bin/touch.rs) arms the opposite level on EINT14 and acknowledges EINT15 separately for touch. Only the input task maps the GPIO input page, read-only. The model assumes pin setup is already complete.

The [trial](../qemu/lid_trial.py) drives a local QEMU input through a socket pair and checks the seven displayed frames and the interrupt trace. An earlier run failed the aggregate report check without retaining the failing field. Five repeats passed before the debounce key test was added. The updated trial passed three consecutive runs. Timing bounds stayed fixed. This leaves the original failure unexplained.

## Evidence and limits

The [saved route summary](lid-map.json) uses the private AO5 device tree and Linux log. The tree describes an `amzn,hall` sensor, `hall_int_n` on GPIO14, input enabled, bias disabled and `enable-active-high`. The controller uses a register page at `0x10005000` and EINT at `0x1000b000`. The parent interrupt is SPI 86, GIC ID 118. The Hall node declares neither a direct interrupt nor a wake source. The tree alone cannot establish closed polarity.

The archived **5.20.3** source provides the working interpretation. The owner reports **5.20.3.0.2** on the PW7. Binary equivalence and actual electrical levels remain unverified.

* In `drivers/char/eink_hall.c` lines 52–68, 104–110 and 479–512, high means closed and low means open. Lines 317–410 implement delayed close and suppression of duplicate open events. Lines 542–545 and 580–599 select falling edges during suspend and resample after resume. Zero models the visible delays while awake. Linux uses asynchronous events and dual edges during ordinary operation.
* In `drivers/pinctrl/mediatek/pinctrl-mtk-mt8113.h` lines 152–155 and 618–621, pins 14 and 62 map to the same numbered EINT lines. The companion `mtk-eint.c` implements trigger selection and dual-edge handling. The PMIC route is separate. In `drivers/misc/rohm-bd71828-hall.c` lines 246–270 the probe can return before registration.
* The BD71828 on pin 62 and the pogo dock both declare wake capability. The saved boot log reports the pogo dock unavailable. The archived MFD and GPIO keys drivers (`drivers/mfd/rohm-bd71828.c` and `drivers/input/keyboard/gpio_keys.c`) handle an interrupt-only power key. The separate `POWERON_SHORT` message in `drivers/power/supply/bd71827-power.c` cannot establish a second press.

The saved log shows Hall probes, power key registration and a short press followed about 2.3 ms later by touch unlock. Touch was ready about 288 ms later. There is no recorded lid transition, system suspend cycle or wake cause. See the [stock Linux observations](pw7-power.md) for the distinction between touch sleep and system sleep.

### Register cross-check

For pin 14 the archived MT8113 code agrees with the address used by the model. Under `drivers/pinctrl/mediatek/`, `pinctrl-mt8113.c` lines 377–391 select an input offset of zero, 32 pins per port and a 16-byte port stride. Applying `mtk_get_port` and `mtk_gpio_get` in `pinctrl-mtk-common.c` lines 65–69 and 817–831 gives port 0 and mask `0x4000` at `0x10005000`. The output latch and direction registers are at different offsets (`0xa0` and `0x140`).

The generic EINT table in `mtk-eint.c` lines 30–49 places acknowledgements at offset `0x40`, polarity set at `0x340` and clear at `0x380`. The [trace checker](../qemu/lid_trial.py) requires the opposite trigger for each sampled level and a separate `0x8000` acknowledgement for touch. The Linux edge routine also rereads the pin while selecting polarity. The virtual level-triggered test relies on the model latching a current level when unmasked. It cannot prove the physical controller preserves every edge.

## Reproduce

Check the archived reports and synthetic fixtures offline with Python. The local tree and log enable additional capture checks.

```sh
python3 -m unittest -v qemu.test_lid_map qemu.test_lid_trial
```

With the private capture and [local Bellatrix4 model](capacity-return.md#replay-offline) available, run the isolated sensor test from Zero.

```sh
python3 -m qemu.lid_map
python3 -m qemu.lid_trial --qemu "$ZERO_CAPACITY_QEMU"
```

For the ordinary terminal-controlled reader, use the local Amaro emulator.

```sh
CARGO_TARGET_DIR=target/cover-run INKLAB_TEST_KO=1 python3 qemu/test_cover.py -v
```

The tests use temporary profiles, synthetic gauge readings and headless QEMU. They check duplicate events, a close during manual standby or a low battery warning, power updates, blocked touches and keys, exact frame restoration and the first independent page turn. Omit `INKLAB_TEST_KO=1` to run just the native reader tests.
