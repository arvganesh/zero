# Zero

[Engineering handoff](HANDOFF.md) · [Development plan](DEV_PLAN.md) · [PW7 kernel flash write-up](writeup.md)

An offline reading room with an ARM32 Paperwhite guest and ARM64 benchmarks. The same Rust window policy allocates page slots in the browser, the ARM guests, and Linux. Each environment has its own display path.

Open **[the reader and benchmark lab](Zero.html)** or **[the e-paper simulator](Zero-Simulator.html)** as a local file in a modern browser with WebAssembly. Both work offline and store their own books, positions, bookmarks and activity separately. **Do not flash the guest binaries to a Kindle.** See the [PW7 feasibility report](docs/hardware.md).

The [PW7 kernel flash write-up](writeup.md) documents an attempt to boot a rebuilt Linux kernel on a Kindle Paperwhite (2026) via a U-Boot FIT signature bypass (CVE-2026-46728), including the kernel and initramfs modifications and the device ending in a non-booting state.

## Use your own books on the Mac

The [book inbox](docs/exchange.md) skips duplicate files and preserves existing editions. To try it with the included books, run these commands from the project folder.

```sh
python3 -m qemu.exchange --add samples/*.epub
python3 amaro.py reader --ko --library "$HOME/Zero Library"
```

After closing the reader, `python3 -m qemu.exchange --export` saves a private JSON snapshot of **the entire profile's notes and progress** plus the folder catalog. To keep a **restorable profile**, use `python3 -m qemu.exchange --backup "$HOME/Zero Backup"` with a new directory. Keep the EPUBs separately. The [offline networking probe](net/README.md) can test catalog transfer in memory. The [hardware readiness report](docs/readiness.md) explains why the virtual disk is unsafe to install. The [stock boot comparison](docs/stock-geometry.md) puts archived Linux on a separate disposable disk matching the PW7 partition ranges. The [backup tests](docs/user-area.md#compare-an-independent-readback) cover reconstruction and independent readback.

## Run the Paperwhite microkernel in QEMU

If you use the source archive, extract it into a standalone directory outside any other copy of Zero. Cargo inherits ancestor configuration. Nested copies can pass the kernel linker script twice and produce an invalid memory layout. The source archive excludes the QEMU binary and private Kindle captures.

The [user-store boot test](docs/user-store.md) reads Zero and its library from a generated ext4 file at the offset recorded by the PW7. It checks 19 boot and recovery cases, including rejection of a volume modeled on Amaro firmware 5.20.3. This test needs `e2fsprogs` and runs entirely in QEMU.

For [progress across cold restarts](docs/cold-progress.md), run `python3 -m qemu.cold_reader --profile "$HOME/Zero Cold Samples"` with the updated simulator and local AO5 captures. This mode saves directly from the ARM32 guest to a private simulated journal. Repeat the command with the same shelf to resume. To add, remove or reorder books, [preview and copy progress to a new shelf](docs/shelf-change.md).

The [relocated ARM32 reader](docs/high-ram.md) runs outside the named Linux kernel ranges in the saved PW7 map. Run `python3 -m qemu.high_trial` to check seven screens and memory isolation in a fresh simulator. Physical RAM ownership and recovery remain unverified.

The [ARM loader trial](docs/dispatch-return.md) puts the reader, device tree and library in one RAM package. Run `python3 -m unittest -v qemu.test_dispatch_guest` to check copying and fault handling on a standard QEMU ARM board with no private inputs. The [PW7 readiness report](docs/readiness.md) separates these results from the remaining hardware requirements.

Run `python3 -m qemu.slot_trial` for the [RAM-only recovery test](docs/slot-restore.md). It interrupts the reader and the copy process, then checks whether the simulated ROM restores a working Zero reader without a host reload.

Run `python3 -m qemu.retained_trial` to check [page and bookmark recovery](docs/retained-progress.md) across simulated warm resets, including an interrupted page turn.

For the [simulated USB reader](docs/usb-books.md), open [Zero-USB.command](Zero-USB.command) on the development Mac. Use the [Simulated USB menu](docs/usb-cable.md) to switch between a data host, power only and a disconnected cable. Tap **Import books** on Home to add two titles. The simulator keeps the library in RAM. It requires the separate Bellatrix4 build and saved AO5 device tree. No physical USB connection is used.

Double-click [Zero-Reader.command](Zero-Reader.command) in Finder to choose your own EPUBs. Hold Command to select several, then click **Open Library**. The picker opens in the sample folder.

