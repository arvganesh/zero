# Kindle Paperwhite device and firmware review

**25 December 2026 · Amazon Kindle Paperwhite · Owner-confirmed firmware 5.20.3.0.2, build 5005950001**

**No owner shell is documented in the Amazon Paperwhite materials reviewed.** The earlier USB check identified an MTP interface for file transfer. It gave no evidence of a command console. This review verified no device vulnerability and made no change to the reader.

## What identifies this reader

| Evidence | Result | Limit |
|---|---|---|
| [Earlier USB record](hardware.md#what-the-mac-could-see-over-usb) | The reader identified itself as an Amazon Kindle Paperwhite. The Mac saw USB ID `1949:9981` and a single MTP interface. | The ID is shared. The MTP version field did not identify installed firmware. |
| [Zero handoff](../HANDOFF.md) and owner confirmation | The owner confirmed the recorded model and build for this review. Zero calls its 2026 target PW7. | The precise edition, board revision and running CPU mode remain unverified. |
| [Mac registry check](../usb_status.py) during this review | No matching interface appeared. A second check returned no USB device or interface entries at all. | A fresh reading was unavailable. This does not establish whether the reader was plugged in. |

Amazon identifies the model and firmware in **All Settings → Device Options → Device Info**. Those two fields and the build are sufficient for this record. Omit the serial number and network address. [Identification guide](https://digprjsurvey.amazon.com/csad/help/node/Tnx3eeuXDtZL0Q91ms) · [Paperwhite guide, chapter 8](https://d1ergij2b6wmg5.cloudfront.net/kug/kindle_paperwhite_2026/v1/en-US/html/kug.html)

## Which releases could be compared

Amazon's [manual update listing](https://digprjsurvey.amazon.com/csad/help/node/GKMQC26VQQMM8XSW?theme=light) showed **5.20.3** for the 2026 Paperwhite. The [component source index](https://fireos-eink-src.s3.amazonaws.com/sOWZpneAqEhkBzj4AMF7W8OvtS/index.html) listed a later source release. A fresh download of the index contained neither `5.20.3.0.2` nor `5005950001`. These catalogs serve different purposes. Their contents provide no reason to downgrade or reinstall.

The two most recent entries under **Kindle Paperwhite (2026 Release)** were compared offline. Amazon publishes these [selected open-source components](https://digprjsurvey.amazon.com/csad/help/node/200203720) under their license terms. The comparison cannot establish what changed in the complete firmware or the owner's later build.

| Source index date | Source bundle | Bytes | Local SHA-256 |
|---|---|---:|---|
| 2 Dec 2026 | [5.20.3 · 4977900081](https://fireos-eink-src.s3.amazonaws.com/tn3IOv4MKzVJhuY3giZOseR7er/Kindle_src_5.20.3_4977900081.tar.gz) | 435,997,760 | `878b9ab66d49fcf0bdc3a99259bf9ac118ad33049c5b1de57ec1fd677a20bd82` |
| 18 Dec 2026 | [5.20.3.0.1 · 4996000002](https://fireos-eink-src.s3.amazonaws.com/glu9E3LNy54FomJ8vOQCJaQ8KD/Kindle_src_5.20.3.0.1_4996000002.tar.gz) | 435,986,588 | `412de40452461773ca029c96df1e27618d8e2706066c2702181b8d0fcab94da1` |

**65 of 66 top-level files matched after comparing unpacked contents.** Each release contained 65 component archives and one toolchain note. The archives contained 149,299 regular files per release. The note matched. [Comparison data](../benchmarks/hardware/pw-release-diff.json)

| Component | Verified result |
|---|---|
| Linux 5.15 | All 81,282 regular files matched. The compressed Linux archives had different hashes, illustrating why the contents matter. |
| MTP | All 61 regular files matched. Installed service settings and access rules remain unknown. |
| U-Boot | One of 15,068 regular files differed in content, a C source file. The two trees had identical paths, entry types, stored permission bits and link targets. The difference alone establishes no defect or change in access. |

**Architecture.** I rechecked the [143 hardware file hashes](../benchmarks/hardware/panel-diff.json) against both releases and the [earlier 2024 comparison](generations.md). All matched. Under `arch/arm/boot/dts/mediatek/`, the Sangria profile references a 1272 × 1696 panel and includes a tree with two Cortex-A53 CPU nodes. The Bellatrix-7 profile specifies 1264 × 1680. The shared sources leave the active board, display and 32-bit or 64-bit execution mode unresolved.

## U-Boot version reporting

**The change adds a read-only diagnostic. Zero's native boot requirements are unchanged.** Inside `gplrelease/uboot.tar.gz`, only `common/eink/ufbl/ufbl_fastboot.c` changed. Its 142 lines became 177 through three insertions. The file identifies Amazon Technologies, Inc. as copyright holder and carries the GPL-2.0+ identifier.

| Build | Bytes | SHA-256 of the C file |
|---|---:|---|
| 4977900081 | 3,599 | `b6fb1e28110d5db3c0e000a37ba4e20d3c15a576f40013f4924870fd2349ef54` |
| 4996000002 | 5,002 | `0ac4584e1eae6f1001d9c79f73f05e9d953ca9d346d92b6244abe6010caa12ab` |

Line numbers below refer to the newer tree. The other files cited here matched across both releases.

| New lines | Role |
|---|---|
| 11 | Includes the architecture's boot argument declarations. |
| 25–55 | Declares an existing board function and defines a helper. An absent or empty selector requests all five values. A recognized component returns one number. An unknown component returns a failure. |
| 62–64 | Handles the new `bootloader_version` variable inside the vendor's Fastboot query handler. |

**Where the numbers come from.** In `arch/arm/mach-mediatek/mt8110/boot_args.c` lines 189–202, the LK, TEE and U-Boot getters read three fields from the boot argument structure. In `board/mediatek/mt8110_bellatrix/mt8110_bellatrix.c` lines 1298–1315, the kernel and quickboot values come from the device side of an existing anti-rollback comparison. They represent minimum acceptable version indices in that implementation. They cannot identify the installed Kindle software build. The function returns zero outside locked production and also supplies zero as the default for a missing property. A zero by itself cannot establish lock state.

**Normal startup.** Both releases already use those five getters in `common/eink/dtb_setup.c` lines 80–86 to populate the kernel command line. The separate image check compares a candidate's index with the device's threshold. The new code formats the version values on request. It leaves image choice, verification, threshold updates and transfer of control unchanged in the compared sources.

**Availability.** The standard hyphenated variables in `drivers/fastboot/fb_getvar.c` lines 42–46 and 94 return a U-Boot version string. The new underscore name reaches the vendor handler through the conditional dispatch at lines 233–247. Inclusion depends on the build configuration, including `CONFIG_UFBL`. Finding this code in the release does not show that a retail reader exposes Fastboot. The earlier MTP observation was made with the Kindle OS running.

**Zero.** These numbers could help distinguish boot component revisions in a supported diagnostic environment. They cannot identify the active board, establish what image format it accepts or provide a second OS selector. The [guest builder](../run.py) selects QEMU's virtual board and the [linker script](../kernel.ld) assumes its memory map. Neither receives any new hardware support here. The simulator and portable renderer need no change. The [native port prerequisites](hardware.md#hardware-decision-gates) remain open, including independent recovery.

**Validation.** Applying the unified diff forward and backward reproduced both original files byte for byte with zero fuzz. A host test compiled just the new helper with synthetic version getters and response functions. All eight cases passed, covering two aggregate requests, five individual components and an unknown name. This tested formatting and branching only. No device or complete bootloader ran in the test.

## Interfaces and permissions

| Interface | Documented authority | What remains unknown |
|---|---|---|
| USB | The owner can select charging or file transfer. The Mac file manager can copy, rename and delete documents. [Amazon USB instructions](https://digprjsurvey.amazon.com/csad/help/node/TCUBEdEkbIhK07ysFu) | How this build handles a locked connection. The earlier USB configuration exposed neither a network interface nor a serial console. |
| Screen lock and profiles | A device PIN controls wake and power-on access. A separate parental PIN protects restrictions on the browser, stores and cloud content. [Guide, chapter 8](https://d1ergij2b6wmg5.cloudfront.net/kug/kindle_paperwhite_2026/v1/en-US/html/kug.html) | Which controls are enabled. Neither PIN documents a system administrator account. |
| Wireless | Amazon describes Wi-Fi delivery and browsing, plus Bluetooth audio pairing. [Guide, chapters 1, 5 and 7](https://d1ergij2b6wmg5.cloudfront.net/kug/kindle_paperwhite_2026/v1/en-US/html/kug.html) | Current pairings, network settings and running services. No network tests were performed. |
| Software updates | The documented manual process uses an Amazon package for the selected model and the reader's update menu. [Amazon update procedure](https://digprjsurvey.amazon.com/csad/help/node/GFAE5G5UGCYA25DW) | The release archives do not establish installed ownership, process privileges, boot policy or independent recovery. |

**Shell access.** The [Paperwhite guide](https://d1ergij2b6wmg5.cloudfront.net/kug/kindle_paperwhite_2026/v1/en-US/html/kug.html) returned no matches for “SSH”, “shell”, “terminal”, “console” or “developer”. Its USB and settings instructions give no owner login procedure. Amazon's [Vega developer instructions](https://www.developer.amazon.com/docs/vega/2.0/developer-mode) describe Fire TV. They establish no support for this Paperwhite. The next evidence that would change this conclusion is an Amazon procedure explicitly covering the model and build.

## Findings and preservation

- **No device flaw verified.** No active vulnerability testing was performed. File permission bits in a source distribution cannot establish enforcement on an installed reader.
- **Preserve local documents.** USB file management permits deletion, and USB-only documents may have no cloud copy. Keep an independent copy before managing them. A factory reset removes local content. [Guide, chapters 3 and 8](https://d1ergij2b6wmg5.cloudfront.net/kug/kindle_paperwhite_2026/v1/en-US/html/kug.html)
- **Keep the existing installation.** No device files were opened, credentials tried, software installed, or settings changed during this review. Amazon lists security support for the 2026 Paperwhite through at least 31 December 2030. That support period cannot establish the patch status of a specific build. [Amazon security update schedule](https://digprjsurvey.amazon.com/csad/help/node/GF3LDHSB5YM9BYF7)

## Reproduce the source comparison

Use Python 3.11 or newer from the project directory. The first path is the local name for the 2 December archive. The [comparison tool](../compare_releases.py) reads the archives as streams, checks gzip integrity, and never runs vendor code or follows archive links. The locally computed hashes identify the files examined.

```sh
python3 compare_releases.py target/official-pw-source.tar.gz \
  target/Kindle_src_5.20.3.0.1_4996000002.tar.gz > target/recheck-releases.json
cmp target/recheck-releases.json benchmarks/hardware/pw-release-diff.json
python3 -m unittest discover -s tests -p 'test_compare*.py'
python3 -m unittest discover -s tests -p 'test_usb_status.py'
```

The tool sorts nested entries by name and hashes records containing path, type, stored mode and file SHA-256 or link target. It ignores timestamps, archive order, packager IDs and compression details. Two runs produced the same component hashes. The index copy checked on 25 December had SHA-256 `4686e6b5b0a105a6e4636335d21c60509af30d10626b21c9d328cb51d26cb63a`.
