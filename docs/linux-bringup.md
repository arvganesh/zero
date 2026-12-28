# Minimal Linux for Zero on Amaro

**Start with the vendor configuration, a RAM root and one embedded book.** Keep storage absent until Home, page turns and reset handling work independently. The first deliverable is a diskless Linux reader test. A second deliverable is a board build for an authorized development boot environment. Physical recovery remains unproven. This plan covers Linux compatibility and verification without changing the retail boot chain.

**Implementation update.** The [QEMU reader and build instructions](../linux/virt/README.md) now cover a working ARM32 guest and a separate stock-derived comparison kernel. The latter fails during MediaTek initialization on virt. See the [microkernel assessment](linux-microkernels.md) for alternatives.

The [AO5 hardware frontend](../linux/virt/AMARO.md) now implements the vendor Linux display, touch, frontlight, cover and power interfaces. Its QEMU tests use a separate kernel fixture. Physical panel behavior and wake remain unverified.

## 1. Reproduce the kernel first

The sibling workspace contains the extracted GPL kernel archive at `inklab-flash/target/firmware/gpl/linux-5.15.tar.gz`. Its top-level Makefile identifies 5.15.41. The archive at the root of this checkout is empty. The decompressed config from `pw7-probe/results/InkLab-probe-22812/config.gz` has SHA-256 `f38dbf183d6e1641d746127fbc50ae5e06a19b4c5012b9afe6c4f0a9da76bf1c`. Check the running release and board revision separately before declaring a match.

Use a case-sensitive Linux build volume with GNU make, GCC, binutils, flex, bison, bc, Perl, OpenSSL and ELF development headers, kmod and cpio. Set FLASH_TARGET to the absolute path of that sibling target directory on the build host. Run in a fresh directory with Bash.

```bash
set -euo pipefail
: "${FLASH_TARGET:?set the path to the evidence directory}"
mkdir source output
tar -xzf "$FLASH_TARGET/firmware/gpl/linux-5.15.tar.gz" -C source
gzip -dc "$FLASH_TARGET/pw7-probe/results/InkLab-probe-22812/config.gz" > captured.config
cp captured.config output/.config
export ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf-
out="$PWD/output"
make -C source O="$out" olddefconfig
source/scripts/diffconfig captured.config "$out/.config" | tee config.delta
make -C source O="$out" -j"$(nproc)" zImage dtbs modules
make -C source O="$out" INSTALL_MOD_PATH="$PWD/stage" modules_install
make -s -C source O="$out" kernelrelease
```

