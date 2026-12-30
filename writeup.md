# Trying to flash a new kernel on PW7

Over the last 3 days, I attempted to boot a custom Linux kernel on my Kindle PW7 and wanted to document what I tried.

Long story short: it doesn't boot anymore. Please don't try this on a device you care about unless you've got a tested way to restore it.

## Contents

- [Prerequisites](#prerequisites)
- [Overview](#overview)
- [What was flashed](#what-was-flashed)
- [How it was flashed](#how-it-was-flashed)
- [What was modified](#what-was-modified)
- [CVE explained](#cve-explained)
- [What happened afterward](#what-happened-afterward)
- [Retrospective](#retrospective)

## Prerequisites

- Device: Kindle Paperwhite (2026), PW7, codename Amaro, board AO5, MediaTek MT8113, 1 GiB RAM
- Firmware: 5.20.3.0.2 (build `5005950001`), stock kernel `5.15.41-lab126`, ARM32 (Cortex-A53)
- Root: Véra jailbreak (working root shell)
- Build host: local Docker container, `arm-linux-gnueabihf-gcc` 11.3.0, Linux 5.15 source
- AI assistance: DeepSeek V4.1 Flash (1214) + GPT 6.3 Astra

## Overview

Via this [CVE](https://nvd.nist.gov/vuln/detail/cve-2026-46728) in U-Boot, the Kindle bootloader, it's possible to bypass signature-verification on the booted image. I attempted two modifications to the boot image:

1. Modifying the initramfs only, keeping the stock kernel

The boot image is a FIT image that contains both the Linux kernel binary and the state of an in-memory filesystem used in early boot called `initramfs`. `initramfs` contains a script called `init` which becomes the first userspace process, performing various initialization routines. This process also runs as `root`. To see whether a modified image would boot, I kept the stock kernel and only added a log line to `init`:

```sh
echo "INKLAB_WRAPPER_START:ramdisk-clone-fit:init-exec-recovery-util" > /dev/kmsg
```

Once the device booted up, I checked dmesg for any logs, and found this, proving that our log statement was executed!

```
[0.504072] INKLAB_WRAPPER_START:ramdisk-clone-fit:init-exec-recovery-util
```

So the modified image booted fine, even though the ramdisk is one of the parts that gets checked at boot.

2. Attempting to boot a new kernel

Once the initramfs-only modification worked, I decided to try to boot a new kernel onto the device. This was probably a bit too ambitious...

There is a Linux system call, `kexec`, that allows a Linux kernel to boot directly into another kernel without rebooting through the firmware. I aimed to use `kexec` to boot into a custom kernel from the `init` script. The idea was to create something akin to a second bootloader within the kernel, allowing the user to select which OS they want to boot into.

This doesn't work out of the box on the stock kernel, however, since it was compiled with the `kexec` system call disabled (by omitting the compile flag `CONFIG_KEXEC`). To get around this, I compiled my own custom Linux kernel with `CONFIG_KEXEC`, in the hopes that it would boot successfully, allowing me to then replace that kernel with my own non-Linux custom kernel.

When I tried to boot this kernel, I ended up bricking my device 😭 So don't try something like this without being more careful.

There were a lot of things that my agent and I did to try to reduce the risk of bricking the device, which are all covered below:

## What was flashed

The only thing I wrote to the device was the kernel partition, `/dev/mmcblk0p1` (13,631,488 bytes, 26,624 sectors), from the running rooted OS. Nothing else was touched: no bootloader, no eMMC boot area, no root filesystem, no other partition.

It contained a rebuilt `5.15.41-lab126` kernel with `CONFIG_KEXEC=y` (`b91b014d…`), a custom initramfs boot manager `manager.cpio.xz` (`8965a7c7…`), packed into a FIT image `bootmgr.itb` (`5faf7cde…`). The full `p1-bootmgr.img` I wrote was `a4524231…`.

## How it was flashed

I pushed a small kit to the Kindle over USB MTP and ran a launcher as root using Véra. The script wrote p1 with `dd` / `p1-helper`, ran `fsync`, and then read the partition back to check the SHA-256 matched. I pulled the result files back over MTP.

The date was 2026-12-29 (CST):
- 17:57 wrote the wrapper image to p1, readback matched
- 17:58 restore check put the stock image back (that worked)
- 21:09 final write went through
- around 21:15 I restarted the Kindle by hand

## What was modified

The kernel is the same `5.15.41-lab126` source rebuilt with `CONFIG_KEXEC=y`, which also pulled in `ATAGS_PROC`, `CRASH_CORE` and `KEXEC_CORE`. I had to make a small compile fix in `crash_setup_regs` that only shows up with KEXEC enabled, and switched the compression from LZO to XZ.

The initramfs is a custom boot manager that defaults to kexec-booting the stock kernel.

I built it in a local Docker container with `arm-linux-gnueabihf-gcc` 11.3.0, keeping the stock build timestamp, user and host so the kernel banner would look the same.

## CVE explained

The Kindle bootloader has a few different checks that ensure the authenticity and integrity of the boot image.

Within the boot image, there is a list called `hashed-nodes`. The bootloader, U-Boot, computes a SHA-256 hash using the contents of `hashed-nodes` and then verifies the signature of this hash using the provided public key. However, Amazon forgot to authenticate and verify the contents of `hashed-nodes` itself, allowing for arbitrary modification.

The hash computed over `hashed-nodes` is computed by hashing a string built by concatenating each node's metadata such as the `hash` and other properties (not `data` since that would be very slow). The final string also includes the bytes from `hashed-strings`, but it's not super interesting or relevant, more of an implementation detail to ensure the hashes remain identical.

<details>
<summary>U-Boot code that builds the hash for the configuration signature</summary>

```c
/* common/image-sig.c, U-Boot 2019.04 lineage */
int fit_config_check_sig(const void *fit, int noffset, int required_keynode,
                         char **err_msgp)
{
    char * const exc_prop[] = {"data"};
    const char *prop, *end, *name;
    struct image_sign_info info;
    const uint32_t *strings;
    uint8_t *fit_value;
    int fit_value_len;
    int max_regions;
    int i, prop_len;
    char path[200];
    int count;

    /* hashed-nodes is taken straight from the signature node */
    prop = fdt_getprop(fit, noffset, "hashed-nodes", &prop_len);
    end = prop ? prop + prop_len : prop;
    for (name = prop, count = 0; name < end; name++)
        if (!*name)
            count++;

    if (prop && prop_len > 0 && prop[prop_len - 1] != '\0') {
        *err_msgp = "hashed-nodes property must be null-terminated";
        return -1;
    }

    /* Create a list of node names from those strings */
    char *node_inc[count];
    for (name = prop, i = 0; name < end; name += strlen(name) + 1, i++) {
        node_inc[i] = (char *)name;
    }

    max_regions = 20 + count * 7;
    struct fdt_region fdt_regions[max_regions];

    /* Collect the regions to hash, skipping "data" properties */
    count = fdt_find_regions(fit, node_inc, count,
                             exc_prop, ARRAY_SIZE(exc_prop),
                             fdt_regions, max_regions - 1,
                             path, sizeof(path), 0);

    /* Add the strings */
    strings = fdt_getprop(fit, noffset, "hashed-strings", NULL);
    if (strings) {
        fdt_regions[count].offset = fdt_off_dt_strings(fit);
        fdt_regions[count].size = fdt32_to_cpu(strings[1]);
        count++;
    }

    /* Allocate the region list on the stack */
    struct image_region region[count];

    fit_region_make_list(fit, fdt_regions, count, region);
    if (info.crypto->verify(&info, region, count, fit_value,
                            fit_value_len)) {
        *err_msgp = "Verification failed";
        return -1;
    }

    return 0;
}
```

</details>

The modified image changes the `hashed-nodes` list while keeping the resulting hash identical to the stock version's hash, so from the perspective of the bootloader the image is considered valid. This changes the list from the stock nodes to the set shown below; the bootloader then loads the contents of `/kernel` and `/ramdisk` into memory.

```
                  bootmgr.itb (FIT image)
                            │
        ┌───────────────────┼───────────────────┐
        │                   │                   │
   /images             hashed-nodes       configuration
        │                   │                   │
        │              hashes /images/orig    selects which
        │              (the signed part)      image to boot
        │                                         │
        ├── orig/kernel   (original)              │
        ├── orig/ramdisk  (original)              │
        │                                         │
        └── kernel        (rebuilt) ◄─────────────┤
            ramdisk       (custom)  ◄─────────────┘
```

The signature covers the hash of `hashed-nodes`, which points at the `orig` nodes. The configuration still points at the new `kernel` and `ramdisk`. Since `hashed-nodes` itself isn't signed, the hash check passes while the bootloader loads the changed payloads.

*One caveat here is that the anti-rollback version of the image needs to be >= to the version set by the firmware. The firmware keeps track of the earliest acceptable version # of pieces of code such as the bootloader, kernel, etc. If the loaded code isn't above that version, it will instantly throw an error.*

## What happened afterward

After the final flash and a normal restart, the screen sat on a static "Restarting Kindle" with no refresh for over 40 minutes. My Mac saw no USB device at all (180 checks). A 5 second power hold only toggled the frontlight; a 50 second hold power-cycled the unit, still no USB and no boot loop. As of now it doesn't show up over USB or MTP.

I couldn't read the firmware version afterward since it doesn't boot. Writing p1 shouldn't change it, but I can't confirm that on the device.

No UART or serial logs either, I didn't have an adapter hooked up.

## Retrospective

The changes I tried ultimately bricked the device.

I am not totally certain what actually happened, but I've got a few different theories:

My first guess is it never got to start userspace at all, so the boot manager may never have run and I don't even know if the rebuilt kernel started. The rebuilt kernel was never tested on hardware, only the initramfs-only wrapper with the stock kernel. There could easily be a bug or incompatibility in the kernel or the manager that stops it before kexec happens.

A few others in the Kindle Modding Discord have mentioned secure boot / dm-verity, but here's why I don't think those apply here.

IIUC, the boot is verified via a chain of trust, where a trusted entity verifies the next entity, and then passes control to that entity.

For the Kindle, and most other devices, the chain of trust looks like this:

```
HW Trust Anchor -> Bootloader -> Kernel -> dm-verity + other procedures
```

The biggest risk I took here was flashing a kernel that had never been run on device before, built with a different toolchain than the stock Amazon one. To get the dual-boot mechanism working, I needed a kernel with `kexec` enabled, so I rebuilt a kernel myself. This kernel was quite different from the stock kernel:

It has the same version string (`5.15.41-lab126`) but was built from the released 5.15 source rather than Amazon's exact build. I turned on `CONFIG_KEXEC=y` (which also enables `ATAGS_PROC`, `CRASH_CORE` and `KEXEC_CORE`) and switched the compression from LZO to XZ. It was compiled on a different toolchain, and different compilers can produce different binaries from the same source and config. It also never ran on hardware, so maybe some driver, memory or power config was off.

Additionally, since the source of my kernel was available, I had to rely on some reverse engineering which is ultimately imperfect.

I also had my agent do as much micro-optimization here as possible (most of which I don't quite understand), with the goal of making the modified kernel as similar to the stock version within reason.

Instead, I'd start by booting into the next newest version of the stock kernel (5.20.3.0.1) that is known to work on the exact device I have. In general, changing as few controllable variables in between steps is smart here since there are already many unknowns and the consequence of failure is high.