To go straight to the three included stories, run `python3 amaro.py reader --ko --samples` from the project directory. Tap any cover to read. **View all** opens the sortable library. The [AO5 development machine](qemu/README.md) runs locally on this Mac.
It uses the local Kindle device tree. The tree stays outside the source package.

```sh
python3 amaro.py check
python3 amaro.py reader
python3 amaro.py reader --ko --library samples
```

For the [diskless native reader](docs/ram-map.md), run `python3 amaro.py reader --ram-shelf --samples --no-state`. This launches the ARM32 reader in QEMU without a card or profile, using a read-only shelf in RAM. Use `--library DIR` in place of `--samples` for your own books. Leave off `--no-state` to use the usual Mac profile. Replace it with `--journal-dir "$HOME/Zero Journal"` for [two-copy progress recovery](docs/journal.md). In this mode Zero waits for save confirmation before handling sleep or another page turn. A failed or timed-out save shows **Saving disabled** until restart.

The [two-emulator comparison](docs/cross-display.md) verifies the complete diskless reader against a second display and touchscreen model. The [entry audit](docs/entry-audit.md) and [reset rehearsal](docs/watchdog.md) check startup and stalled virtual CPUs.

The [cold restart test](docs/stock-return.md) runs Zero with a generated PW7 disk attached. The Mac then starts archived Kindle Linux in a separate virtual machine using the same disk. The physical Kindle still needs an independent recovery path.

The [ARM32 kernel](docs/kernel.md) schedules four user tasks in diskless mode and five with the virtual card. It restarts failed services. The native reader [saves progress](docs/persistence.md) on the Mac. Tap the sun or press **L** for [brightness and warmth](docs/front-light.md). Press **z** for [standby](docs/power.md). In the terminal, type `{` to close the [simulated cover](docs/cover.md) and `}` to reopen it. The [virtual battery trial](docs/pmic-evidence.md) checks power input and charging state separately. Both readers run a [shared Lua chapter counter](docs/native-runtime.md).

