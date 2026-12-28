# Import books in the running Zero reader

The ARM32 reader can take a new batch of books on its Home screen in the Bellatrix4 simulator. The implementation keeps the original library available through an interrupted transfer. The reader, USB Ethernet driver, virtual battery and simulated cover run together in the [local-boot reader](usb-cable.md). The interactive window uses `bellatrix-cable`. The original `bellatrix-reader` build still tests startup delivery and automatic retries.

[Import button](room/zero-import.png) · [After adding two books](room/zero-imported.png) · [Hardware evidence](usb-device.md) · [Rehearsal results](zero-readiness.json)

## Try it on the Mac

On the development Mac, double-click [Zero-USB.command](../Zero-USB.command) to open the example reader. Use `./Zero-USB.command --check-cable` for the local-boot test or `./Zero-USB.command --check` for the original retry test. You can also use the following commands in the project directory. They use its existing Bellatrix4 build, the saved AO5 tree, the ARM32 Rust target and the [display comparison](cross-display.md) prerequisites. The window also needs Clang and Cocoa. For another checkout, set `ZERO_BELLATRIX_QEMU` to the absolute path to the corresponding executable.

```sh
export ZERO_BELLATRIX_QEMU="$(cat target/ao5-lab/build-dir)/build/qemu-system-aarch64"
python3 -m qemu.usb_live --qemu "$ZERO_BELLATRIX_QEMU" --window
```

1. Open **The Crossing**. Turn a page and tap the bookmark in the upper right.
2. Return Home. Tap **Import books** or press **Shift-U**. The two additional example books arrive over the simulated USB link.
3. Check **View all** and open **The Night Train**. Your place and bookmark in **The Crossing** stay in this session.

Click or drag on the page, or use the arrow keys to turn pages. The window scales to the Mac display and keeps the original 1272 × 1696 guest coordinates. Close the window or press Command-Q to exit.

To choose your own books, list the initial titles before `--add` and the additions after it.

```sh
python3 -m qemu.usb_live --qemu "$ZERO_BELLATRIX_QEMU" --window \
  samples/The-Night-Train.epub --add samples/Windfall.epub
```

**This is a RAM-only session.** The Mac prepares trusted local EPUBs with covers and three layouts before launch. Up to 32 books and 16 MiB of prepared records fit in the final shelf. A single import can add multiple titles. An identical existing volume cannot be added again. Finish or abandon the batch before starting a new session. Closing the reader discards this session's changes. The existing [Mac library and profile](exchange.md) stay separate.

The Mac uses a private datagram pair to the virtual board. It opens no IP ports, connects to no physical USB device and mounts no storage. This is CDC Ethernet over the simulated controller. Stock Kindle MTP has a [separate workflow](PW7-MTP-for-DeepSeek.md).

## How publication works

The [Mac sender](../qemu/usb_books.py) supplies a reader ELF, a saved device tree and a simulator entry stub. The window preloads the initial shelf into RAM. The original transport tests send both shelves over the simulated USB link. The host checks that the VM has no block devices. The [ARM32 controller](../src/bin/usb_ecm.rs) handles the scripted endpoint-zero setup in Bellatrix4's `hw/arm/mt8113.c` and uses bulk endpoint 1 for both directions. The USB model is specific to the MT8113 board.

| Area | Guest use |
| --- | --- |
| `0x48000000–0x48ffffff` | Initial RAM shelf. After startup, both the reader and USB task can only read it. |
| `0x4a000000–0x4affffff` | Separate candidate shelf. Only the USB task writes it. The reader constructs a book reference only after a successful handoff. |
| `0x42000000–0x4200ffff` | Fixed non-cacheable DMA descriptors and buffers, isolated from the shelves and cleared on controller reset. |

In the transport tests the startup loader receives the original library before scheduling. Later, **Import books** invokes SVC 18. The scheduler blocks the caller while the USB task receives the larger shelf. The window permits one attempt per session after checking the connection. The transport tests permit up to three attempts. Both apply a 60-second aggregate transfer check and a dedicated 70-second scheduled-time watchdog. Each hardware wait also has its own timer and iteration limit. Other services keep their two-second budgets.

The [protocol](../src/usb_books.rs) checks consecutive 1 KiB chunks, exact lengths, header fields, checksums and attempt IDs. A new READY request starts again at byte zero. Startup uses IDs 0–2 and the live transfer uses 128–130. The sender rejects a request from an earlier phase. CRC-32 detects accidental damage. The private link has no sender authentication.

Before acknowledging the last chunk, the [validator](../src/shelf_check.rs) checks all volumes, chapter boundaries, page references, text fields, title ordering indices, cover padding and reserved saved-state fields. It verifies ASCII search keys against the displayed label. Non-ASCII labels receive format checks on the search keys because the guest lacks the Mac's Unicode normalization tables. Adding books also requires unchanged boundaries and byte-for-byte agreement for every existing book.

A final USB acknowledgement only confirms receipt. The kernel waits for the controller to stop successfully. Then the reader mounts the separate bank and updates its library. The original book IDs, page positions, bookmarks and reading order remain valid. The USB task retires after this operation, including on failure, so a second request cannot modify the published shelf.

## Verification

Run the checks without opening a window.

```sh
python3 -m qemu.cable_trial --qemu "$ZERO_BELLATRIX_QEMU"
python3 -m qemu.usb_books --qemu "$ZERO_BELLATRIX_QEMU"
python3 -m qemu.usb_live --qemu "$ZERO_BELLATRIX_QEMU" --screen new-book.png
python3 -m qemu.usb_fault --qemu "$ZERO_BELLATRIX_QEMU"
python3 -m unittest qemu.test_usb_books qemu.test_usb_live qemu.test_usb_fault qemu.test_usb_map
```

Use a new filename for the optional screenshot. It contains a page of the selected book. Only the demo without user-selected paths runs the deliberate failed live import.

| Trial | Observed behavior in the simulator |
| --- | --- |
| Startup | 820 chunks delivered 839,680 bytes. Guest RAM matched the full prepared shelf. |
| Link drops, sender stalls, delayed or oversized data | Later attempts completed in the same VM. An exhausted retry budget left an empty bank. |
| Invalid metadata with a valid CRC | A zero page anchor in the final volume prevented publication. |
| Running import | A simulated touch added two books after disconnect and delayed data. The newly added book opened. Page two and one bookmark in the original remained intact. |
| Invalid replacement | A changed existing cover, a damaged packet and a startup packet exhausted all attempts. The original library stayed usable. |
| Cover and power | Closing and reopening the cover before and after each import restored the page pixels. The model reported 4000 mV and 25.0 °C. |
| Watchdog | A disposable build reduced the USB budget to one second and stalled the task after DONE. The kernel cleared the entire 16 MiB bank and 64 KiB DMA range, denied a second request and preserved the original page and bookmark. |
| Startup protections | Nine malformed or conflicting hardware descriptions stopped before peripheral access, including conflicts at both ends of the new bank. |

Physical deployment still needs the [real PHY, clock, power and connection handling](usb-device.md), a complete USB device implementation, durable storage and a tested recovery path. The FIT packer rejects these USB builds.
