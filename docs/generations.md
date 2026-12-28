# Paperwhite hardware comparison

**All 143 selected Linux source files are byte-identical.** A board name in the 2026 archive also appears in the 2024 archive. Its presence cannot identify the board in a specific Kindle. Keep both candidate panel sizes in the test suite. Leave the physical device on stock firmware.

[File-by-file comparison](../benchmarks/hardware/panel-diff.json) · [ARM test log](../benchmarks/hardware/qemu-panel.txt) · [Stock display test](panel-test.md) · [Boot and recovery assessment](hardware.md)

## What the comparison covers

[Amazon's device list](https://digprjsurvey.amazon.com/csad/help/node/Tnx3eeuXDtZL0Q91ms) dates the 12th-generation Paperwhite to 2024. The [source index](https://fireos-eink-src.s3.amazonaws.com/sOWZpneAqEhkBzj4AMF7W8OvtS/index.html) lists both models under software version 5.20.3 with separate build identifiers. Neither archive tells us the software version installed on this particular unit.

| Release | Component archive | Bytes | Locally computed SHA-256 |
|---|---|---:|---|
| 2024, 12th generation | [5.20.3_4977980081](https://fireos-eink-src.s3.amazonaws.com/tn3IOv4MKzVJhuY3giZOseR7er/Kindle_src_5.20.3_4977980081.tar.gz) | 429,101,247 | `c8179b1c7c672acb2d15b8dc337f0c2fa2d8896936c3b82b01ea5003f5b8090f` |
| 2026 release | [5.20.3_4977900081](https://fireos-eink-src.s3.amazonaws.com/tn3IOv4MKzVJhuY3giZOseR7er/Kindle_src_5.20.3_4977900081.tar.gz) | 435,997,760 | `878b9ab66d49fcf0bdc3a99259bf9ac118ad33049c5b1de57ec1fd677a20bd82` |

Both gzip integrity checks passed. The two enclosed Linux 5.15 archives have different hashes. The [comparison program](../compare_panels.py) reads selected regular files from each Linux archive and compares their decompressed contents using SHA-256. These digests identify local copies. They do not authenticate a device or establish that the complete kernels, firmware or physical components match.

| Files compared | Identical | Added, removed or changed |
|---|---:|---:|
| ARM MediaTek board profiles with either test resolution | 5 | 0 |
| Remaining ARM MediaTek device trees and includes | 64 | 0 |
| Selected ARM kernel configurations | 7 | 0 |
| HWTCON e-paper controller sources and interface headers | 39 | 0 |
| FP996x light driver | 1 | 0 |
| Selected touch and pen sources | 27 | 0 |

## Why we keep two screen sizes

Paths below are relative to `arch/arm/boot/dts/mediatek/`. The same names and properties occur in both archives. A device tree describes a possible board configuration. The archive does not show which tree was loaded on the user's device.

| Profile | Geometry | What would go wrong with a single fixed mapping |
|---|---|---|
| `mt8110-bellatrix-7.dts` | 1264 × 1680 | The Cypress touch declaration uses axis limits of 880 and 1280. Pixel coordinates alone would miss the far edges. The `aud8110p2-d2` and `aud8113p2-d2` examples have this same display size and different touch flags. |
| `sangria.dts` | 1272 × 1696, monochrome | The Parade touch section describes 1860 × 2480 with axis transformations. The FP9966 outputs put white on channel 0 and amber on 1. |
| `mt8113-sangria.dts` | 1272 × 1696, color filter | This file lists several touch options. Its Parade section describes 1272 × 1696 with a different inversion flag. The FP9967 channel order is reversed. |

The [touch mapper](../panel/src/touch.rs) takes inclusive limits from the input driver. It scales each axis to the visible extent, rounds to the nearest pixel and applies only the remaining verified rotation. Out-of-range contacts are discarded. The Parade driver can already swap or invert axes in `drivers/input/touchscreen/pt5/pt_mt_common.c`. Repeating its correction could send a tap to the wrong side. Channel assignments above are examples from source files. Zero never drives the front light.

## What ran on ARM

The [probe](../panel/probe/src/main.rs) ran on QEMU's virtual Cortex-A53 in 64-bit mode and Cortex-A15 in 32-bit mode. It expanded a packed monochrome frame into a grayscale buffer, then replaced a 907 × 317 rectangle at (13, 203). It checked every byte, including padding. A 64-byte row alignment produces the illustrative 1280-byte pitch in both cases.

| Test geometry | Gray buffer with padding | Full frame FNV-1a 32 | After patch FNV-1a 32 |
|---|---:|---|---|
| 1264 × 1680 | 2,150,400 bytes | `c5e6bec8` | `d8c70e40` |
| 1272 × 1696 | 2,170,880 bytes | `c64ef895` | `62954dd9` |

Both guests passed the same 72 synthetic touch checks each, covering four rotations at each size. These results establish portable pixel and coordinate conversion. The test has no physical controller, waveform, power measurement, startup selector or restore mechanism.

## Reproduce locally

The source ZIP contains the tests and their results. Obtain the archives separately under [Amazon's source terms](https://digprjsurvey.amazon.com/csad/help/node/200203720) if necessary. With the two original downloads in `target/`, run from the project directory. The commands copy only the named Linux archive from each release and never execute vendor code.

```sh
tar -xOzf target/Kindle_src_5.20.3_4977980081.tar.gz gplrelease/linux-5.15.tar.gz > target/previous-kernel.source
tar -xOzf target/Kindle_src_5.20.3_4977900081.tar.gz gplrelease/linux-5.15.tar.gz > target/public-kernel.source
python3 compare_panels.py target/previous-kernel.source target/public-kernel.source > target/recheck-panels.json
cmp target/recheck-panels.json benchmarks/hardware/panel-diff.json
```

The local working copies of the outer archives are named `target/previous-pw-source.tar.gz` and `target/official-pw-source.tar.gz`, respectively. The two nested archives are already available locally. For tests without Amazon's archives use Python 3.11+, Rust with the two listed targets and QEMU's ARM and AArch64 system emulators.

```sh
python3 -m unittest discover -s tests -p 'test_compare_panels.py'
rustup target add armv7a-none-eabi aarch64-unknown-none
make panel-probe
```

For direct physical evidence, use the [eight-plate PDF](../samples/Zero-Display-Test.pdf) in the stock reader. Turn from plate 5 to 6 and from 7 to 8 under steady lighting. A photo can show residual ink. It cannot identify the board, and PDF viewer scaling can affect fine lines.