The [reading room guide](docs/reading-room.md) covers the library,
text size, bookmarks, highlights and the optional KOReader Linux service. On Apple Silicon, Zero uses an accelerated ARM64 guest when available. Set `ZERO_ACCEL=off` to use software emulation. With `--ko`, tap a cover or **Start reading** to open the
book directly. Tap the book title to open Zero’s reading controls. The Mac
saves your location, layout, bookmarks, highlights and notes for each book.
The default loads six EPUB plugins. Add `--all-plugins` for the full set.
Choose **Layout → Focus** for fullscreen reading and custom page turns. Open **Reading stats** for time remaining and vocabulary. Hold a word and choose **Save word** to keep its passage. Library includes title and author search, favorites, collections and history.
[Export the notebook](docs/persistence.md#export-the-notebook) as Markdown or JSON. Use **Text view** for
the native renderer or `--classic` for the bitmap reader.

The [emulator ROM](qemu/boot.md) boots the ARM32 microkernel from virtual
eMMC. Click the right or left half of the window to turn pages. Press
`q` in the terminal to quit. Use `python3 amaro.py reader --book "book.epub"`
to try another unencrypted EPUB. The emulator uses a disposable file on the
Mac. The [live hardware map](qemu/ao5-hardware.md) records the differences
between the captured device and the model.

## Test on a physical Paperwhite

The [stock browser trial](Zero-Paperwhite.html) contains the original story, all eight display plates and four Rust-rendered samples. The device supplies its own E Ink refresh. Run `python3 stock_trial.py --listen auto --minutes 30` on a Mac on a trusted Wi-Fi network, then open the printed URL in the Kindle browser. [Instructions and limits](docs/stock-browser.md)

## Run the native EPUB benchmark

From the project root, run `cargo run --locked --release --bin reader -- samples/The-Crossing.epub`. The [host reader](reader/src/main.rs) imports local DRM-free EPUBs with linear XHTML chapters. It preserves paragraphs, wraps at 44 columns, and starts each chapter on a new page. The renderer uses 41 rows of 24-pixel bitmap glyphs on a 1264 × 1680 packed frame. It substitutes common punctuation and uses a question mark for unsupported characters. CSS, scripting, images, complex shaping and remote resources are outside this stage. Use trusted files up to 12 MiB. The metadata checks are import limits, not a sandbox.

The sample produces eight pages. One cold miss and seven successful predictions give 87.5% forward hits. Timing includes a separate import and layout phase. Compare hit counts with the [warm QEMU traces](docs/measurements.md), keeping host timings separate from guest and physical display timings. Run `cargo test --locked -p reader` to check chapter text and compare each cached frame to an uncached rendering.

## Try the simulator

Tap the top edge or press **M** for Contents, Type, Display and Activity. Turn pages with the left and right edges, a horizontal swipe or arrow keys. Tap the upper-right corner or press **B** to bookmark. **L** opens the library, **P** sleeps or wakes, **N** changes room lighting and **F** toggles immersive view. Press **?** for help.

Swipe up from the bottom edge or use the reading menu's slider to preview pages without moving your reading position. Drag, swipe sideways or use the arrow keys to skim. Tap the small bookmark on the preview or press **B** to mark that page. Tap the preview or press **Enter** to read it. **Back to page** or **Escape** returns to your original page. A preview uses a cached page when available and at most one temporary canvas otherwise. It leaves the page cache and turn count unchanged.

Swipe down from the top for display settings. A quick turn back during a partial refresh now retains the ink already visible. A full refresh clears the residual image. The timing is a simulation.

Open **Library → Display test**. Press **D** to adjust brightness, warmth, ghosting and full refresh frequency. Turn off **Effects** to skip flashes. Try **Every 12**, turn from plate 5 to 6, then press **R** to clear the simulated afterimage. Compare with the [stock-device PDF](samples/Zero-Display-Test.pdf) using the [eight-plate guide](docs/panel-test.md). The stock reader opens the PDF. The simulator includes its own copy of the patterns. Its timing, light and residual images are approximations. Neither test measures battery life or runs the custom kernel on the Kindle.

## Try the reader and lab

Test a transfer with [the sample EPUB](samples/The-Crossing.epub) or [plain text](samples/The-Crossing.txt). Both contain the same eight original chapters as the illustrated demo. Rebuild them with `python3 sample.py`.

- Open **The Crossing**, the included illustrated short story. Tap the right or left side of a page, swipe, or press an arrow key. The inspector shows which page occupies each slot. Tap a filled slot to jump there.
- Open **Trace the handoff** to see the buffer number and the ARM message it would generate. Try **Symmetric** with seven slots and compare it with **Smart** after several jumps.
- Use **Library → ARM test pages** to run the guest's 1-bit renderer in WebAssembly. Other books use the browser's text APIs and cached canvases. No browser interaction runs QEMU.
- Open or drop a trusted UTF-8 TXT or DRM-free, reflowable EPUB up to 12 MiB. The EPUB adapter reads the spine in order, keeps text, and discards scripts, images and publisher styling. It does not support PDF, DRM, multimedia, fixed layout, all encodings, or complex styling. Use the library menu to export plain text or a self-contained, script-free pocket HTML edition.
- **Reading stats** estimates visible reading time, capped at three minutes between actions. You can disable tracking, export daily totals or reset them. Book text is kept in IndexedDB. Preferences, activity, bookmarks and positions are local to the browser profile. Private mode, moving the HTML, storage limits or browser cleanup may interrupt persistence. Keep original files.
- [Send one book over Wi-Fi](docs/transfer.md) to a private Mac inbox with a single-use pairing link. The receiver is a separate, opt-in tool. After transfer, open the file under **Downloads → Zero Inbox**. The upload destination is the Mac, not the PW7.

| Shortcut | Action |
|---|---|
| Left / Right, Page Up / Page Down | Turn a page |
| Home / End | First / last page |
| B / T | Bookmark / contents |
| / / M | Find text / book map |
| F / Escape | Toggle focus / leave focus or close a dialog |

## Would a unikernel be faster?

[Architecture comparison](docs/architecture.md) · [Paired timing graph](benchmarks/architecture/comparison.svg) · [Per-pair summary](benchmarks/architecture/paired.csv)

Use `python3 compare_arch.py` to run six new pairs of the isolated and single-address-space guests under QEMU. New results go to `target/architecture`. Use `python3 compare_arch.py --check` to check source hashes and regenerate the saved graphs from the archived logs.

## What changed

![Benchmark summary](benchmarks/transport/comparison.svg)

The [full experiment](docs/measurements.md) includes 159,840 timed turns across 18 guest boots. Compare **Benchmarks → Microkernel / Linux · socket / Linux · futex**. The paper display, touch input and battery are outside the measurement. [Raw cases](benchmarks/transport/cases.csv) · [probes](benchmarks/transport/probes.csv) · [source and ranges](benchmarks/transport/summary.json).

## Run and reproduce

Execute commands from the project directory. Verified on Apple silicon with Rust 1.90, Python 3, QEMU 10 and Chrome. The wireless helper requires Python 3.11+ and OpenSSL. The optional QR display on macOS uses Swift.

```sh
rustup target add wasm32-unknown-unknown aarch64-unknown-none aarch64-unknown-linux-musl
cargo test --locked --release --lib
python3 build.py
python3 -m unittest discover -s tests -p 'test_*.py' -v
python3 run.py all --runs 6 --out target/recheck
python3 report.py target/recheck
```

- Use `python3 run.py micro --runs 1` for a quick boot. Other choices are `linux`, `futex`, `both` (original two guests) and `all`. Use a quiet host for timing. The first Linux run downloads a hash-pinned Alpine 3.22 ARM64 virt kernel to target. If the upstream file rotates, verify the source and digest before updating the pin. Neither VM has a network interface or host disk attached.
- `python3 build.py` compiles a small import-free Wasm module and bundles it with local JS, CSS, notices and the recorded transport experiment. It verifies that injecting notices leaves the script hash unchanged. The two standalone files include no personal books. Edit web source files, then rebuild.
- **Browser-free simulator checks** use Node with `@napi-rs/canvas` available locally. Run `node tests/simulator.cjs` and `node tests/panel.cjs` after building. These checks exercise the software model. They cannot verify physical display behavior or browser compatibility.
- Optional PDF verification uses `python3 plates.py --check` with Pillow, ReportLab and the same Node canvas package. See [reproduction details](docs/panel-test.md). The bundled PDF is ready to use.
- The separate reader integration suite in `tests/browser.mjs` launches Chrome through Playwright. It is unnecessary for the simulator checks. For optional mobile and QR transfer checks see [the pairing guide](docs/transfer.md).
- Rust binaries have different targets. Use the commands above instead of a host build of every binary. If changing the linker script, force a rebuild of the micro guest. The Linux init binary checks PID 1 and a VM marker before any poweroff path.
- The published benchmark snapshot records source hashes. To intentionally replace it, review a new all-guest run, regenerate the SVG and HTML, update the snapshot checks and document the change. Keep the recorded data intact for ordinary comparisons.

## ARM display adapter

[2024 and 2026 Paperwhite comparison](docs/generations.md) · [Hardware file hashes](benchmarks/hardware/panel-diff.json) · [QEMU results](benchmarks/hardware/qemu-panel.txt)

For a [read-only USB status check](docs/hardware.md#what-the-mac-could-see-over-usb) on macOS, run `python3 usb_status.py`. Add `--watch` to timestamp changes without opening an MTP session. Several models share the same USB ID. The [PW7 transfer guide](docs/PW7-MTP-for-DeepSeek.md) includes a single-session download tool and an offline test.

The 143 selected files match across both source releases. The files describe several possible products. Zero therefore keeps screen geometry and [touch ranges](panel/src/touch.rs) configurable. Test both screen sizes and both ARM instruction sets with `make panel-probe`. This requires `qemu-system-arm`, `qemu-system-aarch64` and `rustup target add armv7a-none-eabi aarch64-unknown-none`.

Run `make panel` with the bare-metal ARM64 Rust target installed. The [portable adapter](panel/src/lib.rs) converts cached 1-bit or grayscale pages to a grayscale staging buffer. It accounts for padded rows, rotation and partial rectangles. A controller that accepts a frame must acknowledge its transfer before the next write. The [integration tests](panel/tests/inklab.rs) compare all pixels from the Rust renderer across 26 line offsets and exercise an update that starts partway through a byte.

The adapter compiles independently of the historical guest targets. The tests use a reference controller. Connecting real hardware still requires the correct memory layout, a display driver and a verified completion event. The [device report](docs/hardware.md) describes what is known about the 2026 board. Keep source archives and guest binaries out of Kindle update folders.

## Design notes

[Page window](src/cache.rs) · [packed rasterizer](src/packed.rs) · [guest traces](src/bench.rs) · [kernel](src/bin/micro.rs) · [exception vectors](src/bin/switch.S) · [Linux mailbox](src/bin/mailbox.rs) · [browser ABI](src/wasm.rs)

The microkernel has two cooperative tasks, fixed permissions and a shared read-only code image. It has no general scheduler, device drivers, parser isolation or fault recovery. The reader acknowledges one synchronous buffer at a time. A real E Ink driver would need an explicit lifetime for in-flight frames.

[Roadmap](DEV_PLAN.md) · [KOReader and engine research](docs/engines.md) · [Privacy and security](SECURITY.md) · [Source release checklist](CONTRIBUTING.md) · [Dependency notices](THIRD_PARTY.md)

Released under the [MIT License](LICENSE).
