# Reading while plugged in

The [USB simulator](../Zero-USB.command) starts Zero from a local RAM shelf. You can open a book, turn pages, bookmark and sleep without receiving anything over USB. Connecting a host never starts an import by itself.

## Try the connection menu

1. Launch `./Zero-USB.command` from the Zero project directory. The title starts at **Zero — Data host**. The window simulates a connected Mac with no transfer in progress.
2. In the Mac menu bar choose **Simulated USB → Power only**. Tap **Import books** on Home. The reader shows **Power only** and offers **Retry import**. The original shelf remains usable.
3. Select **Data host**. Tap **Retry import** to receive the two additional sample books. Check **View all**. If you bookmarked a page in the first book, opening it again should show that same bookmark.
4. To try an interruption, start a fresh session and select **Disconnected** while the new shelf is arriving. A completed import stays available. An interrupted one keeps the old library and clears the candidate. Relaunch to start another transfer.

To check standby, press **z** and switch between **Disconnected** and **Power only**. The virtual battery panel changes between **Power disconnected** and **Power connected**. The reader stays asleep until you wake it. Press **{** to close the simulated cover and **}** to open it. Cable changes also update the panel while the cover is closed.

The menu changes a simulation. It never opens a Mac USB interface, changes a battery setting or connects to a Kindle. The [book import guide](usb-books.md) describes using custom EPUBs. Both the original and imported shelves live only for this session.

| Simulated USB choice | External power input | Import after a tap |
| --- | --- | --- |
| Disconnected | Absent | No cable |
| Power only | Present | Power only |
| Data host | Present | Receive one batch |
| Moisture detected | Absent in this scenario | USB unavailable |

Power input and battery current are separate observations. The simulated BD71828 still reports discharging with VBUS present. The moisture choice exercises the software refusal path. Physical connector protection, charge control and moisture detection remain unverified.

## What happens on the guest

The separate `bellatrix-cable` build omits the USB startup transfer. The Mac puts the baseline library at `0x48000000`. It changes a tagged connector sample on a dedicated page at `0x42011000`. Only the reader and USB service can read that page in user mode. Both lack permission to write it. The startup translation probes check both mappings, the adjacent guards and exclusion from the other tasks. This is a simulation interface. The [stock wiring](connector-hardware.md) places a MAX20342 on I²C0.

* The [reader](../src/bin/cable.rs) compares the simulated attachment before and after reading the virtual PMIC. A request needs a dry data port in the simulator, a stable generation, external power and a matching standard downstream port (SDP) from the [virtual MAX20342](connector-hardware.md). The model can report SDP and disconnected. It cannot confirm the charging downstream port (CDP) recorded in the physical Kindle log. The reader checks again after the progress screen completes. Missing, malformed or changing evidence keeps USB off. These checks occur in the reader and assume trusted guest code.
* The input task reads chip revision and a five-byte status from the virtual detector. A clean disconnect allows a later retry. If the controller is busy, a transfer fails or the reply is unrecognized, the input task stops reading the detector until the next boot. Reading and bookmarking remain available. The import button changes to **USB paused** with **Restart to import**. Restart the simulator to retry after a controller fault.
* The [USB task](../src/bin/usb_shelf.rs) receives the attachment word through SVC 18. It checks that word while receiving chunks, before acknowledging them and after stopping the controller. The task accepts only an SDP descriptor. It has no access to the detector or PMIC. After the handoff, revocation depends on a change to the attachment word or the link. The viewer invalidates the word before changing VBUS, then publishes a fresh generation.
* After publishing the new word, the [viewer](../qemu/usb_view.py) signals a change with the reserved serial byte `0x80`. While awake, the [reader](../src/bin/power.rs) ignores the notification for navigation and idle timing. It samples power on the next import request. During standby, a new attachment triggers a fresh virtual PMIC reading and a redraw of the sleep screen. Duplicate notifications for the same attachment leave the screen alone. A rapid series of changes can collapse into the latest reading.
* A temporary cable mismatch keeps the import button available. Once the one-shot driver starts, success or failure retires the task. A reconnect cannot silently replay a partial transfer. The separate transport test builds retain their original retry behavior.
* The Mac keeps processing menu events while sending bytes. The guest reader waits for the driver to stop before handling a queued cover close. Standby can therefore be delayed by an in-flight transfer. The USB driver checks a 60-second aggregate interval and uses bounded device waits. The service watchdog counts scheduled execution time.

## Headless checks

Use a local Bellatrix4 build and the saved tree as described in [USB setup](usb-books.md). Run these commands from the project directory.

```sh
./Zero-USB.command --check-cable
export ZERO_BELLATRIX_QEMU="$(cat target/ao5-lab/build-dir)/build/qemu-system-aarch64"
python3 -m unittest -v qemu.test_connector_map qemu.test_connector_admission qemu.test_cable_trial qemu.test_cable_view
python3 -m unittest -v qemu.test_detector_ownership qemu.test_detector_trace
```

The [five-boot trial](../qemu/cable_trial.py) checks that no book packet was sent before consent. It tests eight denied requests (including missing detector power and an SDP/CDP disagreement), an import of two books, a changed attachment followed by another valid chunk, and link loss with a queued cover close. The fourth run queues a cover close and removes power after five chunks while the simulated network stays up. It reconnects and disconnects under the closed cover, checks the PMIC readings and compares the resulting screens before waking the reader. All three interrupted transfers must leave 16 MiB of candidate storage and 64 KiB of DMA memory zeroed, with the original shelf, page pixels and bookmark intact.

The fifth run makes the I²C0 DMA channel busy and checks that the guest leaves the busy flag untouched. Even after the simulator releases the channel, the reader refuses a new import without sending another detector request. The [transaction checks](../qemu/detector_trace.py) inspect all five bus traces for unexpected writes, interrupt-latch reads and missing or extra detector samples. The [startup checks](../qemu/connector_admission.py) run the same cable reader with 22 altered device trees.

The [window test](../qemu/test_cable_view.py) drives menu events over pipes, including a standby power update and an interruption while the sender waits. None of these tests uses a physical USB cable.
