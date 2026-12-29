# PW7 AO5 kernel reproduction, 2026-12-29

**Status.** The baseline and kernel A have been rebuilt locally, verified and
exercised in full-machine QEMU. The owner device reports 5.20.3.0.2 build
5005950001; the candidate GPL release is 5.20.3.0.1 build 4996000002. Exact
5005950001 source and the vendor `arm-zeusdistro` toolchain are unavailable, so
a byte-identical match to the archived stock or dev image is not expected.
Neither archived image is a local rebuild. No device was accessed.

Kernel A is the rebuilt stock configuration plus `CONFIG_KEXEC=y` (4-line,
56-byte config delta) and a KEXEC-only build fix around MediaTek
`crash_setup_regs`. Production p1 uses ARM XZ-compressed kernel A and a rebuilt
XZ wrapper around the stock Image (config delta vs kernel A: `KERNEL_LZO y->n`,
`KERNEL_XZ n->y`); the earlier LZO and gzip/`manager.cpio.gz` artifacts are
preserved in `target/gpl-repro/kernel-a/`, `target/gpl-virt/bootmgr-prod-lzo/`
and `target/gpl-virt/bootmgr-prod-pre-marker/`. The build results and remaining
limits follow.

## Inputs and measurements

Run from InkLab. Private outputs live in `target/gpl-repro/`. Original kernel
files and config live in `/tmp/inklab-fit/`. Hashes are SHA-256.

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| Kindle_src_5.20.3.0.1_4996000002.tar.gz | 435986588 | 412de40452461773ca029c96df1e27618d8e2706066c2702181b8d0fcab94da1 |
| gplrelease/linux-5.15.tar.gz | 218292118 | 46bfb8b1ceae10bbb4749403eb70b529caa04f192cf1745b76b94c6dfca2478b |
| config.full, also both embedded configs | 157792 | f38dbf183d6e1641d746127fbc50ae5e06a19b4c5012b9afe6c4f0a9da76bf1c |
| kernel-stock.bin | 7801896 | 3592973816972875a89501211925dc3379924384422471a89beca48efc42eafb |
| kernel-dev.bin | 7801896 | 71260c63882d8da79cd44afcebaafe654b675a017768c4a6d386b897cc2dc433 |
| stock LZO stream | 7784294 | 18112afda26d333aaaad998c2bfb1b877e23dd1ec736838c75b26172185474d5 |
| dev LZO stream | 7784293 | 6c79b32f20ab22ee394551e4feaf88c305759b373dc2ca8b8438526493ca5727 |
| stock decompressed Image | 20351356 | 32f5c355c3b266c345c1c9873adb6d69c498d4fbeb8f854b722945438fb48736 |
| dev decompressed Image, identical to kernel-image.bin | 20351356 | 602383217aaded436fbdbc9cf78ffeea2a95c8f4eff31397a8e38df412118ff4 |

Both source and config match the current pins in `linux/virt/prepare.py`.
The older reported source hash
`0bfa1a0c0c2529f4b77513dae432b23cbc1f3724c14aa957cf673dea6b8f15dd`
differs. The inner archive contains both xt_HL.c and xt_hl.c.

The zImages differ at 183,290 byte positions. Each LZO stream starts at byte
17,544 and includes its four-byte end marker, excluding the following Image
size. The earlier magic at 17,008 belongs to the decompressor. The raw Images
differ at 58 positions from offset 12,550,575 through 17,852,864. Differences
extend beyond the banner. Both banners start with

```text
Linux version 5.15.41-lab126 (oe-user@oe-host) (arm-zeusdistro-linux-gnueabi-gcc (GCC) 11.3.0, GNU ld (GNU Binutils) 2.38.20220708) #1 SMP PREEMPT
```

Stock ends with `Fri Nov 27 14:34:48 UTC 2026` and dev with
`Fri Dec 18 04:40:13 UTC 2026`. The config records GCC 110300 and AS/LD
20244508. LZO, WERROR, MODVERSIONS, DEBUG_INFO and MACH_MT8512 are enabled.
KEXEC and ARM_LPAE are disabled. LOCALVERSION is -lab126.

## Local rebuild results