Review config.delta before accepting artifacts. The capture names arm-zeusdistro-linux-gnueabi-gcc 11.3.0 and LOCALVERSION=-lab126. Try stock GCC 11 ARM cross tools first. Kbuild selects the kernel CPU and floating-point flags. Poky matters for reproducing vendor patches, tools and userspace ABI. If upstream tools fail, preserve the first failing verbose command, compare with the GPL build instructions and retry with the matching SDK. Record source hash, compiler, final config, vmlinux, System.map, Module.symvers, modules.builtin and modules.order. MODVERSIONS is on, so rebuild external modules against this complete output. [Linux module build guide](https://docs.kernel.org/5.15/kbuild/modules.html).

Keep two configs. Freeze the reproduction build and change one subsystem per test in a separate output directory. Upstart, Java, Chromium, OTA and telemetry disappear through the userspace file list. Removing kernel options does little for that goal.

- **Boot baseline.** Preserve ARCH_MEDIATEK, MACH_MT8512, 32-bit non-LPAE ARM, HIGHMEM, SMP, AEABI, VFP, OF, interrupt controller, timers, console, clocks, reset, pinctrl, GPIO, I²C, power domains, regulators, thermal protection and watchdog. Keep the captured memory reservations and DMA/IOMMU dependencies. The MT8110 filename and MT8512 config coexist. Compare compatible strings, memory, panel, PMIC and interrupts with the saved board tree before selecting any bellatrix DTS. A filename alone cannot select AO5.
- **RAM userspace.** Keep BLK_DEV_INITRD, RD_GZIP, BINFMT_ELF, BINFMT_SCRIPT, DEVTMPFS, TMPFS, PROC_FS, SYSFS, MODULES and firmware loading. Retain printk and kernel config reporting for diagnosis.
- **Reader.** Keep FB, MDP, CMDQ, MTK_IOMMU, HWTCON, INPUT_EVDEV and the identified touch stack. Preserve MMC, MMC_BLOCK, partition parsers, BLK_DEV_LOOP and EXT4_FS for the later storage build. These are conservative baselines. Only a tested config reduction establishes a minimum.

## 2. Resolve hardware dependencies

The live config refines the [stock inventory](hardware.md). A name ending in .ko in modules.builtin describes linked code. The extra directory omits modules elsewhere in the tree.

| Subsystem | Evidence and decision |
|---|---|
| Display | FB, MTK_MDP_MT8512, VIDEO_MEDIATEK_MDP, VCU, FRONTLIGHT and BACKLIGHT_FP996x are built in. **MTK_HWTCON_V2=m**. Stage its matching module and dependencies. |
| Touch | PARADE, PARADE_I2C, PARADE_LOADER, FTS and ILI211X are modular under TOUCHSCREEN_*. Match stock input name, sysfs driver link, modalias and DT before loading one stack. Check for automatic controller firmware updates before testing. Exclude update jobs and test modules. |
| Power | MFD_ROHM_BD71828, REGULATOR_BD71828, GPIO_BD71828 and POWER_BD71828 are built in. Keep regulator constraints, charger and thermal limits. Userspace still needs low-battery policy, orderly shutdown and eventually suspend coordination. |
| Storage and trusted services | MMC_MTK, MMC_BLOCK, OPTEE and FALCON_BLK are built in. The inventory also lists extra/falcon.ko. Keep the baseline intact. Trace supplier links and probe errors on a development system before removing anything. Plain EPUB rendering has no DRM requirement. Whether the board needs secure services for storage initialization is unresolved. Protected books are outside this milestone. |
| Radio | Inventory lists wmt_drv, wmt_chrdev_wifi, wlan_drv_gen4m and wmt_cdev_bt as external modules. Leave out of the first root. Later verify source availability, module dependency metadata, firmware, calibration, regulatory data and supplicant support. Bluetooth is optional. |

Preserve modular loading first. Use modules.dep and aliases from the staged release. A built-in conversion requires a tristate allowing y, linked dependencies, correct initialization order and firmware available at probe. External-only Makefiles need separate integration. Built-in conversion can remove the opportunity to supply module parameters before probe.

**Display test.** In the GPL tree, drivers/misc/mediatek/hwtcon_v2/hwtcon_fb.c handles MXCFB_SEND_UPDATE and MXCFB_WAIT_FOR_UPDATE_COMPLETE. hwtcon_mdp.c calls easy_mtk_mdp_func_v2. In drivers/media/platform/mtk-mdp/mtk_mdp_fb.c that function selects the kernel implementation when get_mdp_service_init() returns zero and the user implementation otherwise. This supports testing without mdpd. It does not establish equivalent conversion, rotation or dithering. The kernel path returns zero even after calls to mdp_sync_config, so require visible output and completed markers.

Verify the panel-specific waveform, temperature input and calibration before energizing the panel. hwtcon_driver.c defaults to /data/init_bin/wf_lut.gz and accepts a parameter. Confirm the actual path and provenance for this unit. Never substitute an arbitrary LUT. With the vendor ABI, query fixed and variable screen info, honor stride, depth and orientation, map the buffer, draw a grayscale chart, submit one full update and wait with a deadline. Then compare a partial page turn. Stop on timeout or panel fault. If conversion fails, compare logs with the stock service path and assess daemon dependencies and redistribution rights before including it.

## 3. Build the RAM reader

The [existing Linux sample](../stock/arm32/README.md) is a static ARM EABI5 renderer for eight prepared pages. It needs a Linux frontend for Home, book discovery, EPUB import, rendering, touch and page turns. Reuse the reader logic behind adapters for display, input, files and a RAM-only progress store. Start with one bundled, freely distributable EPUB. Verify Home → open → next → previous → Home without storage.

Build a newc archive with static ARM BusyBox and applet links, /init (0755), /bin/sh, /dev/console (5,1), /dev/null (1,3), /proc, /sys, /dev, /tmp, /run, /books, the reader, sample, fonts, required firmware and /lib/modules/<release>. Use the kernel gen_init_cpio manifest format to create nodes without host root. Embed the manifest via CONFIG_INITRAMFS_SOURCE for a development build, or use a separate archive in the VM. The captured source setting is empty. [Linux initramfs documentation](https://docs.kernel.org/5.15/filesystems/ramfs-rootfs-initramfs.html).

1. Linux unpacks the archive into rootfs and executes /init. Keep that RAM root. No switch_root or stock p8 mount is needed. Explicitly mount devtmpfs, proc and sysfs from early init, then size-limit tmpfs for /run and /tmp. Do not rely on DEVTMPFS_MOUNT during initramfs startup.
2. Start a reaping PID 1 such as BusyBox init with a sysinit script. Load matched drivers with bounded waits. Record probe failures to console and RAM. Keep PID 1 alive if the reader exits and cap retries.
3. Give a dedicated reader UID group access to the identified framebuffer (0660) and touch event node (0640, group read). Discover event devices by name and capabilities. Map multitouch slots and coordinate limits to panel rotation. Restrict optional brightness writes to a small helper enforcing reported bounds. Keep block devices inaccessible to the reader.
4. Keep the sample available if library discovery fails. The [mount evidence](hardware.md) shows ext4 on a loop beginning **8,192 bytes into p10** and a separate fuse.fsp view at /mnt/us. Do not assume a direct p10 mount or identical paths. First test a disposable image with a known book and preserved prefix. Verify geometry, ext4 superblock, feature flags and clean state. Use a read-only backing device and read-only bounded loop with that offset, then ext4 with ro,noload,nodev,nosuid,noexec. Reject dirty images and missing or unexpected layouts. Confirm book bytes and path mapping before exposing a read-only directory. A read-only mount alone can replay the journal. [Linux ext4 documentation](https://docs.kernel.org/5.15/admin-guide/ext4.html).

## 4. Define Linux compatibility tests

A FIT packages components for a loader. A standard ARM Linux development loader can accept a zImage and separate DTB when it supports that interface. The existing Zero ELF plan cannot simply consume either file. The [runbook](../native_handoff/RUNBOOK.md) records 394 pages while the prompt cites 399. Neither count, CRC nor the six-region layout validates Linux.

Use the [ARM Linux entry specification](https://docs.kernel.org/5.15/arm/booting.html) as the VM test contract. Linux expects the MMU off and data cache off at entry and manages its own mappings. Check CPU mode, interrupt state, DMA quiescence, r0 zero, r1 machine ID convention and r2 physical DTB pointer. A DT boot commonly uses all ones for an unknown machine ID. The proposed zero and fixed addresses are unverified. Validate the complete memory map against compressed input, decompressed output, scratch space, DTB size and expansion, reserved memory and optional external initramfs. The decompressor handles the kernel image layout. No separate Zero shelf is needed.

Use /chosen/bootargs for a reproducible console and RAM init policy in the VM. It is optional when defaults suffice. Inspect the effective command line for inherited stock root and init settings. An external archive needs loader-supplied initrd bounds in the tree. An embedded archive removes that placement dependency.

The existing prebuilt ARM32 sample matched all eight native page signatures in the diskless QEMU harness during this review. Next boot a VM-compatible ARM32 kernel with the new archive. The existing AArch64 compatibility test only validates userspace. On a board model with sufficient peripherals, compare an unchanged vendor kernel with the same RAM userspace and disposable media before testing a rebuilt kernel. Record early console, /proc/cmdline, PID 1 and driver milestones. A generic virt machine cannot establish MediaTek probe success. No physical native_handoff execution is assumed or specified here.

## 5. Recovery and storage acceptance

- [Watchdog evidence](watchdog-map.md) reports 31 seconds with service about every 15.5 seconds. MEDIATEK_WATCHDOG is enabled. A legacy mxc_wdt.0 script path proves neither binding nor remaining time. Verify owner, timeout, suspend behavior and reset destination independently. Test panic and a frozen CPU separately in simulation. A panic timeout cannot recover every hard hang.
- Check the vendor restart and power-off handlers and BD71828 board sequencing separately. Require documented reset behavior and independent recovery on a development unit before hardware trials. A warm reset may leave peripherals powered. RAM staging alone provides no rollback guarantee.
- The [discard observation](readiness.md) involved stock startup on synthetic media. It does not identify a generic MMC driver behavior. Omit factory provisioning, filesystem repair, trim, swap, persistent logs and automounters. Account for pending writes from the previous system. In a VM enforce read-only storage below the guest, trace write, discard and write-zeroes requests across **all** partitions, and compare whole-image hashes before and after. Require zero attempted mutations as well as identical hashes. Exercise absent, malformed and dirty images.

## 6. Schedule and exit criteria

Estimates for one engineer with a working toolchain, board logs, matching panel assets and a supported test target.

| Increment | Engineering days | Exit criterion |
|---|---:|---|
| Reproduction and inventory | 1–3 | Config differences explained, artifacts and module dependencies recorded |
| Diskless Linux | 1–3 | PID 1 survives reader exit, eight signatures pass, no disk attached |
| Board initialization | 3–7 | Repeatable console, stable power and clocks, documented reset path |
| Display and input | 5–12 | Visible full and partial refreshes, touch at corners and repeatable page turns |
| Home and library | 4–10 | Bundled EPUB works, fixture library reads correctly, zero write attempts |

Budget **2–5 working weeks for display and touch**, roughly **3–7 weeks for the reader milestone**. Missing panel assets, incompatible vendor build tooling or lack of a supported board target can block the schedule indefinitely. Defer radio, sleep, brightness UI and battery percentage. Keep thermal and low-power protection in scope from the start.
