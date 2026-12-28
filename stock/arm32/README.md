# InkLab stock Linux reader test

This is a standalone Linux application for a single sample EPUB. It runs in user space and has no firmware installation, partition access or direct panel driver. It embeds all eight pages of *The Crossing* prepared by the existing AO5 importer.

The [compact backup tools](../../docs/compact-backup.md) and [compressed backup checks](../../docs/packed-return.md) are separate utilities. The reader never invokes them.

From the InkLab root, use Rust with the `armv7-unknown-linux-musleabihf` target and Python 3. Run without `--qemu` to skip the optional Linux guest test, which needs `qemu-system-aarch64` and the existing `target/Image`.

```sh
python3 stock/arm32/build.py --qemu
target/stock-arm32/release/inklab-stock
```

The build writes into `target/stock-arm32/`. The native executable and all eight PNGs are available there under `release/inklab-stock` and `page-1.png` through `page-8.png`. The static ARM32 Linux executable is `armv7-unknown-linux-musleabihf/release/inklab-stock`. The optional test boots that executable as init under an AArch64 Linux compatibility layer in QEMU, compares all eight signatures against the importer and records the console in `linux.log`. The host stops the VM after completion.

## Application interface

- No arguments renders every page in memory, prints sampled pixel signatures and checks them against the importer. A successful run ends with `DONE stock`. This mode writes no files.
- `--png 2 /absolute/new.png` checks all pages and saves page 2 as a 1272 × 1696 monochrome PNG. Choose a new absolute path. Existing files are refused.
- `--show 2 /absolute/new.png` also requests a single display update through `/usr/sbin/eips -g`. The PNG remains at the specified path. The stock UI can repaint over it.

The local 5.20.3 firmware archive contains the PNG invocation in `/etc/upstart/functions`, and `/usr/sbin/eips` links to `eips_v2` with PNG support. This is evidence for the command syntax. The actual 5.20.3.0.2 test returned exit 126 with permission denied for the app on USB storage. No page was generated and the display update was never reached. The signatures sample pixels and cannot verify every pixel or physical refresh quality.

## Hardware report

The optional [stock test helper](check.sh) expects the Linux application in
the root of Kindle user storage as `inklab-stock`. It runs without elevation.
It creates a new `InkLab-AO5-<pid>` directory there, requests page 1 through
the stock display utility when present and saves its report. It only reads
a few kernel build flags, the loaded-image indicator, watchdog timeout
and eMMC geometry from Linux's public interfaces. It opens no partitions
and requests no boot changes.

After copying the result directory back to the Mac, run
`python3 stock/arm32/report.py PATH_TO_RESULT_DIRECTORY` from InkLab.
This compares the eight sampled signatures and first page PNG with the
same build's local references. Missing configuration stays unknown.
A value of zero in `kexec_loaded` means no replacement image is currently
loaded. It cannot establish whether the kernel accepts a given image.

## Passive screen activity measurements

The [stock baseline](../../docs/power.md#physical-pw7-baseline) records available memory, battery telemetry and display-controller interrupts. [quick.sh](quick.sh) is the bounded 8-second logger used for Quick Settings. It uses a fixed new filename and refuses to overwrite it. The [CSV](../../docs/pw7-readings.csv) contains only elapsed times and sensor readings. To reprocess the two saved reports on the Mac, use the following command from the project root.

```sh
python3 stock/arm32/measure.py target/zero-passive/report.txt target/zero-quick/report.txt
```