The successful builds ran offline in a locally provisioned Ubuntu image with
genuine GCC 11.3.0 as `arm-linux-gnueabihf-gcc`, cross binutils, Python 3,
flex, bison, bc, libssl-dev, libelf-dev, kmod, cpio, perl and lzop. The earlier
sandbox denial of `/var/run/docker.sock` was resolved by using that local image
with `--pull=never --network=none`. The build script is `target/gpl-repro/build.sh`
with modes `baseline`, `kernel-a` and `p1-xz`; it pins the input hashes, checks
the generated config deltas, and records `build.sha256` beside each output.
`p1-xz` (offline `inklab-kernel-gcc113:jammy` image) builds kernel A with XZ,
saves its artifacts, then relinks only the ARM compressed wrapper around the
stock Image with `KBSS_SZ=0x110478`; an optional `SEED_OUT_TAR` reuses a prior
`out.tar` while still checking the resulting hashes.

Build environment: `KBUILD_BUILD_TIMESTAMP='Fri Dec 18 04:40:13 UTC 2026'`,
`KBUILD_BUILD_USER=oe-user`, `KBUILD_BUILD_HOST=oe-host`,
`KBUILD_BUILD_VERSION=1`, `ARCH=arm`, `CROSS_COMPILE=arm-linux-gnueabihf-`.

### Baseline build (dev timestamp)

`target/gpl-repro/out.tar` — 1,403,258,880 bytes, SHA-256
`11231899d97a98bcc852155369aad1bb91f3d50caaf3ef1881de4696f645524b`.
It contains `out/vmlinux`, `out/System.map`, `out/Module.symvers`, `out/.config`,
`out/arch/arm/boot/Image` and `out/arch/arm/boot/zImage`; `dtbs` and `modules`
built successfully. Baseline artifacts:

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| config.generated | 157624 | 5cbe5feb3980218dd34f772c92ea226fc397aafb48bfdd4d92f37ec0e790d447 |
| config.delta | 392 | 76b8a0cd80c1541de88b5e26abc576c31af8b689bd28a7b0f3db4d77122ffeb9 |
| toolchain.txt | 963 | 797575964c240eda9e5739a00bd1ca5fc66d78f2cae5fb8c837177e39e761c45 |
| banner.txt | 194 | 6e13b1c09cabbe0555d6cb8e0f0c07e9b99753bad9399b04fb3a213e41e9d244 |

The 12-line baseline config delta is expected for this public tree and local
toolchain:

```text
-BATTERY_INFO y
-LEDS_AMZN_BL n
-LEDS_AW997x3 n
-POGO_PIN_DOCK_V1 y
-POGO_PIN_DOCK_V2 y
-THERMAL_UNSUPPORT_THROTTLE_CONTROL n
-TOUCHSCREEN_GOODIX_BRL n
 AS_VERSION 20244508 -> 23800
 CC_VERSION_TEXT "arm-zeusdistro-linux-gnueabi-gcc (GCC) 11.3.0" -> "arm-linux-gnueabihf-gcc.br_real (Buildroot 2021.11-4428-g6b6741b) 11.3.0"
 LD_VERSION 20244508 -> 23800
+CC_CAN_LINK y
+CC_CAN_LINK_STATIC y
```

Three stock-`y` symbols (`BATTERY_INFO`, `POGO_PIN_DOCK_V1`, `POGO_PIN_DOCK_V2`)
have no definitions in the public source, so `olddefconfig` drops them. Four
dropped symbols were already disabled in the stock config. The toolchain
metadata changes and `CC_CAN_LINK*` probes are build-environment differences.

### Kernel A build (historical LZO artifact)

