# AO5 PMIC telemetry evidence

The [power and recovery trial](power-return.md) combines these checks with the high-memory reader, watchdog and progress journal. The special emulator injects six sensor states.

The saved Paperwhite AO5 tree and stock Linux log identify the main power-management IC as **ROHM BD71828 on I²C1 at 7-bit address 0x4b**. The Bellatrix4 emulator models that interface. Zero's [telemetry reader](../src/bin/pmic.rs) requests six fields from this virtual component. A successful read establishes simulator behavior only.

The [current and coulomb-count decoder](current.md) has separate offline tests. It interprets supplied bytes. The six virtual reads omit those registers, and the decoder supplies no new physical battery percentage or charging estimate.

## Startup checks

The [ARM32 power profiles](../src/bin/ao5_power.rs) check the I²C1 register and DMA windows, bus alias, clock selection, addresses, device identities and interrupt wiring before initializing the guest. The [Mac validator](../qemu/pmic_map.py) separately checks the saved tree.

The [startup trial](../qemu/pmic_admission.py) changes one property at a time in memory and launches the same ELF that passed the virtual battery test. Twelve inconsistent trees must return the guest's hardware-description rejection code 7. Each case checks the pre-boot writable memory against its original bytes and requires zero peripheral accesses. The guest may use its startup stack. These are checks of the expected simulated configuration. They establish no ability to program a physical charger.

## Why Linux says BD71827

The captured tree names `/i2c@10019000/bd71828@4b` as `rohm,bd71828`. A separate auxiliary interface at `0x4d` uses `rohm,bd71828_h`. The saved kernel log shows the parent driver as `rohm-bd71828 1-004b`, the power child as `bd71827-power` and the power key under the same I²C address.

The vendor Linux source explains both names. The BD71828 parent registers a child called `bd71827-power`. That shared driver selects a register table by chip type. The BD71827 and BD71828 tables differ. Using the child name alone to select addresses would choose the wrong layout.

Evidence comes from the saved `pw7-diagnostics/live/hardware.dts` lines 1195–1232 and 1369–1374 and `pw7-diagnostics/dmesg.txt` lines 377, 629 and 658. The local vendor archive `target/firmware/gpl/linux-5.15.tar.gz` contains `drivers/mfd/rohm-bd71828.c` lines 191–204 and 1111–1112, plus `drivers/power/supply/bd71827-power.c` lines 259–343 and 4019–4032. These sources support the identification without establishing an exact match to the installed kernel binary.

## What the map check verifies

| Resource | Captured AO5 value |
| --- | --- |
| I²C1 | `0x10019000`, 256 bytes, bus clock property 1 MHz |
| DMA register window | `0x11000100`, 128 bytes |
| Controller interrupt | SPI 127, flags 8, GIC INTID 159 via the MediaTek interrupt controller |
| PMIC interrupt | Pin 62, flags 8, through the pin controller. Its parent interrupt is SPI 86, flags 4. |
| PMIC slave | `0x4b` on I²C1. The auxiliary slave is checked separately at `0x4d`. |

The [offline validator](../qemu/pmic_map.py) checks the binary tree's node identities, bus geometry, clocks, interrupt domains, active status and address uniqueness. It checks both register windows against other top-level mappings. A successful result leaves `hardware_ready` false. Interrupt wiring in the tree does not establish live delivery. The virtual reader uses bounded polling.

```sh
python3 -m qemu.pmic_map ../pw7-diagnostics/live/hardware.dtb
python3 qemu/test_pmic_map.py -v
```

The tests use synthetic DTBs and, when available, the saved AO5 tree. They require `dtc` and perform no bus operations.

## Reading the six fields

