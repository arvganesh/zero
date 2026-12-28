# When a panel refresh fails

An earlier ARM32 build treated a failed display service reply as a busy panel. After a service restart it reported a successful page turn and saved a new position even when the frame completion flag was gone. The new reader checks both submission and completion before publishing a position. KOReader delays both position and notebook checkpoints until the visible frame succeeds.

## What confirms a page

Each of the two [simulated controllers](cross-display.md) latches a complete frame and both lookup table (LUT) releases together. The [reader driver](../src/bin/hwtcon.rs) checks for idle registers before submitting work. It verifies each writeback, validates the frame and LUT flags and checks they actually clear. The [completion rules](../src/display_completion.rs) accept either interrupt order. A missed interrupt can be recovered only if the registers show the exact required state. The driver never starts the transfer a second time.

In the ordinary simulator an incomplete, stale or unexpected result stops the guest with `ERROR display unconfirmed`. The Mac reader launcher reports the failure even if the emulator returned exit code zero. No further page position is published. Restart the same simulator profile to return to the last committed state. With `--no-state`, changes are session-only. The [monitored build](panel-power.md#automatic-return-after-an-unconfirmed-frame) can instead wait for the emulator to restart the guest.

## Six runs with one reader image

Run from the project directory with the saved AO5 tree and local amaro32 emulator. The test uses private QTest sockets to alter the emulated registers. It creates a temporary SQLite profile, loads one sample book into RAM and leaves the card unattached.

```sh
python3 -m qemu.panel_trial
cargo test --offline --locked --lib display_completion
INKLAB_TEST_KO=1 python3 -m unittest -v qemu.test_ko_panel
```

Each trial starts on Home, opens page 1 and requests page 2. Successful runs turn to page 3 to catch stale signals affecting the next refresh. The host counts scan starts in the MMIO trace and checks that the displayed pixels match the control on every confirmed screen.

| Condition on the page 2 request | Scans started | Screens confirmed | Last saved page |
| --- | ---: | ---: | ---: |
| Normal control | 4 | 4 | 3 |
| Frame interrupt suppressed | 4 | 4 | 3 |
| Both scan interrupts suppressed | 4 | 4 | 3 |
| Frame status removed while interrupts masked | 3 | 2 | 1 |
| One LUT release removed while interrupts masked | 3 | 2 | 1 |
| Stale LUT enable before submission | 2 | 2 | 1 |

The seven [KOReader tests](../qemu/test_ko_panel.py) start from a saved bookmark on page 2. They reject a page turn, bookmark removal, cover close, supply redraw while closed and wake submission. The other two tests delay the wake scan and read the service pause request while both LUTs are active. On success the request clears after confirmation. If the frame latch disappears, the guest stops without reporting a resume or advancing the saved state. In the paired simulator the test also checks the companion’s stop acknowledgement, keeps it set during the pending wake scan and waits for the continue acknowledgement after a successful refresh. The single-VM configuration exposes only the pause request.

The [Bellatrix writeback tests](panel-power.md#what-the-updated-reader-passed) cover an additional failure that can occur before the visible scan. The driver now checks for an old completion before reusing the staging plane and again before publishing the output address.

The [saved device tree](display-map.md) describes the real display route. The emulator's simultaneous completion flags, coherent buffers, identity DMA and panel power assumptions have not been confirmed on hardware. These tests cover reader state and virtual controller behavior only. They cannot establish physical refresh, waveform calibration, boot recovery or a safe installation.