Kernel A starts from the baseline config, enables `KEXEC` and rebuilds `zImage`
only (the boot manager needs no new modules or DTBs). It applies
`target/gpl-repro/kernel-a/mrdump.patch` (436 bytes, SHA-256
`720995f97049a42e653c718156254cb7ffeea9cff9546ae3341eb78ca9571178`): a
`#ifndef CONFIG_KEXEC` guard around the stock ARM `crash_setup_regs` block in
`drivers/misc/mediatek/aee/mrdump/mrdump_private.h`, because enabling KEXEC
makes `asm/kexec.h` supply that function and the unguarded copy fails with a
redefinition error (recorded in `kernel-a-pass1.failed-mrdump.log`). With the
guard, the full build log ends `EXIT=0` (`kernel-a-pass2.log`).

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| zImage | 7790824 | afc00b29930aa122aa7ee15dcbc905bc120ac3a7c9a8dd21a2144881328d0921 |
| config.generated, also embedded config | 157673 | 448f876ab5eff8822293ef143b54227ab5d24cc2f19d5275a64c87dc4c4a80d2 |
| config.delta (vs baseline) | 56 | 2f5c1ae19f812fb05ec9f73d3158188fe9659fb24db70f20d5d73317aec20ee2 |
| baseline.delta (full vs stock config) | 392 | 76b8a0cd80c1541de88b5e26abc576c31af8b689bd28a7b0f3db4d77122ffeb9 |
| toolchain.txt | 963 | 797575964c240eda9e5739a00bd1ca5fc66d78f2cae5fb8c837177e39e761c45 |
| banner.txt | 194 | 6e13b1c09cabbe0555d6cb8e0f0c07e9b99753bad9399b04fb3a213e41e9d244 |
| mrdump.patch | 436 | 720995f97049a42e653c718156254cb7ffeea9cff9546ae3341eb78ca9571178 |

The final kernel A config delta is only the KEXEC change and its auto-selected
dependencies:

```text
 KEXEC n -> y
+ATAGS_PROC y
+CRASH_CORE y
+KEXEC_CORE y
```

Kernel banner:

```text
Linux version 5.15.41-lab126 (oe-user@oe-host) (arm-linux-gnueabihf-gcc.br_real (Buildroot 2021.11-4428-g6b6741b) 11.3.0, GNU ld (GNU Binutils) 2.38) #1 SMP PREEMPT Fri Dec 18 04:40:13 UTC 2026
```

The embedded IKCFG config in the LZO-decompressed Image is byte-identical to
`config.generated` (157,673 bytes, SHA-256 `448f876a...`).

### Kernel A image measurements vs archived kernels

The zImage is 7,790,824 bytes (stock/dev are 7,801,896). Its LZO stream starts
at the same offset 17,544 and is 7,773,222 bytes, SHA-256
`4cca55d482289bb18fca461206a151607d0a86f136d77299cf9b57f78a2ceba8`. The
decompressed ARM Image is 20,348,540 bytes, SHA-256
`b1f6bc90b3880dc312b247e56826bba28eba1c755f8bcaba62e925a131334996`
(stock/dev decompress to 20,351,356 bytes, 2,816 bytes larger; the difference is
spread across code/data and includes the missing vendor drivers).

Printable-run counts (case-insensitive substring matches, repeats included,
categories overlap):

| Pattern | Kernel A | stock | dev |
|---|---:|---:|---:|
| battery_info | 3 | 14 | 14 |
| pogo | 0 | 113 | 113 |
| dock | 13 | 58 | 58 |
| charger | 55 | 55 | 55 |
| gauge | 6 | 6 | 6 |
| backlight | 51 | 51 | 51 |
| thermal | 661 | 663 | 663 |
| goodix, aw997, amzn_bl or throttle_control | 0 | 0 | 0 |
| kexec (case-insensitive) | 14 | 2 | 2 |
| crash_setup_regs | 0 | 0 | 0 |

Kernel A therefore carries the KEXEC strings/code and lacks the vendor
`battery_info` and `pogo` driver text that the archived kernels contain. This
is expected from the 12-line baseline config delta and does not by itself show
a runtime fault; it is why full stock OS on the rebuilt kernel is held (see
[kernel-parity-investigation.md](kernel-parity-investigation.md)). The Part A
manager initramfs does not run battery, charger or dock jobs and hands off to
the stock kernel, so its direct dependency on those drivers is low; storage,
kexec and power stability during the short manager session still require
device-side validation.

### Kernel A and stock wrapper XZ rebuild (production)

