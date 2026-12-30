# Zero connectivity on the PW7

Run `python3 -m qemu.radio_map` from the project root to compare the saved
[stock](../qemu/ao5-stock.csv) and [live](../qemu/ao5-live.csv) resources
against the AO5 profile. Run `python3 -m unittest qemu.test_radio_map` to
exercise missing resources, swapped DMA indices, interrupt changes and
overlap with QEMU RAM. Neither command needs a connected Kindle.

`python3 -m qemu.readiness_hw` reports both CSV checks under
`saved_radio_inventory`. A missing or mismatched CSV suppresses the
combined profile. This field is independent of the supplied DTB. A CSV
match cannot establish that the current device or an emulator has a
working radio.

| Component | Evidence | What remains |
| --- | --- | --- |
| Shared connectivity | Ten CONSYS register windows and 4 MiB reserved at 0x5f000000. Some windows overlap other devices, including the watchdog. | Establish ownership, clocks, resets, regulator sequencing and suspend behavior before hardware access. Preserve the reservation. |
| Wi-Fi | The Wi-Fi node at 0x18000000 is enabled. The separate SDIO node is disabled. Stock uses Gen4m and WMT. | Verify firmware, regulatory and calibration requirements, packet transport and association. |
| Bluetooth | BTIF at 0x1100c000 with TX DMA at 0x11000480 and RX DMA at 0x11000500. The r16 Linux boot log confirms these directions. | Verify vendor framing, interrupt routing, queue ownership and controller initialization. A BTIF probe alone cannot establish pairing or audio support. |

The [stock module inventory](hardware.md) ties both radios to MediaTek WMT.
The Rust tests exercise [Ethernet queues](../net/src/ethernet.rs) and a
[Bluetooth H4 version request](../net/src/bluetooth.rs) offline. They
cannot establish that a PW7 accepts Ethernet or H4 over its internal bus.
See [Kindle software updates](updates.md) for what a network connection
could mean while Zero runs inside Kindle OS.

## Driver priorities

1. Keep reading independent of either radio. Test timeouts, reset and link loss before adding any startup dependency.
2. Establish shared power, battery and thermal monitoring, then test independent radio shutdown and suspend in simulation. Turning off one radio must preserve the other's state.
3. Validate the controller transports separately. Only then test network association or pairing on supported hardware. Bluetooth audio also needs an audio stack and playback controls.
