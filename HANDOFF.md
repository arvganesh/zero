# Zero engineering handoff

## Paperwhite bring-up update

The [foreground watchdog test](docs/inherited-trial.md) kept Zero alive through 35 seconds of simulated standby. A frozen reader and a failed first frame both triggered automatic resets. This tests a QEMU-only profile. The physical timer and recovery path remain unverified.

The [Amaro RAM correction](docs/msdc-trial.md) removes a color-display register that intercepted Linux directory reads. Two of six starts on the original model failed. All six starts on the corrected model reached the early service milestone. The affected emulator must be rebuilt. This change applies only to simulation.

The [extended stock startup test](docs/toprgu-return.md) found a storage risk after the earlier mount checkpoint. Stock Linux issued 2 GiB of unique discard requests on a generated disk with blank p5, p7 and p9. A second boot of that overlay issued none. In a stock-only comparison, a missing version record on p5 triggered a 1 GiB discard of p7. With the matching record in place, all three sampled blocks survived. A separate virtual timer also reset a responsive Zero reader in standby. Neither result establishes the behavior of physical eMMC or the PW7's reset circuit.

The [cover sensor trial](docs/cover.md#ao5-sensor-trial) tested GPIO14 and touch sharing an interrupt in a diskless guest. A separate [standby trial](docs/standby-return.md#key-standby-with-repeated-input) caught four silent power changes despite repeated input. The [wake changes](docs/power.md#input-during-wake) also protect the current page and pending KOReader updates. These runs cover separate simulation builds. Physical suspend, charging under Zero and a reversible native boot remain unverified.

The [AO5 board](qemu/README.md) now runs the microkernel in ARM32 by
default with the [live memory map](qemu/ao5-hardware.md). Run
`python3 amaro.py check` from Zero. The original AArch64 virt benchmarks
remain available. The December 25 report below predates this hardware
capture and emulation work. The [ARM32 display model](qemu/hwtcon.md)
supports paired updates and interrupt acknowledgments in QEMU.
The [emulator reset ROM](qemu/boot.md) loads the ARM32 kernel and complete
live DTB from virtual eMMC. The [FAT32 reader](qemu/storage.md) reads
book pages from the same card. Run `python3 qemu/test_boot.py -v` to
check reset and damaged media. The Mac handles import and pagination.
The [FocalTech model](qemu/touch.md) supports taps and horizontal swipes.
Use `python3 amaro.py reader` to try it and `python3 amaro.py check --cocoa`
to exercise the automated reader test with a Mac window.
The [first-instruction test](qemu/native-entry.md) exercises the microkernel's
entry checks in QEMU before it starts peripheral drivers. Run
`python3 qemu/test_entry.py -v`. The [Linux app](stock/arm32/README.md)
tests the shared parser output and renderer using the stock operating system.
The [peripheral evidence](qemu/native-peripherals.md) and
[recovery assessment](qemu/recovery.md) identify what remains unverified.
There is still no flashable image. Start with the [PW7 readiness report](docs/readiness.md)
and run `python3 tests/test_release_evidence.py -v` to check the included results
without a Kindle. The [save failure tests](docs/save-loss.md) cover the ARM32
warning, cover wake and confirmed return to archived Linux.
The [updated panel tests](docs/panel-power.md) cover failed wake scans, stale transfers and the captured FP9937 wiring. See the [virtual watchdog trials](docs/panel-power.md#automatic-return-after-an-unconfirmed-frame) for automatic restarts after a failed first frame or wake.
The [second stock startup](docs/remount-return.md) checks ext4 recovery after a simulated reset. The [MTP guide](docs/PW7-MTP-for-DeepSeek.md)
explains the Mac file transfer workflow and how to handle disconnects.
The offline tools [check boot component placement](docs/restore-check.md#check-one-boot-pair)
and [rebuild a complete user area](docs/user-area.md#rebuild-a-local-copy) in a new file.
A rebuilt file counts as a copy of its source, never as a second capture.

## Original simulator handoff

**25 December 2026 · Simulator shipped · Native Paperwhite port blocked**

Zero explores how to make an e-reader feel fast while keeping memory use and idle power low. The long-term target is a 2026 Kindle Paperwhite, called PW7 in this project, with the option to return to Amazon's OS. **There is no flashable Zero image or dual-boot implementation.** The physical Kindle remains unchanged.

## Start here

1. Extract the ZIP and open [Zero-Simulator.html](Zero-Simulator.html) in a modern browser. No build or sign-in is required. The [hosted version](https://inklab-epaper.politegazelle128.chatgpt.site) is private to the owner. The ZIP is sufficient for another engineer.
2. Turn a page, then swipe up from the bottom and drag the slider. Tap the preview to jump or **Back to page** to keep your place. Press **D** for display settings and **R** to clear ghosting. **?** lists the controls.
3. Open [Zero.html](Zero.html) for the cache inspector and benchmarks. The two apps store books and progress separately in the browser. [The Crossing](samples/The-Crossing.epub) is a safe test input.
4. To test actual Zero page images on the stock reader, run the [temporary Wi-Fi trial](docs/stock-browser.md). The page uses the reader's own optical refresh. The Kindle browser controls display updates and image scaling.

## Architecture and evidence

| Component | What runs today | Where to work |
|---|---|---|
| Simulator | Canvas renders pages and models 16 gray levels, interrupted updates, ghosting, full refreshes, front light and sleep. Physical timing is uncalibrated. | [Device controls](web/device.js), [optical model](web/panel.js), [builder](build.py) |
| Page cache | The reader stores rendered pages. Smart prefetch follows reading direction and backs off after jumps. The browser uses Rust through WebAssembly. | [Cache](src/cache.rs), [Wasm interface](src/wasm.rs), [packed rasterizer](src/packed.rs) |
| ARM experiments | A two-task microkernel, a single-address-space guest and Linux socket/futex variants run under QEMU. Their display consumer samples pixels and replies with a checksum. | [Microkernel](src/bin/micro.rs), [unikernel](uni/src/main.rs), [Linux](src/bin/linux.rs) |
| Panel adapter | Pixel conversion, padded rows, partial updates, rotation and touch mapping passed synthetic 32-bit and 64-bit ARM tests at 1264 × 1680 and 1272 × 1696. Physical controller I/O remains open. | [Adapter](panel/src/lib.rs), [touch](panel/src/touch.rs), [test log](benchmarks/hardware/qemu-panel.txt) |

**Keep the seven-slot Smart default.** The mixed trace reused 228 of 240 requests (95%). Seven packed monochrome frames used 1.77 MiB. Browser canvases have a different memory cost. [Cache measurements](docs/measurements.md)

Across six paired QEMU runs, median software wait was **23.01 µs for the microkernel and 6.00 µs for the single-address-space guest**. The 17 µs advantage says little about visible page latency or battery life. For a first native port, prefer Linux where drivers exist, isolate untrusted imports and use direct calls within the renderer. [Architecture decision](docs/architecture.md) · [Paired data](benchmarks/architecture/paired.csv)

## Device status and next experiment

The [device and firmware review](docs/paperwhite-review.md) compares two December 2026 source releases for the same model. Linux and MTP matched. The [U-Boot change](docs/paperwhite-review.md#u-boot-version-reporting) adds a query for five existing boot component values. It leaves image selection and verification unchanged. The review found no documented owner shell for the Paperwhite.

The owner reported firmware **5.20.3.0.2**, build **5005950001**. A read-only USB check confirmed an Amazon Kindle Paperwhite exposing MTP (`1949:9981`). Several models share this ID. It did not identify the board or provide a shell. The exact build was absent from Amazon's source index when checked. All 143 selected hardware source files matched across earlier 2024 and 2026 releases, leaving the active board and screen configuration uncertain. [Hardware evidence](docs/hardware.md) · [Source comparison](docs/generations.md)

**First physical result.** The owner confirmed that the [Wi-Fi browser trial](docs/stock-browser.md#first-physical-trial) displayed Zero on the Paperwhite and reported slight ghosting. A separate dark patch appeared over the story text when pressing **Next** and cleared as the new page appeared. The checkerboard and monochrome Rust text turned without a visible black flash. Compare the same story turn using **Contents → Read in black and white** to test the effect of source shades. The Kindle's stock OS controlled the display. The native ARM guests remain untested on the device.

**Next experiment.** Compare the browser trial, the [eight-plate PDF](samples/Zero-Display-Test.pdf) in the stock reader and **Library → Display test** in the simulator. Follow the [test guide](docs/panel-test.md). Hold plate 5 for five seconds, turn to 6 and repeat with 7 → 8. Record residual marks, visible flashes and time to settle over three trials under fixed lighting.

**Before any firmware work**, establish the exact board and drivers, a documented way to start an alternate OS, and independent restoration if startup fails. Dual boot also needs a tested selector and fallback to stock. The owner reported research permission for a course. No board kit or recovery procedure was provided. Never flash the QEMU guests, `target/Image` or `target/init.cpio` to the Kindle.

## Rebuild and verify

Run from the extracted `inklab/` directory. The development machine used Rust 1.90 with Clippy, Python 3.13, Node 22 and QEMU 10 with ARM and AArch64 system emulators. Chrome previously crashed on the owner's Mac. The following checks run without launching it.

```sh
rustup target add wasm32-unknown-unknown aarch64-unknown-none armv7a-none-eabi
npm install --no-save --package-lock=false @napi-rs/canvas@0.1.100
make simulator
cargo test --locked --release --lib
make panel-probe
python3 -m unittest discover -s tests -p 'test_architecture.py'
python3 package_source.py
```

Edit the source under `web/` and rebuild before sharing. The owner's separate Sites checkout serves a copy of `Zero-Simulator.html` as `dist/index.html`. Rebuilding locally does not publish. The ZIP excludes hosting credentials, vendor source archives, personal books and guest build products.

[Full README](README.md) · [Development plan](DEV_PLAN.md) · [Privacy and safety](SECURITY.md)