`target/gpl-repro/build.sh p1-xz` is the production build mode (offline
`inklab-kernel-gcc113:jammy` image). It builds kernel A with `KERNEL_XZ=y`
instead of `KERNEL_LZO=y`, verifies the 4-line/56-byte KEXEC delta is unchanged
relative to baseline, and saves the kernel A artifacts before relinking only
the ARM compressed wrapper around the pinned stock Image
(`/tmp/inklab-fit/kernel-image.bin`). The wrapper relink uses the guarded
`stock-wrapper` Makefile target with `KBSS_SZ=0x110478` and writes `zImage`,
`piggy_data` and `compressed-vmlinux` into `target/gpl-repro/stock-xz/`. An
optional `SEED_OUT_TAR` reuses a previous `out.tar`. A seeded end-to-end
`build.sh p1-xz` rerun (`SEED_OUT_TAR=/work/out.tar`, `p1-xz-seeded.log`)
passed with the integrated wrapper relink and reproduced the pinned kernel A
XZ `zImage`/`Image` (`b91b014d...`/`7abee106...`) and stock wrapper
`zImage`/`piggy_data`/`compressed-vmlinux`
(`2840b3c8...`/`b1662145...`/`696783e2...`); `diff -rq` against the saved
backup showed only the added kernel A `Image`, `compressed-vmlinux`,
`piggy_data` and refreshed `build.sha256`. A full clean-from-scratch rerun was
not repeated; the separate kernel A XZ and stock wrapper builds were verified
earlier.

Relative to the LZO kernel A config, the XZ config delta is 2 lines / 37 bytes
(`config-vs-kernel-a.delta`, SHA-256
`ddba7666ba400f5473ba2b04a5c97519baed5ed64add33a5177bce314086a5dc`):

```text
 KERNEL_LZO y -> n
 KERNEL_XZ n -> y
```

Kernel A (XZ) and the stock XZ wrapper carry the same generated config
(157,673 bytes, SHA-256
`ffa2bbdb75fe82ebf58f587225df9cd0abd42cae310de2a1e0962af7f4f795ed`,
`CONFIG_RD_XZ=y` and `CONFIG_RD_GZIP=y`). The kernel A config delta vs baseline
remains 56 bytes (`2f5c1ae1...`); its banner is unchanged from the LZO build.

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| target/gpl-repro/kernel-a-xz/zImage | 4978720 | b91b014d936b6acdb0af77807107ccc3748b9f7624ed5c978c4dbaf9df67357e |
| target/gpl-repro/kernel-a-xz/config-vs-kernel-a.delta | 37 | ddba7666ba400f5473ba2b04a5c97519baed5ed64add33a5177bce314086a5dc |
| target/gpl-repro/stock-xz/zImage | 4984144 | 2840b3c8ec7fd1464f1b8ac85743db10a7fb95eee8236583e05e3dd53835a5a9 |
| target/gpl-repro/stock-xz/piggy_data | 4958160 | b16621458d995d5e00c740755c93c5fc1d9e3854e28ba74df99ab67fca3fd632 |
| target/gpl-repro/stock-xz/compressed-vmlinux | 5177580 | 696783e2f3710bd36b88619cc96b834af2906c65dc050d09e0552c11494bef1d |

Both zImages are ARM XZ kernels: magic `18286f01` at offset 36 (SHA-256
`9fc5bf3c...`), XZ stream (header `fd377a585a00`) starting at offset 25,924,
with a 4-byte little-endian uncompressed-size trailer after the stream and 60
post-trailer bytes. Kernel A XZ decodes to a 20,348,540-byte Image (SHA-256
`7abee1067d6405c254a31a9d5fcf86445463a5e955b61bea6552a725013f902e`,
same size as but not byte-identical to the LZO kernel A Image
`b1f6bc90...`), stream ends at 4,978,656 with trailer
20,348,540 and post-trailer SHA-256 `4163eb07...`. The stock XZ wrapper decodes
to a 20,351,356-byte Image (SHA-256
`602383217aaded436fbdbc9cf78ffeea2a95c8f4eff31397a8e38df412118ff4`, byte
identical to the pinned stock Image), stream ends at 4,984,080 with trailer
20,351,356 and post-trailer SHA-256 `94928f53...`. The zImage's own
decompressor stub handles the XZ stream, so it remains bootable under stock
U-Boot; the FIT nodes still carry raw zImage/initrd bytes with compression
`none`.

