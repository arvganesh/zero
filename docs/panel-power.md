# PW7 panel power and wake

**The saved device tree describes the initial display settings. Stock Linux reported different settings during display startup.** Replaying the tree alone would miss that change. The available driver source also names a different power chip. Zero can exercise these display paths in the emulator. It has no verified sequence for driving the physical panel.

## What the PW7 reported

The [wiring check](../qemu/panel_power_map.py) resolves both buses, regulator and GPIO providers from the saved AO5 tree. The [log check](../qemu/panel_power.py) compares the order and values of display events in the saved boot. The [redacted result](panel-power.json) omits the waveform name, calibration value, capture paths and device identifiers.

| Signal | Captured route |
| --- | --- |
| Display power controller | FP9937, I²C0 address 0x3c. This bus also carries the front light. |
| Supply | BD71828 on I²C1, regulator LDO4. The device tree requests 3.3 V. Actual rail state is unknown. |
| Enable | BD71828 output 1, named EPDEN. |
| Display interrupt | SoC pin 1 through the pin controller. The two occurrences of line 1 have different providers. |
| Other signals | SoC pins 71 and 74. The default and disabled pin groups give the interrupt pin different bias settings. |

The tree's panel node, pins and supply appear at lines 1116–1146, 924–964 and 1337–1342 in the local decompilation. The saved boot log identifies FP9937 at lines 758–761. Lines 773–787 show the p2 mount, discovery of one waveform, the display probe and the module load. The reported waveform path agrees at discovery, load request and load completion. The module log cannot establish the waveform file's size, contents or suitability.

| Observation | XON delay | XON length | Night-mode delay |
| --- | ---: | ---: | ---: |
| Before the display probe | 500 | 2510 | 3010 |
| During the probe | 500 | 2500 | 3000 |

These are raw log fields. The driver also reported a fallback for the missing `sw_hgd` property. The evidence establishes the order of events. It cannot identify the cause of the timing change, confirm calibration, or show that an image reached the panel.

## Limits of the source comparison

The [two archived source releases](paperwhite-review.md) contain the same examined Bellatrix V4 configuration, HWTCON V2 and FITI High sources. The reported device release is 5.20.3.0.2. These references are to the archived Linux 5.15 source under `drivers/misc/mediatek/`, except for the configuration file.

| Source location | Why it matters |
| --- | --- |
| `arch/arm/configs/mt8113-bellatrix-v4_defconfig` lines 203 and 210–211, `hwtcon_v2/Makefile` lines 3–7, `pmic/fiti_high/fiti_core.c` lines 1358–1360, 1428 and 1456–1459 | The selected source names FP9935. It cannot confirm FP9937 behavior. |
| `pmic/fiti_high/fiti_core.c` lines 576–616 and `fiti_core.h` line 199 | The wait for power-good can repeat. A per-attempt timeout leaves total waiting time unbounded. |
| `pmic/fiti_high/fiti_core.c` lines 536–561 and 675–710 | A regulator failure can be logged. Software can indicate off while supply work remains pending. |
| `hwtcon_v2/hwtcon_core.c` lines 515–552, 577–591 and 3064–3084 | Waveform parsing, power configuration and power-good are distinct steps. A successful load alone cannot confirm all three. |
| `hwtcon_v2/hwtcon_fb.c` lines 1066–1119 and `hwtcon_driver.c` lines 1361–1381 | The driver can fall back after repeated zero readings. Resume requests a new sample. A battery reading cannot verify the current panel temperature. |
| `pmic/fiti_high/fiti_core.c` lines 936–945 and 1234–1266 | Device calibration and waveform parameters can affect settings. No calibration value has been exported or programmed here. |

Before physical display use, establish the exact driver and panel match, waveform contents, calibration source and temperature policy. A driver needs a bounded overall deadline, evidence of power-good for the present cycle and confirmation of supply shutdown. The current report keeps all those checks open.

## What the updated reader passed

The [new simulator results](panel-return.json) are separate from the [earlier full rehearsal](zero-readiness.json). The ARM32 Bellatrix display code changed. Older emulator results describe their recorded builds.

* The [writeback test](../qemu/wrot_trial.py) repeated a completed virtual transfer and left its completion pending before opening a book, closing the cover or waking. The reader stopped before altering either 2,157,312-byte buffer in all three cases. The control restored the same page after wake. Each trial used a synthetic device tree and shelf, with no attached disk.
* The new high-memory reader's digest also matched the reader in the fresh [cold-start trial](stock-return.md). Archived Linux mounted both filesystems after a normal session, a rejected layout and an intentionally stalled variant. The Mac selected each restart in a fresh VM. These three cases were separate from the display fault injections.
* The two display models still agreed across ten screens. All six [page confirmation cases](panel-recovery.md) matched the earlier results. In the separate KOReader tests, the guest pause request and the paired simulator’s stop acknowledgement were both set while the wake scan was pending. An incomplete frame never produced a resume message.