| Register | Interpretation supported by source |
| --- | --- |
| `BAT_STAT` at `0x67` | Bit 5 indicates detection and bit 4 indicates completion. The model starts with both set. The active vendor battery-online path checks a separate battery-temperature field. These two bits alone cannot establish physical battery presence. |
| `DCIN_STAT` at `0x68` | Bit 0 indicates external input. It does not measure current flowing into the battery. |
| `CHG_STATE` at `0x65` | The driver masks with `0x7f`. Its reported states include discharging for zero, charging for 1, 2, 3 or `0x0e`, and full for `0x0f`. The [standby reader](standby-return.md) requires completed detection, external input and valid voltage and temperature readings to show charging or full. Values 0x10–0x14 and 0x20–0x24 trigger a charger temperature alert. Other unsupported combinations remain unknown. |
| `BAT_TEMP` at `0x6c` | An open thermistor (low three bits set) suppresses voltage, temperature and charging claims. An explicit charger temperature alert stays visible during this fault. |
| `VM_BTMP` at `0xa1–0xa2` | The big-endian sample `0x0af0` converts to [25.0 °C](thermal.md). |
| `VBAT` at `0x8c–0x8d` | Big-endian average battery voltage. The model supplies `0x0f 0xa0`, or 4000 mV. The Linux implementation multiplies the masked word by 1000 for µV. |

**Voltage ambiguity** affects bit 12. The BD71828 header defines a high-byte mask of `0x0f`, while the active shared driver uses `0x1f`. Both give the same result for the model's 4000 mV fixture. Zero's [decoder](../src/pmic_status.rs) leaves zero and words above `0x0fff` unavailable. That can hide a legitimate reading above 4095 mV. It avoids silently wrapping the reading. The six fields do not support battery percentage, net charging current or lifetime estimates.

The Linux register definitions appear in `include/linux/mfd/rohm-bd71828.h` lines 198–213. See `drivers/power/supply/bd71827-power.c` lines 51–64 for masks, 660–671 and 713–729 for byte order and units, 944–998 for charger status, and 1965–1989 for battery and external input detection. The earlier battery-detection branch is disabled in that source.

## Reproduce the virtual cable test

Use a local Bellatrix4 QEMU with I²C tracing, QTest, PNG output and the Amaro board. The saved AO5 tree and the normal reader build tools must be present. The optional screen path must be new.

```sh
python3 -m qemu.pmic_trial --qemu /path/to/bellatrix4/qemu-system-aarch64 --screen connected.png
cargo test --offline --locked --lib --features bellatrix-power pmic_status
python3 -m unittest qemu.test_pmic_map qemu.test_pmic_trial
```

The [trial](../qemu/pmic_trial.py) runs a diskless ARM32 reader with the stock samples in RAM. It closes the simulated cover three times, first with external power absent, then present, then absent again. The test changes the emulator input between cycles. Each standby redraw samples six register groups. There is no continuous monitor or automatic cable wake.

The [connected screen](room/zero-virtual-battery.png) shows 4000 mV, 25.0 °C, external power and discharging together. The percentage is unknown. The test compares each restored page pixel for pixel. Only the input label may change between standby screens. A key sent while closed must have no effect.

The [DMA guard](dma.md) keeps telemetry on a dedicated non-cacheable page separate from touch and scheduler reset state. An ambiguous request or input service restart disables further reads for the session. The trace checks DMA setup and completion, including 18 arms, 18 stops and 24 received bytes.

The trace must match two touch identification reads followed by the eighteen battery reads in order, including every outgoing register pointer and returned byte. Extra traffic, a PMIC data write, a missing read or access to a modeled card controller fails the trial. This result describes the observed emulator run. It cannot establish physical DMA or charging behavior.

## Simulator limits

In the local Bellatrix4 checkout, `include/hw/arm/mt8113.h` lines 50–51 and 81 and `hw/arm/mt8113.c` lines 3704–3712 and 3970–3973 define the controller, DMA and IRQ mapping. `hw/arm/mt8113-bellatrix4.c` lines 815–840 place the two slaves on I²C1 and connect the primary interrupt to pin 62. The board supplies VBUS to the separate MAX20342 detector. Its code does not connect that signal to the BD71828 input. Their states can therefore differ.

The model in `hw/i2c/bd71828.c` lines 33–45, 106–114, 148–153 and 331–346 defines the offsets, independent DC input, big-endian storage and fixed startup values. Its charger state starts at zero. A virtual input change alone does not simulate battery charging. Lines 235–245 and 283–300 distinguish a register-pointer byte from a data write. Zero limits outgoing PMIC transfers to that pointer. It still uses the simulated I²C controller and DMA registers to request the read.

The [physical stock Linux captures](pw7-power.md) provide separate evidence. This mapping cannot validate electrical behavior, PMIC policy, temperature protection, power sequencing or physical wake behavior.