### Boot-manager initramfs and FIT artifacts

`linux/virt/build_manager_initramfs.py` emits deterministic newc archives with
a stdlib `write_newc()` writer (zeroed mtime fields including the trailer,
strict 4-byte padding and a 512-byte-padded trailer) instead of external
`gen_init_cpio`, then compresses with XZ (`crc32` check, 1 MiB dictionary,
preset 9e, no BCJ); `normalize_newc_mtimes()` remains as the strict validator.
The production manager initramfs is XZ; `manager-store-init` (25,029 bytes,
SHA-256 `267e2129...`) carries the marker
`INKLAB_BOOT_MANAGER_START:p1-kexec-boot-manager` into the next kernel command
line as `inklab.bootmgr.marker=...`, strips inherited
`bootmgr.role`/`inklab.bootmgr.marker` tokens, and appends
`bootmgr.role=target` last only for target boots. The marker was renamed from
`INKLAB_BOOTMGR_START` because the full-machine `parse_events()` scans all
serial lines for uppercase `BOOTMGR_`; the new token avoids spurious
marker-derived events in the `Kernel command line:` printk while still being
detected by the kit's capture scans. The manager validates the exact device
pair, 8192-byte store prefix and store capacity before attaching; after rw
journal replay it re-reads both decision records and compares bounded digests,
falling back to stock without mutating changed or unreadable records.
`target-store-init` (11,022 bytes, SHA-256 `c764356f...`) is the target fixture
init with the same layout validation; `safe_parent()` rejects symlinks and
non-directories in existing parent components but treats missing components as
absent, so writes fail when the parent directory is missing. The manager
`bootmgr.conf` has exactly 15 keys (`STORE_DEV=/dev/mmcblk0p10`,
`STORE_OFFSET=8192`, `STORE_MOUNT=/mnt/userstore`, `LIMIT=3`,
`STATE_FILE`, `REQUEST_FILE`, `TARGET_CONFIG`, `P1_DEV=/dev/mmcblk0p1`,
`P1_BYTES=13631488`, `STOCK_KERNEL_OFFSET=6590464`,
`STOCK_KERNEL_SIZE=4984144`, `STOCK_KERNEL_SHA256=2840b3c8...`,
`STOCK_INITRD_OFFSET=11575296`, `STOCK_INITRD_SIZE=1773640`,
`STOCK_INITRD_SHA256=31938389...`). It rejects old path keys, invalid,
misaligned, overlapping or out-of-bounds values and `P1_DEV == STORE_DEV`.

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| target/gpl-virt/bootmgr-prod/manager.cpio.xz | 1532216 | 8965a7c79d1adaf7b179b4d93bd4232e5d62ffd24ed473814a4172612e1c206c |
| target/gpl-virt/bootmgr-prod/bootmgr.conf | 491 | 6f076fbe6ae6e637a0a1d73ce92de4aef8e836865ebf630fce8975c4b02bc1f2 |
| target/gpl-virt/bootmgr-prod/manager.list | 875 | 0d5b174f84a3823c7aab04051a3459c52abf0898bf1aded31ad004f64aa470b2 |

The raw newc manager archive is 2,631,168 bytes, SHA-256
`8f240b0fdf8df516a1eda7ba51edd94b08e9fda83203bd7da0407a3d2697b861`; strict
XZ decode returns it with zero unused bytes. The production p1 FIT was built
with kernel A XZ and that manager initramfs:

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| target/gpl-virt/bootmgr-prod/bootmgr.itb | 6589699 | 5faf7cdee9ed148d80bb41801e6ef18e289ee55e112d646f508c16a22cfa0374 |
| bootmgr.itb.hashed-nodes | 177 | b72ff2b0b0be177e9c9d52c6155f158956e2e23e44d497a6def959fba83a1c57 |
| bootmgr-fit.sha256 sidecar | 301 | (records FIT, kernel, ramdisk and stock-fit hashes) |
| target/gpl-virt/bootmgr-prod/p1-bootmgr.img | 13631488 | a45242316eeb8fb7cb58e15034aa60079e93ea3142d24f6c3c828f4d11dc90e1 |
| p1-bootmgr.img.sha256 | 81 | (records the p1 image hash; verified OK) |

