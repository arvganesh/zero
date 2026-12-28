# Can Zero run on a 2026 Paperwhite?

[Device and firmware review](paperwhite-review.md) · [Comparison of the December 2026 source releases](../benchmarks/hardware/pw-release-diff.json)

**Deployment decision · 25 December 2026**  
Keep the Kindle on its stock firmware. I could verify neither a manufacturer-supported dual boot for Amazon's 2026 Paperwhite nor an independent recovery path after a failed owner OS boot. Neither Zero guest is a PW7 image. A physical Paperwhite answered a read-only USB identity request. The owner later confirmed that the [stock browser trial](stock-browser.md#first-physical-trial) displayed Zero pages with slight ghosting. The native ARM tests ran in QEMU.

## What the Mac could see over USB

The connected reader reported **Amazon Kindle Paperwhite**, vendor and product ID `1949:9981`. Its single active interface was labeled **MTP** (Media Transfer Protocol). The Mac received a successful standard MTP device-information response that confirmed the product name. The version field gave no usable Kindle firmware version. We skipped the serial field, opened no storage session and wrote no files to the reader.

The [libmtp device table](https://github.com/libmtp/libmtp/blob/master/src/music-players.h#L3669-L3671) and reports for the [2024 Paperwhite](https://github.com/libmtp/libmtp/issues/231) and [Signature Edition](https://github.com/libmtp/libmtp/issues/385) demonstrate why this ID alone cannot select a board. The USB device revision is a separate descriptor from Kindle firmware. Check **Settings → Device Options → Device Info** on the reader for the model and software version.

**Installed version reported by the owner** · `5.20.3.0.2`, build `5005950001`. The [Amazon source index](https://fireos-eink-src.s3.amazonaws.com/sOWZpneAqEhkBzj4AMF7W8OvtS/index.html) checked on 25 December 2026 contained neither this version nor this build number. Its newest listed 2026 Paperwhite entry was `5.20.3.0.1_4996000002`. The two 5.20.3 archives used for the [earlier comparison](generations.md) describe different builds. No exact-build match or reason to change the installed firmware follows from that comparison.

To repeat the passive check in a Mac terminal, run `python3 usb_status.py` from the Zero folder. The [script](../usb_status.py) reads only the Mac's USB registry. It limits its output to known product names and the MTP label for this shared ID. It sends no requests to the reader.

### When a transfer works once and then drops

See the [PW7 MTP handoff](PW7-MTP-for-DeepSeek.md) for the single-session libmtp sequence, folder IDs and upload checks.

The later diagnostics used one Mac process per batch. It opened a single libmtp handle, found the files, transferred them, verified the result and released the handle at exit. PW7Dump ran on the Kindle after disconnection. There was no persistent USB shell or keepalive.

On this Mac, the libmtp 1.1.23 supported-device table returned `0x18008106` for `1949:9981`. The [entry](https://github.com/libmtp/libmtp/blob/v1.1.23/src/music-players.h#L3654-L3655) uses a [flag set](https://github.com/libmtp/libmtp/blob/v1.1.23/src/device-flags.h#L314-L320) that requests a [USB reset during close](https://github.com/libmtp/libmtp/blob/v1.1.23/src/libusb1-glue.c#L1977-L1986). This can explain drops between tools. We did not capture a USB trace of the failing session.

Use one MTP client. Quit OpenMTP before running libmtp. Skip a separate detection command when possible. For two known file IDs, [mtp-connect](https://github.com/libmtp/libmtp/blob/v1.1.23/examples/connect.c#L103-L155) accepts repeated operations on a single handle. The [argument parser](https://github.com/libmtp/libmtp/blob/v1.1.23/examples/connect.c#L35-L46) splits each pair at a comma. Substitute current object IDs and fresh destination names. Connect only the intended MTP device. Check both outputs individually.

```sh
mtp-connect --getfile '123,first.txt' --getfile '456,second.txt'
```

To observe a later session, start `python3 usb_status.py --watch` in another terminal. Stop with Control-C. It checks the Mac registry every half second without opening MTP. An absent interface or changed registry entry indicates a USB visibility change. It cannot identify a cable fault or prove a reset. A registry read error is reported separately. A stable entry during a failed transfer points toward checking the exact MTP error and client ownership. Brief events can be missed.

| Kind of access | What we verified |
|---|---|
| Mac terminal communicating with the reader | A standard MTP identity request worked. [Amazon's USB File Manager](https://digprjsurvey.amazon.com/csad/help/node/TCUBEdEkbIhK07ysFu) provides a document transfer workflow. |
| Commands running on the Kindle | There was no USB networking or serial console interface in this connection. [Supernet](https://github.com/katadelos/supernet) manages a reader-side SSH server and separate network interface. [kTerm](https://github.com/bfabiszewski/kterm) runs on the reader itself. Both depend on the ability to run software there first. |
| Starting a second OS | Even a running command shell would leave the early boot, hardware support and independent recovery requirements unresolved. |

## Can the PW7 keep Amazon's OS and offer Zero at startup?

Dual boot requires a supported way to select a second operating system **before** either system starts. A reader app, alternate launcher or web page runs inside the already booted OS. A separate copy of the book library also provides no OS selection.

| Requirement | What Amazon documents | Decision for Zero |
|---|---|---|
| Owner software and startup selection | The [2026 Paperwhite guide, chapters 1, 7 and 8](https://d1ergij2b6wmg5.cloudfront.net/kug/kindle_paperwhite_2026/v1/en-US/html/kug.html) covers power controls, USB file transfers, browser access and settings. Its startup and settings sections document no secondary OS selector, removable OS boot or developer boot mode. | No supported way found to start Zero as a second OS. A USB file transfer is insufficient. |
| Board support | The [source notice](https://digprjsurvey.amazon.com/csad/help/node/200203720) covers components under free and open-source licenses. [Amazon's Fire OS development portal](https://developer.amazon.com/apps-and-games/fire-tablets) targets Fire hardware. | I found no public PW7 development board specification, owner image format or boot contract for this model. Neither source availability nor a Fire app SDK establishes one. |
| Return to stock after a failed boot | Amazon documents [restart for transient hangs](https://digprjsurvey.amazon.com/csad/help/node/G9WDGDTCSDQMSU7Z), [updates through the running system](https://digprjsurvey.amazon.com/csad/help/node/GFAE5G5UGCYA25DW) and a [factory reset that erases user data](https://digprjsurvey.amazon.com/csad/help/node/G4EWAYLEKM2UGFAC). | None documents a way to restore an unbootable OS independently of the running Kindle interface. Keep the original installation intact. |

These are limits of the public evidence. The review establishes neither the device's internal partition arrangement nor a hardware impossibility. Before reconsidering dual boot, obtain a manufacturer reference for the exact board revision covering owner software, a one-time alternate boot with a stock fallback, and an independent restore mechanism. An update release number alone cannot resolve those questions.

## What works today

| Goal | Recommended route | What that proves |
|---|---|---|
| Read a personal book on a stock Kindle | Use [Send to Kindle](https://www.amazon.com/sendtokindle) if uploading to Amazon is acceptable. [Amazon lists EPUB, PDF and TXT](https://digprjsurvey.amazon.com/csad/help/node/TCUBEdEkbIhK07ysFu) among its accepted inputs. | Amazon delivers the book to its own reader. Zero's page cache and statistics stay separate. |
| Try Zero's output without changing firmware | Use **Library → Export TXT** for a stock reader trial or **Pocket HTML** for a web page with chapter links. [Amazon's 2026 guide, chapter 7](https://d1ergij2b6wmg5.cloudfront.net/kug/kindle_paperwhite_2026/v1/en-US/html/kug.html) documents JavaScript, cookies and direct TXT downloads. | The [pocket export](../web/extras.js) needs no WebAssembly. Testing its browser rendering requires a page the Kindle can reach. Direct HTML or EPUB downloads are absent from Amazon's list. The full app's WebAssembly, storage and file picker still need device tests. |
| Run the native microkernel | Continue using [QEMU's generic Arm virt machine](https://www.qemu.org/docs/master/system/arm/virt.html). | Tests the cache, IPC and memory permissions on a virtual board. It cannot measure physical refresh latency or battery life. |

The [wireless inbox](transfer.md) receives uploads on a Mac. It does not serve books to the Kindle. For a browser trial use an ordinary, non-sensitive test page. The Kindle guide says its browser remembers the last URL.

## What we verified

- **Model.** Check *Settings → Device Options → Device Info* and record the model and firmware locally. A serial number is unnecessary. Amazon distinguishes the 2026 Paperwhite and Signature Edition from the 2024 12th-generation model. The 2026 release has a 7-inch 300 ppi panel and the power button at top right. [Amazon device identification](https://digprjsurvey.amazon.com/csad/help/node/Tnx3eeuXDtZL0Q91ms)
- **Source availability.** Amazon's [component source index](https://fireos-eink-src.s3.amazonaws.com/sOWZpneAqEhkBzj4AMF7W8OvtS/index.html) lists both 2026 Paperwhite editions, including builds `5.20.3_4977900081` and `5.20.3.0.1_4996000002`. The [software update page](https://digprjsurvey.amazon.com/csad/help/node/GKMQC26VQQMM8XSW?theme=light) listed 5.20.3 during this review. A source archive's date does not establish the version installed on a device. I inspected the public 5.20.3 component archive below. I did not build or execute vendor code.
- **Board clues.** The [experimental eink-emulator profile](https://github.com/katadelos/eink-emulator/blob/main/docs/paperwhite-7.md) models Amaro/AO5, MediaTek, 1 GiB RAM and 1272 × 1696 pixels. It describes a signed kernel image and uses a synthetic panel waveform. Treat these as emulator assumptions pending hardware confirmation. Preserve Zero's 1264 × 1680 fixture for comparable historical results. A separate profile for 1272 × 1696 would need 269,664 bytes per tightly packed monochrome page before stride padding.
- **Application support.** The [Véra project's compatibility statement](https://github.com/KindleModding/kindlemodding.github.io/blob/main/content/jailbreaking/Vera/__index.md) lists PW7 support as future work. A matching software version on another model cannot establish compatibility. Even a working third-party application would establish only that userspace route.

## Comparison with the 2024 Paperwhite

The [cross-generation comparison](generations.md) found identical contents across all 143 selected Linux files. That includes the five reference display profiles, the other 64 ARM MediaTek board and include files, seven kernel configurations, 39 display controller files, one light driver and 27 touch or pen sources. The same source tree can support multiple hardware configurations. We still need independent evidence to identify which configuration this reader uses.

## Inspection of the 2026 Paperwhite component source

Amazon's [source index](https://fireos-eink-src.s3.amazonaws.com/sOWZpneAqEhkBzj4AMF7W8OvtS/index.html) links the 2026 Paperwhite to [the 5.20.3 component archive](https://fireos-eink-src.s3.amazonaws.com/tn3IOv4MKzVJhuY3giZOseR7er/Kindle_src_5.20.3_4977900081.tar.gz). The retrieved file was 435,997,760 bytes, passed gzip verification and contained 66 regular files, including Linux 5.15, U-Boot and a toolchain note. Its locally computed SHA-256 is `878b9ab66d49fcf0bdc3a99259bf9ac118ad33049c5b1de57ec1fd677a20bd82`. This identifies the inspected copy. It is not a vendor attestation. No vendor code is distributed in Zero's source ZIP.

I checked the build instructions against the target. The top-level `gplrelease/TOOLCHAIN_BUILD_HOW-TO.txt` covers building a cross-compiler with Poky. The bundled U-Boot `doc/README.mediatek` describes an MT7623N Banana Pi R2 and an MT7629 reference board. The example layouts belong to those boards. Neither file provides a 2026 Paperwhite install, startup selector or restoration procedure.

The following paths are relative to the archive's `gplrelease/linux-5.15.tar.gz`.

| Source | Observation | Implication |
|---|---|---|
| `arch/arm/boot/dts/mediatek/sangria.dts` lines 312–352 | Y8 grayscale, monochrome, 1272 × 1696 display and panel, 107 × 144 mm, rotation zero | The diagonal is about 7.06 inches and density about 300 ppi. That is close to Amazon's nominal figures for the 2026 reader. Matching dimensions alone cannot identify a board. |
| `arch/arm/boot/dts/mediatek/mt8110-bellatrix-7.dts` lines 178–179 and 204–205 | 1264 × 1680 is also present | Preserve this benchmark geometry. The archived configuration gives no assurance that either panel is the user's exact unit. |
| `arch/arm/boot/dts/mediatek/sangria.dtsi` line 7 and `mt8110.dtsi` lines 85–102 | The tree under 32-bit ARM includes two Cortex-A53 CPU nodes | ARM64 capability in the CPU family is insufficient to choose an execution mode, startup ABI or boot image. |
| `drivers/misc/mediatek/hwtcon_v2/hwtcon_fb.c` lines 89–139, 226–227 and 1183–1190 | Width and height can swap with rotation. Byte pitch derives from pixel format and width. | Require runtime width, height, row pitch, pixel format and orientation before writing a frame. The portable adapter covers the conversion side. |
| `include/linux/hwtcon_ioctl_cmd.h` lines 268–285 and `drivers/misc/mediatek/hwtcon_v2/hwtcon_core.c` lines 1291–1335 | Submission and completion are distinct. A return value of zero alone does not establish that the requested display operation finished. | Hold a staging buffer until the controller provides a matching positive acknowledgement. Measure the optical result independently. |

The MediaTek device tree files and display code examined did not establish an Amaro, AO5 or PW7 identity for Sangria. The published files include multiple related products. There is no verified selection for the specific unit here. A source release does not supply the owner's alternate-boot authorization, independent restore mechanism, panel calibration or an installable Zero system.

[Portable panel adapter](../panel/src/lib.rs) · [Touch normalization](../panel/src/touch.rs) · [Pixel and stride tests](../panel/tests/inklab.rs). The adapter runs on 32-bit and 64-bit ARM in [QEMU](../benchmarks/hardware/qemu-panel.txt). It runs no vendor code, touches no panel registers and has no physical controller implementation.

## Why these builds cannot be flashed

| Zero component | Assumption that a board port must replace |
|---|---|
| [Runner](../run.py) and [linker](../kernel.ld) | The loader provides QEMU's memory map, a Cortex-A72 virtual CPU and a fixed entry address. A port needs a verified boot contract, CPU execution mode and board memory layout. |
| [Kernel](../src/bin/micro.rs) and [exception vectors](../src/bin/switch.S) | Memory tables, stacks, UART and shutdown are board-specific. A physical board also needs interrupt routing, timers, storage, input and suspend support. |
| [Display consumer](../src/bench.rs) | A sampled checksum acknowledges completed work. A real controller needs pitch, rotation, pixel format, waveform selection and an explicit completion event before reusing a buffer. |
| [Unikernel-style guest](../uni/src/main.rs) | Uses the same QEMU memory map and virtual UART. A single address space changes the reader handoff and has no effect on the board boot requirements. |
| [Linux guest](../src/bin/linux.rs) | The benchmark requires PID 1 and an Zero VM marker, then requests poweroff on completion. Reuse the Rust library from an unprivileged application with a separate entry point. Keep the VM binary out of device packages. |
| [Reader](../Zero.html) and [simulator](../Zero-Simulator.html) | Both run as browser documents. Simulated sleep, navigation and appearance cannot select a physical device's startup OS. |

## Where alternate boot can be tested

For development of boot selection itself, Raspberry Pi documents [one-time trial boot and independent bootloader recovery](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html) and [A/B selection at partition level](https://www.raspberrypi.com/documentation/computers/config_txt.html). These are board-specific capabilities. A/B trials test fallback behavior and would still need a user-facing selector for interactive dual boot. This is an engineering reference, with no implication that the Paperwhite implements the same features. The QEMU binary would also need its own Raspberry Pi port.

## Hardware decision gates

1. **If a supported application runtime becomes available**, start with an unprivileged reader. Confirm touch coordinates, orientation, framebuffer stride, page completion and resume after sleep. Leave the boot environment intact.
2. **Before considering persistent firmware changes**, require an exact-board port, a documented owner-authorized boot path and independent recovery that works even when the main OS fails. Demonstrate restoration on a development unit first. Without those three, keep the PW7 as a stock comparison device.
3. **If hardware timing is the priority**, consider a [Raspberry Pi 4](https://www.raspberrypi.com/products/raspberry-pi-4-model-b/specifications/) with a [Waveshare 6-inch HD e-Paper HAT](https://www.waveshare.com/product/displays/e-paper/6inch-hd-e-paper-hat.htm). This provides a removable-OS development platform and a panel with partial refresh. Start with Linux and a separate display adapter. Its power draw and panel behavior only characterize that bench setup.
4. **Measure before claiming a win.** Use identical text, light level, radio state, temperature and cadence. Compare 100 turns in each of three trials. Record input to submission, first visible change, settled image, residual ghosting, energy per 100 turns and an independent eight-hour standby run. Separate the panel's completion signal from visibly settled text.

## Firmware extraction (25 December 2026)

The [offline kernel check](user-area.md#inspect-a-kernel-backup) recognizes the archived Amaro 5.20.3 FIT structure and its AO5 display geometry. Its embedded tree names MediaTek MMC drivers at `/mmc@11230000`. The saved live tree names `falcon_blk` there. Treat the archived tree as a separate source from the runtime hardware description.

Amazon's 5.20.3 OTA update for the 2026 Paperwhite was retrieved from the CDN and extracted with KindleTool. The image is a Recovery V2 Fullbin (FB03) targeting platform **Amaro5**, signed with Amazon's 2K production key (`pubprodkey02.pem`). It covers 9 device IDs (0x1720–0x1725, 0x18B6–0x18B8).

| Component | File | Size | Type | Role |
|---|---|---|---|---|
| Preloader | `bl2.img` | 179 KB | Boot-area container (banner `EMMC_BOOT`) | MediaTek preloader for MT8512. USB download mode, anti-rollback enforcement via eFuse, RSA signature verification of all downloaded components. |
| Trusted OS | `tee.img` | 616 KB | FIT image in DTB wrapper | OP-TEE trusted execution environment. |
| Bootloader | `u-boot.bin` | 701 KB | FIT image in DTB wrapper | U-Boot fitImage, labeled "Bellatrix". One-time unlock mechanism via signed certificates. Fastboot UDP disabled. |
| Kernel | `boot.img` | 10 MB | FIT image in DTB wrapper | Linux kernel + initramfs. |
| Fast resume | `quickboot.img` | 208 KB | FIT image in DTB wrapper | Quick-boot resume image. |
| Rootfs | `rootfs.img.gz` | 456 MB | gzipped ext4 image | Root filesystem. |
| User data | `data.stgz` | 142 MB | Signed tar.gz | User data partition template. |

Each component has a 256-byte RSA signature file. `metadata.txt` tracks bootloader version numbers (kernel=2, quickboot=1, lk=1, tee=1, u-boot=2).

### Security architecture (confirmed from preloader strings)

- **Anti-rollback**: Enforced via eFuse for TEE, U-Boot, and LK versions. Preloader refuses to boot older signed images even if they pass RSA verification.
- **USB download mode**: `platform/mt8512/drivers/usbdl/download.c` — CDC ACM class. Every downloaded image passes `usbdl_verify_da` + `fit_verify_configed_sign` + `rsa_verify`.
- **U-Boot unlock**: One-time unlock via signed certificate (`Dunlock_code`). Requires Amazon's private key to sign the unlock payload. "Fastboot UDP not enabled."
- **GPT verification**: Preloader checks GUID Partition Table signatures.

### What this means for native boot

No unprotected execution path was found in the preloader or U-Boot. The software jailbreak (Véra → root) remains the only confirmed entry point. Root access has since read boot areas 0 and 1 back; the boot-area-0 dump matches this extracted `bl2.img`, `u-boot.bin` and `tee.img` byte for byte (see [eMMC boot area readback](#emmc-boot-area-readback-25-december-2026)).

For a future public repository, keep firmware, device backups, serial numbers, credentials, proprietary waveforms and personal books outside the source tree. Publish portable code, synthetic fixtures, measured results and links to upstream sources.

## eMMC boot area readback (25 December 2026)

The recovered root session read boot area 0 (`/dev/mmcblk0boot0`, 4,194,304 bytes) and wrote nothing to it. A reconstruction from the extracted firmware — `bl2.img` at `0x000000`, `u-boot.bin` at `0x080000`, `tee.img` at `0x180000`, `0x00` fill elsewhere — matches the dump byte for byte. No non-zero byte sits outside the three files' ranges.

| Offset | Size | Content |
|---|---|---|
| `0x000000` | 183,296 B | `bl2.img` container — Kindle first-stage preloader (strings: `MT65xx Preloader`, `USB CDC ACM for preloader`, `platform/mt8512/drivers/usbdl/download.c`): `EMMC_BOOT` banner and header words (`1` at `0x0C`, `512` at `0x10`, little-endian) in the first 512 bytes; `BRLYT` layout header at `0x000200` (executable entry point not established) |
| `0x02BC64` | 893 B | Plain device tree (FDT version 17, no `/images`) inside the BL2 container |
| `0x080000` | 717,523 B | `u-boot.bin` FIT (version 17, `/images` and `/configurations`, `totalsize` 717,523) |
| `0x12CC30` | 8,835 B | Plain device tree (FDT version 17, no `/images`) inside U-Boot |
| `0x180000` | 630,803 B | `tee.img` FIT (version 17, `/images` and `/configurations`, `totalsize` 630,803) |
| end `0x21A013` | — | `0x00` to the 4 MiB end; last non-zero byte at `0x21A011` |

Three independent hash computations agree: the device's `sha256sum` output, a Mac-side recomputation and the reconstruction — `31ae0b6da3b3cd14b615cea781f45a0e2c3264c8f069f05a27cbc50542a41157`. The FITs were confirmed by structure, not magic alone. A `d00dfeed` word at `0x0E2534` sits inside U-Boot ARM instructions with nonsense header fields (`totalsize` 121,646,569, version 20,707); it is not a device tree.

Boot area 1 (`mmcblk0boot1`) was read back on 25 December 2026. Both recorded SHA-256 checksums agree with the locally verified 4,194,304-byte image. It contains identity data and a QuickBoot firmware component. The digest and capture identifier stay private.

| Offset | Size | Content |
|---|---|---|
| `0x000000` | 16,504 B | `beefdeed` IDME table, 31 items: board and vendor IDs, serial, Wi-Fi and Bluetooth MACs, calibration, boot-mode counters, manufacturing record and unit-specific keys. Unique per unit; values are not reproduced here and the dump stays local. |
| `0x070000` | 2,352 B | Unidentified 2,352-byte blob (no IDME or FDT magic; matches no extracted component). Purpose unknown; saved locally as `region-70000.bin`. |
| `0x080000` | 213,197 B | Ubiquitous QuickBoot FIT, byte-for-byte identical to the archive's `quickboot.img` (FDT version 17, `totalsize` `0x340CD`, description "Quickboot fitImage for Bellatrix"): images `fbios` (156,940 B, load `0x5F9A0000`) and `sbios` (54,728 B, load `0x5F980000`), both `type=firmware`, ARM, uncompressed, each matching the SHA-256 recorded in its FIT `hash` node. |
| end `0xB40CB` | — | `0x00` to the 4 MiB end; last non-zero byte at `0xB40CB`. |

The FIT's `/configurations/conf` signature node signs `fbios` and `sbios` (`sha256,rsa2048`, signer `mkimage` 2020.01, key hint `fireos-production`); the RSA-2048 signature value is the 256-byte run at device `0xB3E84`–`0xB3F84`. No DER certificate exists in the FIT: the `30 82 C4 1A` run sometimes read as one sits 136 bytes inside this signature and declares 50,202 content bytes where only 449 remain. The FIT is byte-for-byte identical to the `quickboot.img` shipped in the update archive (SHA-256 `dd2d74289f38a0ccf3c99fa7487a945948abfaccd2e0c174fcd3918715d1dcae`), so it is distributed QuickBoot firmware, not evidence of a saved session. Its payload strings support a QuickBoot engine role for `fbios` (banner `UBIQ`, build stamp `5db82070 2024/04/24`, licensed to Amazon, snapshot machinery strings, `Not MT8113` platform check matching the `mt8113-ao5` and `mt8110_bellatrix` strings in U-Boot) and a storage service role for `sbios` (also `UBIQ`: MMC/SDHI access, `sbios call` commands, SANITIZE/erase); strings alone do not establish runtime behavior. `u-boot.bin` contains a "fail to load quickboot partition" diagnostic, but where that path reads and whether it is the only loader is not proven by the string. No automatic fallback from boot area 0 to boot area 1 has been demonstrated on this unit.

The verified copy is still not a recovery path. It becomes one only with an independent environment that can execute and write the area back when the installed kernel cannot run. Both boot areas have owner-only copies outside the Cargo build directory on the same Mac. The [offline audit](../qemu/recovery.md#local-backup-check) checks them without including the private files in the source package.

## Rootfs hardware analysis (kernel 5.15.41-lab126, build 4977900081)

The extracted root filesystem (1.3 GB ext4, decompressed from `rootfs.img.gz`) provides kernel module inventories, hardware configuration scripts, and device paths that identify the SoC subsystem composition. All addresses below are **from rootfs sysconfig and upstart scripts** — they have not been verified against physical hardware registers or a running device.

### SoC identity: MT8110 with MT8113/MT8512 heritage

The SoC is identified as **MT8110** in the GPL device tree filename (`mt8110-bellatrix-7.dts`), but the kernel's built-in driver naming reveals its actual silicon lineage:

| Driver | Platform ID | Role |
|---|---|---|
| `pinctrl-mt8113.ko` | MT8113 | Pin controller (GPIO, pull-up/down, muxing) |
| `cmdq-platform-mt8512.ko` | MT8512 | Command queue engine (display pipeline mailbox) |
| `mdp_drv_mt8512.ko` | MT8512 | Media Data Path (display compositor) |
| `clk-chk-mt8512.ko` | MT8512 | Clock tree validation |
| `i2c-mt65xx.ko` | MT65xx | I2C bus controller |
| `spi-mt65xx.ko` | MT65xx | SPI bus controller |
| `8250_mtk.ko` | Generic MTK | 8250-compatible UART |

The MT8110 is not an independent silicon design. It appears to be a custom SKU sharing the MT8113 pin controller IP and the MT8512 display/media pipeline, packaged with a single Cortex-A53 core. The MT8512 is a tablet-oriented SoC; its display compositor (MDP) and command queue engine (CMDQ) form the e-reader's screen update pipeline.

### Kernel built-in driver inventory

The kernel (`boot.img`, 7.4 MB ARM zImage) has 468 built-in modules. The loadable `extra/` directory contains only 5 modules. Key subsystems:

**Clock and power** — `clk-common.ko`, `fhctl.ko`, `clk-chk-mt8512.ko`, `clk-disable-unused.ko`, `clk-bringup.ko`, `mtk-scpsys.ko` (power domains), `mtk-pm-domains.ko`, `mtk-dvfsrc.ko` (DVFS resource control), `mtk-svs.ko` (Smart Voltage Scaling)

**Interconnect and memory** — `mtk_iommu.ko`, `mtk-smi.ko` (Smart Multimedia Interface), `emi.ko` (External Memory Interface), `emi-mpu.ko` (memory protection), `mtk-icc-core.ko` (interconnect), `mtk-cqdma.ko` (DMA engine)

**Display pipeline** — `fb.ko` (framebuffer core), `fp996x_bl.ko` (Fitipower FP996x backlight), `backlight.ko` (backlight class), `pwm-mediatek.ko` (PWM for dimming), `mdp_drv_mt8512.ko` (MDP compositor), `mdp_larb.ko` (local arbiter), `mtk-mdp.ko`, `mtk-vpu.ko`, `mtk-vcu.ko`, `mtk_jdec_core.ko` (JPEG decode), `mtk_png_core.ko` (PNG decode)

**Storage** — `mtk-sd.ko` (eMMC host controller), `cqhci.ko` (command queueing), `mmc_core.ko`, `pwrseq_emmc.ko`

**Security** — `optee.ko` (Trusted Execution Environment), `optee-rng.ko`, `tz_module.ko` (TrustZone), `sec.ko` (MASP security), `falcon/block.ko` (Falcon security block)

**Peripherals** — `xhci-mtk-hcd.ko` (USB host), `phy-mtk-tphy.ko` (USB PHY), `mtk_wdt.ko` (watchdog), `mtk-rng.ko` (hardware RNG), `mt6577_auxadc.ko` (ADC), `nvmem_mtk-efuse.ko` + `nvmem_mtk-devinfo.ko` (eFuse)

**Loadable modules** (`extra/`) — `wlan_drv_gen4m.ko` (2.8 MB, Gen4m WiFi), `wmt_drv.ko` (962 KB, Wireless Message Transport core), `wmt_chrdev_wifi.ko` (47 KB), `wmt_cdev_bt.ko` (33 KB, Bluetooth), `falcon.ko` (57 KB, Falcon security module)

### Memory map and I/O addresses (from rootfs, unverified on device)

| Address / Path | Function | Source |
|---|---|---|
| `10019000.i2c` | I2C controller (I2C-1) at `/sys/devices/platform/10019000.i2c/` | sysconfig touch scripts |
| `1000b000.pinctrl` | Pin controller at `/sys/devices/platform/1000b000.pinctrl/` | sysconfig touch scripts |
| `mt_gpio` | GPIO sysfs under pinctrl: `/sys/devices/platform/1000b000.pinctrl/mt_gpio` | upstart/touch |
| `proc/mtk_gpio/soc.pinctrl` | SOC GPIO pinctrl interface: pullsel 141/142 for touch ID release | upstart/touch |
| `zforce.0` | Neonode zForce touch at `/sys/devices/platform/zforce.0` | upstart/zforce |
| `mxc_wdt.0` | Watchdog reset at `/sys/devices/platform/mxc_wdt.0/wdog_rst` (Freescale legacy path) | upstart/functions |
| `mxc*uart*` | UART clock gate at `/sys/devices/platform/mxc*uart*/uart_clk_state` | upstart/console.conf |
| `falconblk` | Falcon security block at `/sys/devices/platform/falconblk/uevent` | upstart/modules.conf |
| `falcon_blk` | Falcon bus driver at `/sys/bus/platform/drivers/falcon_blk` | upstart/modules.conf |

The `10019000.i2c` and `1000b000.pinctrl` addresses are physical bus addresses matching the MediaTek MMIO layout for the MT8512 family. The DTS files from the GPL tarball are needed to confirm the complete address map including clock controller, interrupt controller (GIC), timer, and eMMC base addresses.

### Console UART

The console is `ttymxc0` (8250_mtk driver), 115200 baud, parsed from the `console=` kernel command line. The upstart `console.conf` script gates UART clocks via `/sys/devices/platform/mxc*uart*/uart_clk_state`. The zforce touch script references `/dev/ttymxc2` for Neonode firmware updates. The "mxc" naming is a Freescale i.MX legacy convention carried into the MediaTek 8250 driver's device paths.

### Display subsystem

| Component | Driver | Details |
|---|---|---|
| Framebuffer | `fb.ko` (built-in) | Core framebuffer, no DRM |
| Backlight | `fp996x_bl.ko` (built-in) | Fitipower FP996x LED driver |
| PWM | `pwm-mediatek.ko` (built-in) | Backlight dimming |
| Compositor | `mdp_drv_mt8512.ko` (built-in) | MediaTek MDP display pipeline |
| Userspace daemon | `/usr/bin/mdpd` | Manages display updates, started by upstart `mdpd.conf` |
| Waveform | HWTCON v2 + CFA | Hardware waveform control, Y8 and RGB32 formats |
| Resolution | 600×800 logical | Amazon's reported logical resolution; physical panel 1264×1680 or 1272×1696 per DTS |
| E Ink sensors | `eink_hall.ko`, `eink_accelerometer.ko` | Hall effect (sleep cover) and accelerometer |

The display driver (`fb.ko`, `fp996x_bl.ko`) is compiled into the kernel — there is no `video/` module directory. The MDP compositor handles frame buffer updates. No DRM/KMS stack is present. The `mdpd` daemon manages update scheduling and waveform selection.

### PMIC: Rohm BD71828

The Power Management IC is a **Rohm BD71828** at I2C-0 address **0x4b**, confirmed by multiple independent sources:

- `bd71828-regulator.ko` + `rohm-regulator.ko` — regulator drivers (built-in)
- `gpio-bd71828.ko` — PMIC GPIO expander (built-in)
- `leds-bd71828.ko` — PMIC LED driver (built-in)
- `bd71827-power.ko` — power supply driver (built-in)

Key registers from upstart scripts:
- Register **0x12**: touch power control
- `ship_mode` at `i2c-1/1-004b/ship_mode`: shipping mode entry

The BD71828 integrates regulators, GPIO, LED driver, and power management for the single-core A53 SoC.

### Touch controllers

The touch subsystem supports four controllers, auto-detected at boot via `board_id` substring:

| Board ID chars 4–6 | Controller | Driver | Bus | Notes |
|---|---|---|---|---|
| `BL6` | Goodix GT9xx | `gt9xx_ts` | I2C | Address 0x5d or 0x14 |
| `BL7` | Cypress CYTTSP5 | cyttsp5 upstart script | I2C | Requires `bma2x2` accelerometer |
| `BLX` | Perceptive Touch PT5 | `pt_i2c` + `pt_loader` | I2C-1 addr 0x24 | TT7010 silicon, V4 FW, panel P1 (ver 26) or P2 (ver 282) |
| (default) | GPIO probe | GPIO detect | GPIO | ID pin 414 (non-SOC) or 653 (SOC) |

The neonode **zForce** touch is loaded via a separate upstart script when `BOARD_TOUCH_LOAD_ZFORCE=1`. It uses `/dev/ttymxc2` for firmware updates via `ihbslupdater`.

### WiFi and Bluetooth: Gen4m WLAN + WMT stack

WiFi and Bluetooth share the MediaTek **WMT** (Wireless Message Transport) stack:

| Module | Size | Function |
|---|---|---|
| `wlan_drv_gen4m.ko` | 2.8 MB | Gen4m WiFi driver (loadable) |
| `wmt_drv.ko` | 962 KB | WMT core transport (loadable) |
| `wmt_chrdev_wifi.ko` | 47 KB | WiFi character device (loadable) |
| `wmt_cdev_bt.ko` | 33 KB | Bluetooth character device (loadable) |

Upstart control flow: `wifim.conf` loads the WMT driver via `wifim_START_CMD_wifi` (120-second hang timeout with reboot), `wifid.conf` starts the `wifid` daemon. Bluetooth uses `bsa_server` (1.6 MB binary). The interface is `wlan0`. WMT CLI commands: `wmt_cli wifi on/off`.

### CPU and clock tree

- **CPU**: Single Cortex-A53 core, confirmed by `/sys/devices/system/cpu/cpu0/cpufreq` with no cpu1 path
- **Governor**: `ondemand` (configured in `/etc/sysconfig/cpufreq`), with `conservative` and `powersave` available
- **Frequency scaling**: `mediatek-cpufreq.ko` (built-in)
- **Clock tree**: MT8512-compatible (`clk-chk-mt8512.ko`), with frequency hopping (`fhctl.ko`) for EMI mitigation
- **eFuse**: `nvmem_mtk-efuse.ko` — anti-rollback version fuses, device identity

### Security components

| Component | Type | Notes |
|---|---|---|
| OP-TEE | Built-in (`optee.ko`) | Trusted Execution Environment, `tee-supplicant` upstart service |
| Falcon | Built-in (`falcon/block.ko`) + loadable (`extra/falcon.ko`) | Amazon security block, DHAv2-optee, TEE_KEYSTORE=true |
| MASP | Built-in (`sec.ko`) | MediaTek security processor |
| TrustZone | Built-in (`tz_module.ko`) | ARM TrustZone interface |
| Verified boot | Preloader + U-Boot | RSA signature chain, anti-rollback via eFuse |

### Filesystem layout

The [saved Linux partition inventory](#observed-ao5-partition-map) identifies the user store as p10, labeled `userdata`. The local report records ext4 on a loop device and a separate FUSE mount at `/mnt/us`. The [emulator book card](../qemu/storage.md) uses a different FAT32 layout. The separate [ext4 rehearsal](user-store.md#why-an-mtp-upload-is-insufficient) tests both a minimal volume and the feature set requested by the older 5.20.3 Amaro firmware. The archived configuration binds the `edata` subdirectory to `/mnt/base-us`. The installed firmware's directory policy remains unverified.

Squashfs loopback mounts (`/etc/loopbacktab`, starting at `/dev/loop/2`): X11/xkb, Java fonts, kdb.src, locale, keyboard, TTS, Chromium (108 MB at `/usr/bin/chromium.sqsh`).

### Init system

The device uses **Upstart** (not systemd). `/sbin/init` is a regular file (not a directory). The `/etc/upstart/` directory contains 119+ job configuration files. The `functions` library provides helpers for module loading, logging, display output (`eips`), and reboot-on-hang watchdog monitoring. Boot sequence: system → filesystems → system_cramfs_loopbacks → lab126 → framework → GUI.

### GPL source tarball

`Kindle_src_5.20.3_4977900081.tar.gz` (436 MB, SHA-256 `878b9ab66d49fcf0bdc3a92bf59ac9ac118ad33049c5b1de57ec1fd677a20bd82`) contains Linux 5.15, U-Boot, and toolchain instructions. The DTS files (`mt8110.dtsi`, `mt8110-bellatrix-7.dts`, `sangria.dtsi`) are needed to extract the complete memory map, interrupt routing, and clock tree for the QEMU machine model. Download in progress as of this writing.

### Platform identity from sysconfig

`/etc/sysconfig/platform_variables` and `/etc/sysconfig/board_variables` provide confirmed hardware configuration flags:

| Variable | Value | Meaning |
|---|---|---|
| `DEVICE_DRIVER` | `mtk` | MediaTek display driver |
| `DEVICE_ROTATE` | `UR` | Upward Right (portrait) |
| `WIFID_COLLECT_MT8110_INFO` | `true` | Explicit MT8110 SoC identification |
| `WIFID_DRIVER` | `ath6kl` | WiFi daemon compatibility layer (Gen4m WLAN presents ath6kl interface) |
| `BOARD_ID_PRODUCT` | `0x0324` | Amazon product ID for this board revision |
| `BOARD_DHA_VERSION` | `DHAv2-optee` | DHA security backed by OP-TEE |
| `BOARD_MODULES_CONF_MODPROBE_FALCON` | `1` | Falcon security block loaded at boot |
| `BOARD_LASTK_USE_PSTORE` | `1` | Last kernel log via pstore/ramoops |
| `BOARD_TOUCH_CHECK_VID` | `1` | Auto-detect touch by board_id version |
| `BOARD_AUTO_FW_UPDATE` | `1` | Auto-update touch firmware |
| `BOARD_LOAD_PT5_MODULE` | `1` | PT5 touch enabled |
| `BOARD_LOAD_FTS_MODULE` | `1` | FocalTech FTS touch enabled (alternate) |
| `BOARD_FILE_VER` | `002F` | Board file version |
| `BOARD_PT5_GET_FILE_VER` | `V4` | PT5 firmware version |
| `ACCELEROMETER` | `true` | Hardware accelerometer present |
| `TEE_KEYSTORE` | `true` | OP-TEE keystore enabled |
| `TMP_SIZE` | `64M` | tmpfs size for /tmp |

### Additional sensors

| Sensor | Driver | Bus | Found in |
|---|---|---|---|
| TI OPT3001 | `opt3001.ko` (31 KB loadable) | I2C | Ambient light sensor for auto-brightness |
| ST LIS2DU12 | `st_lis2du12_i2c.ko` (loadable) | I2C | 3-axis accelerometer for orientation/gesture |
| FocalTech FTS | `fts` module (BOARD_LOAD_FTS_MODULE=1) | I2C | Alternate touch controller |

The `eink_hall.ko` (Hall effect sensor) and `eink_accelerometer.ko` are built-in for sleep/wake cover detection and device orientation. The `frontlight.ko` built-in driver manages the frontlight (separate from `fp996x_bl.ko` backlight). Thermal management uses a virtual sensor framework with throttling via backlight dimming, battery charging current (BCCC), and wireless power (WPC).

### Observed AO5 partition map

The [partition inventory](../qemu/ao5-emmc.csv) gives Linux sector boundaries. The table uses the partition names and mount paths from the saved metadata report. A dash means no mount is listed here. The packaged diagnostic configuration refers to `/diagsfs.img`. The captured mount table does not establish a separate diagnostics partition.

| Device on mmcblk0 | Linux label | Recorded mount or mapping |
|---|---|---|
| p1 | `kernel` | — |
| p2 | `wfm` | — |
| p3 | `reserved0` | — |
| p4 | `reserved1` | — |
| p5 | `persist` | `/pdata` |
| p6 | `miscdata` | — |
| p7 | `snapshot` | — |
| p8 | `system` | Backs `dm-0` (`vroot`) |
| p9 | `cache` | `/var/base-local` and `/var/local` |
| p10 | `userdata` | `/mnt/userstore` and `/mnt/base-us` via `/dev/loop/0` |

An on-device read-only probe confirmed that `dm-0` (`vroot`) is the only device-mapper device and maps p8 alone; p1 (`kernel`/`boot.img`) is not behind dm-verity. See [dm-verity coverage](verity-coverage.md).

The saved kernel log explicitly sets up loop0 on p10 with an **8,192-byte offset**. Two capacity transitions each show a drop from 23,879,647 to 23,879,631 sectors. At 512 bytes per sector, that difference independently accounts for all 16 skipped sectors. The loop spans sectors 6,897,680 through 30,777,310 inclusive. Treat the preceding 8 KiB as unknown data.

The kernel reports ext4 in ordered data mode on loop0. The separate `/mnt/us` mount uses `fuse.fsp` with `rw,nosuid,nodev,noexec`. The [offline mount check](../stock/arm32/user_mount.py) compares both records. The logs leave the on-disk partition table format, filesystem block size, ext4 features and superblock unverified. See the [backup evidence](user-area.md) for the limits of the proposed GPT model.

### Open questions for the GPL DTS

1. Clock controller base address and clock tree structure
2. GIC (Generic Interrupt Controller) base address and interrupt routing
3. Timer base address (ARM arch timer vs. MediaTek GPT)
4. eMMC controller base address
5. UART base addresses for ttymxc0, ttymxc2
6. I2C controller base addresses (confirming 10019000)
7. Complete pin mux configuration
8. DDR memory map (1 GiB physical, but reserved regions unknown)
9. Falcon/TEE reserved memory regions
