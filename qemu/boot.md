# Booting the ARM32 reader from virtual eMMC

Run these from the Zero root with the [AO5 prerequisites](README.md).
The launcher uses the local live tree and a temporary disk. It needs no USB
connection. Keep the tree and temporary disk private.

```sh
python3 amaro.py reader
python3 amaro.py check
python3 qemu/test_boot.py -v
```

## Reset to first page

1. The [packer](boot_fit.py) checks the ARM32 ELF and flattens its initialized
   load segments. It uses dtc to wrap the kernel and unchanged live DTB in
   an Zero-specific FIT. The [disk builder](book_image.py) places it in
   MBR partition 2 (type 0xda) after the FAT32 book volume. Both partitions
   live in the ordinary data area of the simulated card.
2. QEMU maps a 64 KiB read-only region at zero and loads the [reset ROM](reset.rs)
   with `-bios`. There is no kernel or DTB loader on this path. CPU0 starts
   in AArch64 EL2 with interrupts masked. CPU1 stays parked.
3. CPU0 polls the [MSDC controller](storage.md) for the card capacity, MBR
   and container sectors. It checks bounds, configuration, fixed destinations,
   payload CRC32s and the AO5 device tree. CRC32 detects accidental corruption.
   It provides no authentication. A failed check prints `ROM ERROR` and
   the reason on the UART, then powers off the virtual machine.
4. The ROM copies the payloads, clears the used transfer buffers and prints
   `PASS ROM eMMC FIT ARM32 AO5 DTB`. It enters ARM32 SVC at 0x40008000
   with r0=0, r1=0 and r2=0x44000000. The kernel clears BSS,
   rechecks the tree and initializes interrupt-driven storage. The reader
   mounts FAT32 and renders the first page.

## Emulator memory during reset

| Address | Purpose |
|---|---|
| 0x00000000 | Emulator ROM, 64 KiB |
| 0x40008000 | ARM32 image, writable segments confined to 0x40200000–0x402fffbf |
| 0x402fffc0 | 64 bytes reserved for the [volatile fault record](../docs/kernel.md#terminal-faults) |
| 0x40400000 | Initial ROM stack top, grows down |
| 0x407ff000 | One 512-byte sector buffer |
| 0x40800000 | Up to 4 MiB for the FIT, reused by the guest after handoff |
| 0x44000000 | Captured DTB in a dedicated 512 KiB window |

The [live map](ao5-hardware.md) explains why the complete DTB needs more
space than its first header reservation indicates. The ROM loads no stock
initramfs. The first 20 MiB of RAM hold the image, frame pool and display scratch.
The guest also reserves 0x41800000–0x41dfffff for driver state and stacks.

## Verification and boundaries

The launcher uses QMP to read back the ROM, immutable kernel image and full
DTB during `check`. It compares bytes with the inputs, then deletes the
readbacks. The boot tests also reset QEMU, compare the first page after
reboot and exercise missing media, partition errors, malformed ELF and FIT,
damaged payloads, invalid reservations and a mismatched tree with a valid CRC.

This is an emulator fixture. The ROM, disk layout and FIT configuration are
specific to Zero. QEMU supplies initialized RAM, simulated devices and PSCI.
The physical boot ROM, firmware handoff, storage setup, panel power sequencing
and recovery path remain unverified. Do not write these files to a Kindle.