`bootmgr-fit.sha256` records kernel `b91b014d...`, ramdisk `8965a7c7...` and
stock-fit `e7a242494d6fb271037b98e64bce287a410e279844ef1e01abd9a55c9255bccb`.
`linux/virt/bootmgr_fit_verify.py` verifies the FIT and p1 image and returns
rc=0 with those kernel/ramdisk hashes (the pinned stock FIT itself is not
accepted by `verify_fit`; `stock_payloads()` yields its kernel `71260c63...`
and ramdisk `e483de78...`). The p1 image is a self-contained layout: the FIT
at offset 0, then 4096-aligned payload slices — the stock XZ zImage at
`STOCK_KERNEL_OFFSET=6,590,464` (4,984,144 bytes) and the stock initrd XZ at
`STOCK_INITRD_OFFSET=11,575,296` (1,773,640 bytes, SHA-256
`31938389eb4d4bd06b657676f98e33369a80799496e8529d8c15a39b148a694a`
pinned as the deterministic XZ of `/tmp/inklab-fit/rd-dev.cpio`, raw 2,778,624
bytes SHA-256 `e483de78...`), followed by 282,552 bytes of zero slack.
`build_p1_image.py` converges the tail offsets monotonically, checks the
sidecar hash and writes the exact 13,631,488-byte image. The earlier LZO/gzip
production artifacts are archived in `target/gpl-virt/bootmgr-prod-lzo/`
(`manager.cpio.gz` 1,790,746 `3d5727cc...`, `bootmgr.itb` 9,660,335
`6b810713...`, `p1-bootmgr.img` `d5705b2a...`) and
`target/gpl-virt/bootmgr-prod-pre-marker/` (`bootmgr.itb` 9,660,143,
`manager.cpio.gz` 1,790,554, p1 `7602bfc4...`); both are superseded.

The locked selftest FIT uses the same kernel A XZ and a locked wrapper ramdisk
(built with the same newc/XZ normalization, `build_locked_fixture.py`):

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| selftest-locked.itb | 6589423 | 4ff9c0b6a86c4deb4b6af59a8c95d685f1bf0ac0116182d2907a97ea4d332269 |
| wrapper.cpio | 2631680 | 01f6669ea2f39d55bed90508ad8b8dc36a9bd53fe91811f3c6d18ecde6bb8a01 |
| wrapper.cpio.xz | 1531940 | 55f8d31b96b2ec6c1c9f087396d89f1644803007044469b2dedfe2bfce89614d |
| wrapper.init (wrapper-init) | 121 | d324ffd365f8632171b2957cb9b07af0d6258c8c8f442ed0fa64ae7f3d061b21 |
| wrapper.list | 958 | 89ba2675f0693927b9dc241e757eb5672fca0c1e12845bfbf03eef5d39473e08 |

`bootmgr_fit_verify.py --locked-wrapper` accepts it (rc=0, expected kernel
`b91b014d...`/ramdisk `55f8d31b...`); `SHA256SUMS` in
`target/gpl-virt/bootmgr-prod/selftest-locked/` matches the rebuilt files. The
locked FIT is 1,041 bytes below `off_k=6,590,464`, so the full-machine harness
reuses the same shared tail layout as production when building the locked p1
image. Historical locked gzip artifacts remain in
`target/gpl-virt/bootmgr-prod-lzo/` and
`target/gpl-virt/bootmgr-prod-pre-marker/`.

### Full-machine QEMU verification

