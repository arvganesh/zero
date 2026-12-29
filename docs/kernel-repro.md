# PW7 AO5 kernel reproduction, 2026-12-28

**Status.** The baseline and kernel A have been rebuilt locally, verified and
exercised in full-machine QEMU. The owner device reports 5.20.3.0.2 build
5005950001; the candidate GPL release is 5.20.3.0.1 build 4996000002. Exact
5005950001 source and the vendor `arm-zeusdistro` toolchain are unavailable, so
a byte-identical match to the archived stock or dev image is not expected.
Neither archived image is a local rebuild. No device was accessed.

Kernel A is the rebuilt stock configuration plus `CONFIG_KEXEC=y` (4-line,
56-byte config delta) and a KEXEC-only build fix around MediaTek
`crash_setup_regs`. The build results and remaining limits follow.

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
with modes `baseline` and `kernel-a`; it pins the input hashes, checks the
generated config deltas, and records `build.sha256` beside each output.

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

### Kernel A build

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

### Boot-manager initramfs and FIT artifacts

`linux/virt/build_manager_initramfs.py` was fixed to make the newc archive
deterministic: `gen_init_cpio -t 0` only zeroes directory/special-node mtimes
and preserves regular-file on-disk mtimes, so `normalize_newc_mtimes()`
validates every newc header (including the trailer) and zeroes the mtime field
before `gzip.compress(..., mtime=0)`. Rebuilds produced identical hashes after
the boot-manager marker/cmdline change:

`manager-store-init` now carries the marker
`INKLAB_BOOT_MANAGER_START:p1-kexec-boot-manager` into the next kernel command
line as `inklab.bootmgr.marker=...`, strips inherited
`bootmgr.role`/`inklab.bootmgr.marker` tokens, and appends
`bootmgr.role=target` last only for target boots. The marker was renamed from
`INKLAB_BOOTMGR_START` because the full-machine `parse_events()` scans all
serial lines for uppercase `BOOTMGR_`; the new token avoids spurious
marker-derived events in the `Kernel command line:` printk while still being
detected by the kit's capture scans. `linux/virt/bootmgr_store_test.py` passed
**23/23** with the new marker and stale-token stripping.

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| target/gpl-virt/bootmgr-prod/manager.cpio.gz | 1790746 | 3d5727cc06af52bcfdc76c0166543203495dfa1ba2b85a0716bd202e644dc926 |
| target/gpl-virt/bootmgr-prod/bootmgr.conf | 460 | 6afeb87f8be88742c5fe5328cb5c61de6f15332503a95b8362cf22907b510f46 |
| target/gpl-virt/bootmgr-prod/manager.list | 875 | 0d5b174f84a3823c7aab04051a3459c52abf0898bf1aded31ad004f64aa470b2 |

The production p1 FIT was built with kernel A and that manager initramfs:

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| target/gpl-virt/bootmgr-prod/bootmgr.itb | 9660335 | 6b81071349f326f9e620345c2e70f294927361bb7e15c8f235d003e37e8513a6 |
| bootmgr.itb.hashed-nodes | 177 | b72ff2b0b0be177e9c9d52c6155f158956e2e23e44d497a6def959fba83a1c57 |
| bootmgr-fit.sha256 sidecar | 301 | (records FIT, kernel, ramdisk and stock-fit hashes) |
| target/gpl-virt/bootmgr-prod/p1-bootmgr.img | 13631488 | d5705b2a7e7be22688c20c799c9f1fbb0942935d137660004c57b28969dd393d |
| p1-bootmgr.img.sha256 | 81 | (records the p1 image hash; verified OK) |

`bootmgr-fit.sha256` records kernel `afc00b29...`, ramdisk `3d5727cc...` and
stock-fit `e7a242494d6fb271037b98e64bce287a410e279844ef1e01abd9a55c9255bccb`.
`linux/virt/bootmgr_fit_verify.py` verifies the FIT and returns rc=0 with those
kernel/ramdisk hashes (the pinned stock FIT itself is not accepted by
`verify_fit`; `stock_payloads()` yields its kernel `71260c63...` and ramdisk
`e483de78...`). The p1 image is the built FIT padded/truncated to exactly
13,631,488 bytes with 3,971,153 zero-padding bytes; `build_p1_image.py` checks
it against the sidecar hash. The pre-marker production artifacts remain
archived in `target/gpl-virt/bootmgr-prod-pre-marker/` (`bootmgr.itb`
`66f0ffa2...`, `manager.cpio.gz` `c2e107b4...`, p1 image `7602bfc4...`) and are
superseded by the rebuilt files above.

The locked selftest FIT uses the same kernel A and a locked wrapper ramdisk
(built with the same newc/gzip normalization):

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| selftest-locked.itb | 9660427 | 1616a1d1c3e97d63b725c691c74ec11dcc3a8ae1f730bad6a77fdf5b7ce966db |
| wrapper.cpio | 2625536 | 7151e96d3c1f993b3ded22fde9e82a36c32d429da0ef8397ce1416538d206d70 |
| wrapper.cpio.gz | 1790840 | b45616bf87410d205055cc47407eb6cf595851b4d27549e6d24c05e518f807a2 |
| wrapper.list | 958 | 89ba2675f0693927b9dc241e757eb5672fca0c1e12845bfbf03eef5d39473e08 |

`bootmgr_fit_verify.py --locked-wrapper` accepts it (rc=0; the verifier's
`LOCKED_FILES` pins the updated `real-init` 18,950 bytes / `7e454749...`);
`SHA256SUMS` in `target/gpl-virt/bootmgr-prod/selftest-locked/` matches the
rebuilt files. The old direct `qemu-locked.log`/`.err` in that directory
predate the kernel A rebuild and are superseded by the full-machine harness
evidence below. Pre-marker locked selftest artifacts remain in
`target/gpl-virt/bootmgr-prod-pre-marker/selftest-locked/`.

### Full-machine QEMU verification

`python3 linux/virt/bootmgr_fullmachine_test.py --keep` passes **8/8
scenarios** against the rebuilt kernel A FITs, with artifacts in
`target/gpl-virt/bootmgr-fullmachine-test/run-_iu_nzfn` (812 KB, `SHA256SUMS`).
The harness verifies both input FITs (`verify_fit`) before QEMU and checks
events, fault injection, state/request files, temporary files, immutable
partitions and FIT kernel/ramdisk hashes per run. It covers the unlocked and
locked profiles: default stock boot, target success (including target-success
state reset), target failure then safe mode, invalid target fallback, invalid
request consumption, invalid stock fatal, locked default stock and locked
target success. Recorded FIT hashes in the run are `6b810713...` (unlocked)
and `1616a1d1...` (locked); serial logs show the marker propagated to the next
command line, target role appended last, and no spurious marker-derived
events. The earlier passing run `run-2ujcla6n` is preserved alongside it.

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
sh build.sh baseline > baseline-pass3.log 2>&1
sh build.sh kernel-a > kernel-a-pass2.log 2>&1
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
| Local GCC banner, kernel release, zImage and LZO | Done: release `5.15.41-lab126` and required features match; toolchain build string differs (Buildroot GCC 11.3.0 / binutils 2.38 vs vendor GCC 11.3.0 / binutils 2.38.20220708) |
| config.delta | Done: baseline 12 lines/392 bytes; kernel A 4 lines/56 bytes (`KEXEC_CORE`, `CRASH_CORE`, `ATAGS_PROC` auto-selected) |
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