## Automatic return after an unconfirmed frame

The ordinary reader ends the session on a display error. Originally this also shut down the monitored emulator before its timer could fire. The [reader](../src/bin/micro.rs) now checks for a valid [monitor request](../src/bin/boot_ack.rs) in the optional `sim-live-watch` build. On a rejected scan it stops the foreground task, withholds further progress signals and leaves the independent emulator timer running. Without a working timer a reader given that request could wait indefinitely.

The [three recorded runs](panel-watch.json) used the same ARM32 reader binary, a generated library and two in-memory 4 MiB boot areas. Both the QEMU settings and the Linux log had to confirm the geometry. Times are virtual and measure the interval between the observed failure and the reset event. They exclude the subsequent Linux startup.

| Run | Last confirmed screen | What happened |
| --- | --- | --- |
| Startup | None | An old frame-end signal and a release from lookup table 32 were still set. Zero refused the first frame and never declared Home ready. The startup timer reset the guest after 3.93 seconds. |
| Cover wake | Standby after seven frames | A prior writeback completion was pending. Zero left both buffers unchanged and withheld the resume message. The runtime timer reset the guest after 2.50 seconds. |
| Healthy control | Return confirmation | After 118.52 seconds of quiet reading the reader entered idle standby, woke to the same bookmarked page 2 and completed the requested return. The timer never expired. |

In each run the [test harness](../qemu/panel_watch.py) followed one VM and one disposable disk overlay through one reset. The host issued no reset command. Zero made no card accesses. Archived 5.20.3 Linux started, mounted the user store and mounted dm-0. The only observed virtual disk writes after the reset went to partition 10 in the overlay. The base image stayed unchanged. The waveform and memory reservation warnings remain.

These runs cover memory-only reading. They do not exercise a persistent journal, confirm that the full Kindle interface started, or establish a physical recovery route. The board model supplies both the initial launch and the independent timer. A PW7 still needs a demonstrated temporary launch and a recovery method that works when stock Linux cannot start.

## A failed turn with a saved bookmark

The [journal trial](../qemu/panel_journal.py) tests the separate `sim-live-journal` build. Zero opened a book, advanced to page 2 and set a bookmark. Those actions produced three verified 512-byte writes in a private 33,280-byte progress file. The simulator then replayed the last writeback completion and sent a tap for page 3. The pending image changed, both display buffers kept the bookmarked page, and the trace showed no journal access after the replay.

The virtual watchdog restarted the guest and archived Linux mounted both filesystems. A fresh emulator process with new RAM and a new virtual disk reopened the same progress file. Zero recovered generation 3 and drew the bookmarked page 2 pixel for pixel. It issued no new journal writes and returned to archived Linux on request. The file and screen hashes matched the earlier [bookmark test](save-return.md).

The [paired results](panel-journal.json) distinguish writes to the simulated progress file from card activity. Zero never used the virtual stock card. Actual eMMC persistence after a power cut remains unknown.

## Repeat offline

The first command uses the existing private capture and log. The next command exercises generated inputs and runs optional capture checks when the files are present. The Bellatrix trial needs a local simulator, Mac font tools, dtc and the ARM32 build prerequisites described in the [emulator notes](../qemu/README.md).

```sh
python3 -m qemu.panel_power
python3 -m unittest -v qemu.test_panel_power_map qemu.test_panel_power qemu.test_wrot_trial qemu.test_panel_watch qemu.test_panel_journal
python3 -m qemu.wrot_trial --qemu "$ZERO_BELLATRIX_QEMU"
python3 -m qemu.cross_display --qemu "$ZERO_BELLATRIX_QEMU"
python3 -m qemu.panel_trial
python3 -m qemu.stock_return --qemu "$ZERO_BELLATRIX_QEMU"
```

For the three monitored runs and the journal pair use the [4 MiB emulator](capacity-return.md) with the local archived Linux inputs. Each launch creates a fresh virtual disk. The healthy control takes about three minutes.

```sh
python3 -m qemu.panel_watch --qemu "$ZERO_CAPACITY_QEMU" --startup
python3 -m qemu.panel_watch --qemu "$ZERO_CAPACITY_QEMU"
python3 -m qemu.panel_watch --qemu "$ZERO_CAPACITY_QEMU" --healthy
python3 -m qemu.panel_journal --qemu "$ZERO_CAPACITY_QEMU"
```

A matching log means the expected events were present. No command here verifies electrical behavior, tries a device boot or authorizes a flash.