`python3 linux/virt/bootmgr_fullmachine_test.py --keep` passes **8/8
scenarios** against the rebuilt XZ kernel A FITs, with artifacts in
`target/gpl-virt/bootmgr-fullmachine-test/run-go4rl0nc` (808 KB with
`SHA256SUMS`). The harness verifies the p1 image and both input FITs
(`verify_fit`) before QEMU and checks events, fault injection, state/request
files, temporary files, immutable partitions and FIT kernel/ramdisk hashes per
run. It covers the unlocked and locked profiles: default stock boot, target
success (including target-success state reset), target failure then safe mode,
invalid target fallback, invalid request consumption, invalid stock fatal,
locked default stock and locked target success. Recorded FIT hashes in the run
are `5faf7cde...` (unlocked) and `4ff9c0b6...` (locked); serial logs show the
marker propagated to the next command line, target role appended last, and no
spurious marker-derived events. The earlier passing run `run-_iu_nzfn` (and
older `run-2ujcla6n`) are preserved alongside it. The store/manager suite
`python3 linux/virt/bootmgr_store_test.py` passes **25/25** (latest
`target/gpl-virt/bootmgr-store-test/run-yyg0k1u2`, ~1.9 GB), including
invalid mount and payload-alias rejection plus p1 layout validation.

These are local QEMU results, not physical-device proof. The p1 device was not
written or accessed.

## Verification commands

```sh
mkdir -p target/gpl-repro
cd target/gpl-repro
b=../source-bundles/Kindle_src_5.20.3.0.1_4996000002.tar.gz
shasum -a 256 "$b" /tmp/inklab-fit/config.full /tmp/inklab-fit/kernel-*.bin
tar -tzf "$b" > bundle.list
tar -xOf "$b" gplrelease/linux-5.15.tar.gz > linux-5.15.tar.gz
cp /tmp/inklab-fit/config.full .
shasum -a 256 linux-5.15.tar.gz config.full
python3 compare.py > comparison.txt
```

The private comparison script used Python and lzop. For independent replay
from this directory its contents follow.

```python
from pathlib import Path
import hashlib,subprocess
base=Path('/tmp/inklab-fit')
def describe(name,d):
 print(name,len(d),hashlib.sha256(d).hexdigest())
def diff(a,b):
 assert len(a)==len(b)
 offsets=[i for i,(x,y) in enumerate(zip(a,b)) if x!=y]
 print(len(offsets),offsets[:5],offsets[-5:])
pairs=[]
for k in ['stock','dev']:
 d=(base/f'kernel-{k}.bin').read_bytes()
 start=17544
 assert d[start:start+9]==b'\x89LZO\0\r\n\x1a\n'
 p=start+38
 while int.from_bytes(d[p:p+4],'big'):
  n=int.from_bytes(d[p+4:p+8],'big')
  assert 0<n<=262144
  p+=12+n
 p+=4
 lzo=d[start:p]
 describe(k,lzo)
 raw=subprocess.run(['lzop','-dc'],input=lzo,stdout=subprocess.PIPE,check=True).stdout
 describe(k,raw)
 print(raw.split(b'Linux version ')[1].split(b'\n')[0])
 print(p,d[p:p+12].hex(),raw==(base/'kernel-image.bin').read_bytes())
 import gzip
 config=gzip.decompress(raw.split(b"IKCFG_ST",1)[1].split(b"IKCFG_ED",1)[0])
 describe("config",config)
 pairs.append((d,lzo,raw))
for i in (0,2): diff(pairs[0][i],pairs[1][i])
```

The earlier failed Docker attempt (`docker run` denied
`/var/run/docker.sock`) is preserved in `build.log`; the successful runs use
the same script with a preprovisioned local image:

```sh
cd target/gpl-repro
BUILD_IMAGE=inklab-kernel-gcc113:jammy sh build.sh baseline > baseline-pass3.log 2>&1
BUILD_IMAGE=inklab-kernel-gcc113:jammy sh build.sh kernel-a > kernel-a-pass2.log 2>&1
# Production XZ build; optional SEED_OUT_TAR=/work/out.tar reuses a prior build.
BUILD_IMAGE=inklab-kernel-gcc113:jammy sh build.sh p1-xz > kernel-a-xz.log 2>&1
```

After `p1-xz`, rebuild the manager/FIT/p1 image and verify:

