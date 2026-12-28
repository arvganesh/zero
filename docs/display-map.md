# AO5 display resource audit

The [offline validator](../qemu/display_map.py) checks the saved device tree against the observed AO5 display configuration. It reads bytes in memory, issues no device transactions and returns a public summary with `hardware_ready=False`. Its result describes declared resources. A matching tree cannot establish that DMA, panel power, timing or physical refresh works.

Run the [tests](../qemu/test_display_map.py) from the Zero project directory.

```sh
python3 -m unittest -v qemu.test_display_map
```

Tests that need the private capture skip when it is absent. They modify copies in memory, leaving the capture unchanged. Cases include deleting a link, redirecting it to a different valid provider, swapping LARBs, altering clocks and shrinking a reservation. Consistently renumbering a phandle leaves the result unchanged.

See the [panel power evidence](panel-power.md) for the FP9937 supply, enable signal and settings that changed during the probe.

## Display graph

The checker resolves phandles to enabled providers, verifies their register ranges and argument widths, and compares each ordered list against the capture. It rejects duplicate handles, missing edges, conflicting interrupt domains and unexpected top-level mappings into either controller window, M4U or GCE. Several 4 KiB subdevices intentionally sit inside the two 64 KiB controller windows.

| Resource | Captured route |
|---|---|
| Panel | Monochrome 1272 × 1696 in both panel and display coordinates. Dual mode enabled, rotation zero. |
| HWTCON | First window at `0x14000000`, second at `0x15000000`. Twelve clock inputs use MMSYS and TOPCKGEN. The tree declares 120 MHz for panel DPI and 416 MHz for the specified multimedia clock. Neither value is a measurement. |
| DMA | M4U at `0x10209000` links LARB0 at `0x14003000` and LARB1 at `0x15002000` to the SMI common block at `0x14002000`. HWTCON uses LARB0 ports 0–6, 8, 9, 7 in that order. MDP RDMA and WROT use LARB1 IDs 32 and 33. |
| Command queue | GCE at `0x10238000` supplies three-cell mailbox specifiers. HWTCON uses channels 0–2. The two MDP client descriptions use channels 3 and 4. |
| Power dependencies | The controller names BUCK2 on the BD71828 I²C interface and the DVFSRC core regulator. The audit checks both supply links, the operating point table, bandwidth endpoints, SMI power domains and active and inactive pin groups. See the separate [PMIC evidence](pmic-evidence.md). |

The seven HWTCON interrupts pass through the MediaTek system interrupt controller to the GICv3. Each saved entry uses SPI type 0 and flags 8. The first three appear in the [Zero emulator sequence](../qemu/hwtcon.md).

| Driver event in tuple order | SPI | GIC INTID |
|---|---:|---:|
| Working buffer frame done | 172 | 204 |
| Waveform LUT frame done | 184 | 216 |
| LUT release | 183 | 215 |
| DPI update done | 195 | 227 |
| TCON end | 197 | 229 |
| Pixel LUT collision | 179 | 211 |
| DPI start of frame | 180 | 212 |

The report also includes M4U, GCE, image mutex, RDMA and WROT interrupts. The RDMA and MDP descriptions share SPI 147 in this capture.

## Reserved area

The [RAM audit](ram-map.md) checks DRAM bounds, reservations and the saved initial RAM disk. The display validator checks that the controller's memory link selects the unmapped 16 MiB pipeline reservation and that the reference dual-mode allocation fits. All interval ends below are exclusive.

| Use | Start | End | Size |
|---|---|---|---:|
| Monochrome waveform allowance | `0x44600000` | `0x44d00000` | 7 MiB |
| Dual-mode work area | `0x44d00000` | `0x4553ac00` | 1272 × 1696 × 4 bytes |
| Remaining space within reservation | `0x4553ac00` | `0x45600000` | 789 KiB |

The vendor Linux 5.15 source in `drivers/misc/mediatek/hwtcon_v2/` provides the interpretation. `hwtcon_driver.c` lines 285–300 select the monochrome dual-mode allowance defined in `hal/hwtcon_wf_lut_config.h` lines 20–22. Lines 326–363 of the driver assign the interrupt indices. `hwtcon_fb.c` lines 1620–1637 compute the four-byte working area and place it after the waveform allowance. `include/dt-bindings/memory/mt8512-larb-port.h` defines the DMA port identifiers.

The [ARM32 reader](iova.md) also validates the DMA connections at startup. These bounds refer to physical reservation offsets. The reference driver uses a mapped device address for DMA. The saved tree supplies no live translation tables or evidence of working cache maintenance. The two [emulator models](cross-display.md) also disagree on plane spacing. No panel waveform data, voltage sequence, device-specific calibration or optical outcome is validated here.
