# USB file transfer on Amaro

**Zero can receive a library over [simulated USB Ethernet](usb-books.md). Physical file transfer remains unverified.** The [stock Kindle connection](hardware.md#what-the-mac-could-see-over-usb) exposed MTP to the Mac. That service belongs to the stock system. The [Mac exchange tool](exchange.md) currently imports EPUBs from local files.

The [interactive USB reader](usb-cable.md) can now boot locally and keep data off until a deliberate request. The [connector evidence](connector-hardware.md) covers the recorded power and data states and a possible keypad pin conflict.

## What unplugging and reconnecting looked like

The saved Linux log contains seven transitions from device mode to no role, seven back to device mode and **20 USB gadget resets**. A reset can occur while the cable stays connected. A charging indication alone cannot tell the reader whether a file-transfer session is available.

| Time in the saved session | Observation | `dmesg.txt` lines |
| --- | --- | --- |
| 2140.08 s | Charger offline, cable out, USB role changed from device to none | 1833–1848 |
| 2144.46 s | Charger online, cable in, USB role changed from none to device | 1885–1897 |
| 2144.76–2145.04 s | High-speed pull-up, USB reset, endpoint setup, pull-up removed | 1919–1926 |
| Later in that same attachment | Two more resets before the next transition to no role | 1944, 2013, 2043 |

Linux logged 512-byte maximum packets on endpoint 1 IN and OUT, and 64 bytes on endpoint 2 IN. Those values describe endpoint setup. They cannot identify an MTP operation, confirm its completion or explain a particular Mac client disconnect. The log has no matching USB packet capture.

## Hardware route in the saved tree

Line numbers refer to `pw7-diagnostics/live/hardware.dts`. The log above is `pw7-diagnostics/dmesg.txt`. Both captures stay local.

| Resource | Captured route | DTS lines |
| --- | --- | --- |
| MediaTek MTU3 | MAC at `0x11211000` for `0x2dff` bytes, IP power controller at `0x11213e00` for `0x100` bytes. SPI 16, flags 8, through SYSIRQ to GIC interrupt 48. The separate xHCI host child uses `0x11210000` and SPI 52. | 331–339, 1562–1569, 1751–1780 |
| Role | `dr_mode = "otg"`, `mediatek,clk-mgr`, `mediatek,force-vbus`, external connector detection on active-low GPIO 16. The pin is an input with bias disabled. No ID GPIO is declared. | 378–382, 429–441, 649–657, 1763–1767, 2703–2709 |
| USB 2.0 PHY | TPHY v2 selects port 0 at `0x11cc0000` with argument 3. Port 1 at `0x11c40000` is a separate sibling. Port 0 has disconnect, termination, voltage and revision tuning properties. Both ports reference the 26 MHz oscillator. | 283–289, 1765, 1815–1846 |
| Power and clocks | SCPSYS domain 8. Its USB clock is TOPCKGEN 113. MTU3 lists `sys_ck`, `ref_ck`, `mcu_ck` and `xhci_ck` from INFRASYS 48, TOPCKGEN 111, INFRASYS 0 and INFRASYS 49 respectively. | 356–368, 384–393, 1756–1758 |
| Connector detector | MAX20342 on I²C0 at `0x35`. Its `chg_det_ceb` property also references GPIO 16. The interrupt and SBU control pins are 43 and 17. | 900–913, 1059–1075, 1150–1162 |

Run the [offline map check](../qemu/usb_map.py) from the Zero directory with a saved capture.

```sh
python3 -m qemu.usb_map ../pw7-diagnostics/live/hardware.dtb
```

The check verifies the static controller, clocks, PHY, interrupt and VBUS routes. It leaves `hardware_ready` and `enumeration_verified` false. The MAX20342 entry above is additional evidence from the tree. Live power sequencing, detector behavior, DMA and USB traffic require independent tests.

## What Zero still needs

The Linux comparisons below use the local 5.15 source archive `target/pw-4996000002-kernel.source` for firmware 5.20.3.0.1. The [reported installed firmware](hardware.md) is 5.20.3.0.2. Paths below are relative to the archive.

The numeric resource IDs come from `include/dt-bindings/phy/phy.h` lines 16–17, `include/dt-bindings/power/mt8512-power.h` line 19 and `include/dt-bindings/clock/mt8512-clk.h` lines 123–125, 135 and 183–184.

1. **Recognize a data connection.** The MAX20342 driver distinguishes standard and charging downstream ports from dedicated chargers and handles moisture separately. The GPIO connector driver debounces both edges and requests a fresh cable check on resume. Zero needs to handle a cable already present, removal during enumeration, charging-only power and a blocked connector. The MTU3 force-VBUS flag controls an internal signal. It cannot establish that a data host is present. See `drivers/power/supply/max20342_charger_detector.c` lines 449–458, 772–810, 890–944 and 1578–1592, `drivers/extcon/extcon-usb-gpio.c` lines 70–118, 166–219 and 289–306, and `drivers/usb/mtu3/mtu3_plat.c` lines 248–267.
2. **Bring up peripheral mode.** Linux switches the PHY and device controller on role changes. The log reports high-speed operation, a 36-bit DMA mask and dummy regulators for both `vusb33` and `vbus` (lines 582–594). The vendor driver’s optional clock list also omits the tree’s `xhci_ck` name. Supply ownership and the effective clocks remain unresolved. See `drivers/usb/mtu3/mtu3_plat.c` lines 436–469 and 532–573, `mtu3_dr.c` lines 206–277, 371–416 and 652–677, and `drivers/phy/mediatek/phy-mtk-tphy.c` lines 1044–1063 and 1597–1607.
3. **Enumerate and recover.** Implement endpoint-zero control requests, descriptor queues, DMA bounds and completion. Linux initially requests a 32-bit DMA mask and then checks for 36-bit support. On removal or USB reset, cancel outstanding requests, quiesce DMA before reusing buffers and discard old session state. Re-enumerate before accepting another transfer. See `drivers/usb/mtu3/mtu3_plat.c` lines 659–667, `mtu3_core.c` lines 933–1022, `mtu3_gadget_ep0.c` lines 456–517 and 653–681, `mtu3_qmu.c` lines 165–184 and 374–412, and `mtu3_gadget.c` lines 573–603 and 785–815.
4. **Provide a file service.** The reference configuration enables USB gadget support, ConfigFS and FunctionFS (`arch/arm/configs/mt8113-bellatrix-v4_defconfig` lines 379–397). It does not identify the installed MTP implementation. A future Zero service needs an object catalog, bounded uploads, cancellation and a fresh session after reconnect. Test an interrupted EPUB upload, a retry and a completed import. Only a complete, verified file should appear in the library, and existing books and private reading data must survive each interruption.