```sh
python3 linux/virt/build_manager_initramfs.py
python3 linux/virt/build_bootmgr_fit.py
python3 linux/virt/build_p1_image.py
python3 linux/virt/build_locked_fixture.py
python3 linux/virt/bootmgr_fit_verify.py \
  target/gpl-virt/bootmgr-prod/bootmgr.itb \
  --expected-kernel-sha256 b91b014d936b6acdb0af77807107ccc3748b9f7624ed5c978c4dbaf9df67357e \
  --expected-ramdisk-sha256 8965a7c79d1adaf7b179b4d93bd4232e5d62ffd24ed473814a4172612e1c206c
python3 linux/virt/bootmgr_fit_verify.py --p1-image \
  target/gpl-virt/bootmgr-prod/p1-bootmgr.img
python3 linux/virt/bootmgr_fit_verify.py --locked-wrapper \
  target/gpl-virt/bootmgr-prod/selftest-locked/selftest-locked.itb \
  --expected-kernel-sha256 b91b014d936b6acdb0af77807107ccc3748b9f7624ed5c978c4dbaf9df67357e \
  --expected-ramdisk-sha256 55f8d31b96b2ec6c1c9f087396d89f1644803007044469b2dedfe2bfce89614d
```

## Board comparison and remaining checks

Standalone preprocessing with Homebrew cpp-14 and DTC 1.7.2 failed for both
Bellatrix V3 candidates. Each preprocessed tree deletes &hwtcon before the
DTS references it at line 223. See `dt/*.pp` and `dt/*.log`. This is a
standalone diagnostic; kernel A keeps the stock DTB/boot path and QEMU uses
the stock DTB.

```sh
mkdir -p dt
cd dt
tar -xzf ../linux-5.15.tar.gz arch/arm/boot/dts include/dt-bindings
sh dt.sh
sed 's/v3\*/v3/' dt.sh | sh
```

The second invocation selects the non-226 candidate after the first stopped.
The private dt.sh contains

```sh
set -eu
for source in arch/arm/boot/dts/mediatek/mt8113-bellatrix-v3*.dts; do
 name=$(basename "$source" .dts)
 cpp-14 -nostdinc -Iinclude -Iarch/arm/boot/dts -undef -D__DTS__ -x assembler-with-cpp "$source" > "$name.pp"
 dtc -I dts -O dtb -o "$name.dtb" "$name.pp" 2>"$name.log"
 fdtget "$name.dtb" / model
 fdtget -tx "$name.dtb" /memory@40000000 reg
done
```

The base V3 DTS declares a platform board with 512 MiB. The
[live AO5 observations](../qemu/ao5-hardware.md) report MT8113 Bellatrix
device for AO5, 1 GiB and an 86,144-byte FDT. Neither candidate establishes
an AO5 match. No compiled candidate DTB was produced.

| Check | Result |
|---|---|
| Local GCC banner, kernel release, zImage and compression | Done: release `5.15.41-lab126` and required features match; toolchain build string differs (Buildroot GCC 11.3.0 / binutils 2.38 vs vendor GCC 11.3.0 / binutils 2.38.20220708). Production artifacts are ARM XZ: kernel A zImage `b91b014d...`, stock XZ wrapper `2840b3c8...` |
| config.delta | Done: baseline 12 lines/392 bytes; kernel A 4 lines/56 bytes (`KEXEC_CORE`, `CRASH_CORE`, `ATAGS_PROC` auto-selected); XZ vs kernel A 2 lines/37 bytes (`KERNEL_LZO y->n`, `KERNEL_XZ n->y`) |
| vmlinux section sizes and System.map addresses | Baseline `out.tar` contains `vmlinux`, `System.map`, `Module.symvers`, `.config`, `Image`, `zImage`. Kernel A retained `zImage`, config, banner, patch and logs; its ELF/map were not archived. Stock reference ELF/map still unavailable |
| Module.symvers CRCs | Baseline `out/Module.symvers` is inside `out.tar`; no stock reference symvers supplied; kernel A built `zImage` only (no modules) |
| AO5 DTB match | Not established; no compiled candidate DTB; actual device DTB unverified |

Exact build 5005950001 source, patches, compiler revision and board selection
remain vendor questions. For full stock OS parity, see the P0/P1 actions in
[kernel-parity-investigation.md](kernel-parity-investigation.md). The Part A
manager path is locally tested, but physical recovery, the device-side
userstore storage/trigger path and a p1 install go/no-go remain open (see
[closed-source-analysis.md](closed-source-analysis.md) section 5 and
[recovery.md](recovery.md)).
