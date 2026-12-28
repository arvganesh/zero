# Zero on ARM32 Linux in QEMU

Open [Zero-Linux.command](../../Zero-Linux.command) on the build Mac to start the graphical reader. Click a book or press 1, 2 or 3. Click the left or right side of a page or use the arrow keys. Tap the top margin or press Escape for Library. The page stays visible during automatic sleep after two idle minutes. Press S to sleep or wake manually. See [power controls, testing and limitations](POWER.md). Q powers off the guest. Each book remembers its page until shutdown.

## AO5 hardware preparation

The [Paperwhite reader and offline tests](AMARO.md) add a separate ARM32 userspace build for the vendor Linux interfaces. The fixture profile exercises display updates, FocalTech input, cover events and suspend in QEMU. The graphical launcher continues to use ordinary VirtIO.

## Builds from the same GPL source

All three use one emulated Cortex-A15, 1 GiB RAM, a QEMU-provided DTB, PL011 console and a separate BusyBox initramfs. Neither attaches a disk or network adapter. See the [Linux plan](../../docs/linux-bringup.md) and [microkernel comparison](../../docs/linux-microkernels.md).

| Profile | Output under target/gpl-virt | Result |
|---|---|---|
| virt | out/arch/arm/boot/zImage | 2.09 MiB. Boots 5.15.41-zero-virt with VirtIO GPU, keyboard and tablet. |
| fixture | fixture-out/arch/arm/boot/zImage | QEMU-only HWTCON ABI test device, type-B input and kernel Hall events. |
| vendor | vendor-out/arch/arm/boot/zImage | 6.9 MiB. Compiles 35 modules including HWTCON v2, FocalTech, ILI211X and Parade. Reaches Linux, then panics on the MediaTek crash-dump firmware call in mrdump_wdt_init on virt. See vendor-boot.log. |

The vendor profile starts with the captured config and adds virtual board support. The working VM profile instead starts with [virt.config](virt.config) because QEMU lacks the MediaTek firmware and peripherals. Each output has its own .config and config.delta against the capture. The private GPL tree gates three unconditional MediaTek codec directories on ARCH_MEDIATEK to avoid missing V4L2 symbols on virt. It registers the vendor-disabled PSCI poweroff function only for linux,dummy-virt. Compiler warnings are nonfatal. These are development artifacts with no physical boot, panel, battery, library partition or recovery validation.

## Rebuild

Run from the InkLab root. Use the inner linux-5.15.tar.gz from Kindle_src_5.20.3_4977900081.tar.gz and the compressed config from the Amaro capture. The default local paths are shown below. The preparation step verifies both against pinned SHA-256 digests. Keep the source and probe files local.

The Apple Silicon build uses Xcode Clang 16 and GNU make, Homebrew Bison, arm-none-eabi-binutils and openssl@3 under /opt/homebrew. The Linux path expects GNU make, ARM Linux cross GCC/binutils, flex, bison, bc, libelf and OpenSSL headers. Use a case-sensitive filesystem on Linux. Both paths require Python 3, tar, ar, gzip, Rust with armv7-unknown-linux-musleabihf and qemu-system-arm. The Debian package is extracted locally without running its installation scripts.

```sh
export GPL_ARCHIVE=target/public-kernel.source
export STOCK_CONFIG=target/pw7-probe/results/InkLab-probe-22812/config.gz
mkdir -p target/gpl-virt
curl -fSL 'https://deb.debian.org/debian/pool/main/b/busybox/busybox-static_1.35.0-4+deb12u1+b1_armhf.deb' \
  -o target/gpl-virt/busybox.deb
linux/virt/build.sh
python3 linux/virt/test.py
python3 -m venv target/gpl-virt/venv
target/gpl-virt/venv/bin/python -m pip install Pillow==13.0.0
target/gpl-virt/venv/bin/python linux/virt/demo.py --build --check
# Optional stock-derived comparison
linux/virt/build.sh vendor
```

The graphical typesetter uses macOS Baskerville and Avenir Next and the sample EPUB importer built by test.py. It bakes the pages on the host. The running guest handles input, navigation, position tracking, ink spans and writes to /dev/fb0. This is a three-book demo with fixed typography. It has no live EPUB import or reflow. The prepared guest needs only Python 3 and qemu-system-arm to launch. To launch from a terminal run `python3 linux/virt/demo.py`.

Use a fresh target/gpl-virt directory for the initial build. Reruns use the prepared source and regenerate the config from the saved capture. Use JOBS to set build parallelism. On macOS the preparation script adjusts host ELF declarations, resolves active Netfilter filename collisions, fixes a temporary filename for paths with spaces and translates one GCC warning flag. These changes apply only to the private build tree. On Linux set CROSS_COMPILE if the toolchain prefix differs from arm-linux-gnueabihf-.

## Test contract

The default test regenerates the [ARM32 sample](../../stock/arm32/README.md) and its native reference from The Crossing. Use `python3 linux/virt/test.py --reuse-reader` to rerun the VM checks with those binaries. The harness invokes the kernel's gen_init_cpio with [root.list](root.list). BusyBox mounts devtmpfs, proc, sysfs and two bounded tmpfs instances before taking over as PID 1.

- The first boot requires the expected kernel release, ARMv7 userspace, all eight native page signatures in order, a successful reader exit and guest poweroff.
- The second boot requests page zero, checks the reader's rejection and verifies that PID 1 runs the next job and powers off. Both boots have a 60-second timeout and check for kernel faults.

The smoke test uses root.cpio.gz. Check boot.log, failure.log and SHA256SUMS in target/gpl-virt. The graphical test uses demo.cpio.gz and logs to demo.log. Run `target/gpl-virt/venv/bin/python linux/virt/demo.py --check` to replay its controls without rebuilding. It sends keyboard and absolute pointer events over QMP, compares each RGB channel of QEMU screenshots against the grayscale layout, reopens the last book at page eight and checks guest shutdown.

## Measurements before the power changes

Three headless runs on this Mac with QEMU 10.0.0 TCG each passed 44 transitions and all 17 distinct 1272 × 1696 frames. The median from QEMU launch through checking the Home screenshot was 1.58 s. The three runs are recorded in timing-1.json through timing-3.json. Each includes both boot image digests. The latest run writes timing.json.

| Guest work | Samples | Median | 95th percentile |
|---|---:|---:|---:|
| Cached page submission | 60 | 4.91 ms | 10.85 ms |
| Uncached page submission | 48 | 35.32 ms | 47.42 ms |

Submission time starts when the reader dequeues input and ends when the framebuffer write returns. It excludes input delivery, scanout and physical E Ink refresh. Home is submitted before the first two pages are warmed. The reader keeps Home and two alternating page buffers, about 24.7 MiB for pixels. Reusing these buffers and clearing only prior ink avoids repeated full-frame allocations. The guest reads packed spans from RAM. The timing comparison does not include host typesetting.
