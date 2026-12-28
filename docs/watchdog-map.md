# AO5 watchdog evidence

Stock Linux reported a **31-second timeout**. The saved log shows repeated watchdog service roughly every **15.5 seconds**. The time available when another program takes control remains unknown. The simulator must allow for a timer already close to expiry. The separate [startup recovery simulation](boot-watch.md) starts a new timer at virtual reset and leaves that handoff question open.

A separate [timer trial](flight-return.md) exercises the risk of a short remaining deadline at launch. It cannot establish the physical timeout, ownership or reset destination.

The [foreground watchdog test](inherited-trial.md) kept Zero alive through 35 seconds of simulated standby. A frozen reader and a failed first frame both triggered automatic resets. This tests a QEMU-only profile. The physical timer and recovery path remain unverified.

The [Amaro RAM correction](msdc-trial.md) removes a color-display register that intercepted Linux directory reads. Two of six starts on the original model failed. All six starts on the corrected model reached the early service milestone. The affected emulator must be rebuilt. This change applies only to simulation.

The [extended stock startup test](toprgu-return.md) found a storage risk after the earlier mount checkpoint. Stock Linux issued 2 GiB of unique discard requests on a generated disk with blank p5, p7 and p9. A second boot of that overlay issued none. In a stock-only comparison, a missing version record on p5 triggered a 1 GiB discard of p7. With the matching record in place, all three sampled blocks survived. A separate virtual timer also reset a responsive Zero reader in standby. Neither result establishes the behavior of physical eMMC or the PW7's reset circuit.

## Recorded on the PW7

| Observation | Saved evidence |
| --- | --- |
| MediaTek TOPRGU watchdog at `0x10007000`, length `0x1000` | `pw7-diagnostics/live/hardware.dts` lines 395–401 and `live/iomem.txt` line 3 |
| MT8512 and MT6589 compatible strings, SYSIRQ SPI 57, flags 2, GIC INTID 89 | The same node and inherited interrupt parent. The Linux board source labels flags 2 as falling edge. |
| `registered-in-atf = <1>` and one reset specifier cell | Properties of the same TOPRGU node |
| Connectivity describes the first 256 bytes of that window too | `/consys@18002000` second register range, `hardware.dts` line 2587 |
| Watchdog 0 start status 8, timeout 31 seconds, nowayout 0 | `pw7-diagnostics/dmesg.txt` lines 461–464 |

The older U-Boot source at `arch/arm/dts/mt8512.dtsi:131` lists SPI 190. The validator uses SPI 57 from the saved AO5 Linux tree. Neither description establishes delivery of a physical watchdog interrupt.

The log contains 230 matching kernel kick messages. The first two occur 282 microseconds apart during startup. Measuring from the second kick through the last yields 228 intervals, with a minimum of 15.499838 seconds, median of 15.500342 seconds and maximum of 15.501601 seconds. No observed interval reached 31 seconds. The analyzer ignores charger watchdog messages from the separate BD71828 power driver.

These are differences between Linux log timestamps. They cannot establish elapsed wall time during sleep, hardware acknowledgement of a write, a countdown value, or continuity after the last message.

## What the nearby public source explains

The local archive `target/pw-4996000002-kernel.source` corresponds to 5.20.3.0.1. The owner reports 5.20.3.0.2. The six source files below were byte-identical in the two earlier archives `target/previous-kernel.source` and `target/public-kernel.source` as well. The installed kernel binary and its effective configuration remain unverified.

| Source inside the archive | Evidence |
| --- | --- |
| `arch/arm/boot/dts/mediatek/mt8512.dtsi` lines 237–245 | Matches the captured TOPRGU address, SPI, trigger and ATF marker. |
| `arch/arm/configs/mt8113-bellatrix-v4_defconfig` lines 322–323 | Enables the watchdog framework and MediaTek driver. |
| `drivers/watchdog/mtk_wdt.c` lines 33–34, 96–109, 199–228, 254–274, 403–446 and 492–497 | The MT6589 fallback binding matches. The driver defaults to its 31-second maximum. Its timeout conversion uses 64 units per second with a documented 512 ticks per unit. Start requests dual mode, IRQ and external reset, then marks hardware running. Its ping logs the kick after a direct register write. |
| `include/linux/watchdog.h` lines 115–120 | Status 8 is the hardware-running flag. At that moment the active bit is clear. |
| `drivers/watchdog/watchdog_dev.c` lines 73–123 and 1054–1071 | A running watchdog without an active userspace owner can receive an immediate kernel ping followed by worker pings at half the hardware interval. This fits both the initial pair and subsequent spacing. |
| `drivers/watchdog/Kconfig` lines 50–69 | Boot-enabled handling defaults on and the initial userspace-open deadline defaults to unlimited. Build and runtime options can change those defaults. |

The driver also contains separate shutdown, suspend and resume paths at `mtk_wdt.c` lines 461–489. Their presence does not establish which paths ran in the saved session. The start status and later kick messages cannot identify every caller. The ATF marker alone cannot establish exclusive secure-firmware ownership, and the Linux activity alone cannot rule out firmware involvement. The source does not establish how a first expiry, interrupt handling and eventual reset would be sequenced on this unit. A 31-second configuration cannot justify a guaranteed 31- or 62-second execution window.

## Reproduce the offline check

Run from the project root with the local captures available.

```sh
python3 -m qemu.watchdog_map ../pw7-diagnostics/live/hardware.dtb ../pw7-diagnostics/dmesg.txt
python3 -m unittest qemu.test_watchdog_map
```

The [validator](../qemu/watchdog_map.py) checks the AO5 CPU and interrupt profile, the watchdog resource and its known shared subwindow. It requires the observed Linux start sequence and at least two subsequent intervals for log-based evidence. Timing gaps remain visible in its aggregates. It never includes raw log lines, paths or identifiers from the capture. Calling `validate(tree)` alone leaves `stock_linux` empty. The report always leaves hardware readiness, handoff ownership and the expiry sequence unverified. No part of this check accesses a physical watchdog.
