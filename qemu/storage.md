# AO5 virtual eMMC and the book reader

Run `python3 amaro.py reader` from Zero to read *The Crossing*.
Use `python3 amaro.py reader --book "/path/to/book.epub"` for a local
unencrypted EPUB. Tap or swipe in the window, or type n, p, m or q in the
launching terminal. The reader stops advancing at the last page.
The original diskless demo is available with `--demo`.

## Hardware evidence

The live device tree describes an eight-bit non-removable MMC device at
0x11230000 with a second register range at 0x11cd0000. Its interrupt is
SPI 20, GIC INTID 52. The advertised maximum bus clock is 200 MHz.
The boot log identifies a DG4016 device with ten partitions and reports
Falcon block initialization. The Linux IRQ number 170 is assigned by Linux.

Stock Linux uses a Falcon firmware interface. The emulator implements an
independent direct controller path for Zero. The local GPL sources
`drivers/mmc/host/mtk-mmc.h` and `drivers/mmc/host/mtk-sd.c` supply
MSDC register offsets and interrupt flags. The local U-Boot source
`drivers/mmc/mtk-sd.c` supplies the command format, response ordering
and programmed I/O sequence. These references support the model design.
Direct register access and initialization on a physical AO5 are unverified.

## PW7-sized test card

The [file boot test](../docs/user-store.md) places a generated ext4 filesystem 8 KiB into p10 and reads the guest and shelf from a single file. The FAT32 demo below uses its own layout. Both images are for QEMU only.

The [ARM32 inspection test](../docs/user-area.md) uses a separate virtual card matching the recorded capacity and ten partition extents. It reads only a proposed GPT layout. The ordinary book reader and reset ROM now require the 16 GiB emulator capacity and the generated book disk marker. The diskless reader still uses no card controller.

## Physical layout comparison

The [on-device inventory](ao5-emmc.csv) reports 30,777,344 sectors.
The virtual disk exceeds that capacity by 1,421,869,056 bytes. Comparing
the two layouts at equal byte offsets gives these results.

| QEMU region | Physical overlap |
|---|---|
| 2 GiB book volume | All of p1 through p7 and part of p8, including the whole 8 MiB waveform partition p2 |
| 4 MiB boot container | Entirely inside p8. The stock boot command line selects `root=/dev/mmcblk0p8`. |

The matching partition number 2 refers to different sectors on each disk.
Copying the emulator disk would also replace the partition metadata.
The comparison uses only Linux block metadata. No partition contents
were copied. Use `python3 stock/arm32/report.py` to reproduce the comparison
with the local report and the current QEMU layout.

## Read path

1. The existing [Mac reader](../reader/src/main.rs) imports linear XHTML
   and wraps text into pages of up to 45 columns by 41 rows. The fixed
   bitmap font has a limited character set. Images and CSS are omitted.
   The importer requires a regular unencrypted EPUB of at most 12 MiB.
2. The [image builder](book_image.py) creates an exclusive temporary
   sparse file in the build directory. The virtual capacity is 16 GiB,
   a power-of-two test geometry chosen for QEMU. The actual allocated
   size for the sample is a few MiB on APFS. The first 2 GiB FAT32
   partition starts at sector 2048. BOOK.TXT contains UTF-8 text with
   one 8192-byte cluster per page, padded with spaces and terminated by
   a form feed. Host reference signatures stay outside the image.
   A second MBR partition contains the [emulator boot image](boot.md).
3. QEMU uses its built-in eMMC device on an SD bus. The launcher enables
   snapshot mode because QEMU expects a writable card backend. The
   [MSDC model](hw/sd/amaro-msdc.c) independently rejects write commands,
   card configuration changes and malformed transfers. Its supported
   command numbers are 0, 1, 2, 3, 7, 8, 9, 13 and 17.
4. After the ROM reads the kernel and DTB by polling the controller,
   the [card service](../src/bin/msdc.rs) uses its private MMIO mapping, reads
   the sector count from EXT_CSD, then handles single-sector reads through
   SVC 6. The 128-byte receive FIFO yields 32-bit little-endian words.
   The kernel acknowledges command and transfer completion interrupts.
   A fixed 512-byte result buffer at 0x40fff000 lies outside the renderer's
   frame pool. Only the card task has user access to controller registers.
5. The [reader task](../src/bin/book.rs) checks the MBR, volume bounds,
   FAT32 geometry, root entry, allocation chain and page contents. It
   supports the generated layout with one contiguous file, up to 16384
   pages. It fetches text and rasterizes each page in the ARM32 guest.
   Each turn updates the full panel since page headings can change.

The launcher checks that the card is a regular file of the expected size
and has the Zero test marker in its MBR. A physical device path or a
symlink fails the file check. On the actual Kindle, partition 2 contains
panel waveform data. See the [preflight](native-peripherals.md).

The Mac removes the temporary card when the launcher exits normally.
Reading position is not persisted. The image is a disposable test fixture.
It contains no Kindle partitions, firmware, keys or recovery data.

## Verification and boundaries

`python3 amaro.py check` exercises both the demo and the eMMC path.
It compares packed page signatures against the host renderer for up to 16
pages, compares the first two pages pixel by pixel across input and
framebuffer modes, and checks the end-of-book boundary for short books.
`python3 qemu/test_arm32.py -v` covers absent media, malformed volumes
and page data, changed DTB resources and normal startup. The
[qtest suite](tests/qtest/inklab-epd-test.c) checks command rejection,
sector number addressing, FIFO state, byte order and completion.

The model omits the second register bank, DMA, command queueing, tuning,
power and clock sequencing, dedicated eMMC hardware boot areas,
authenticated storage, Falcon BIOS and realistic timing. The ROM and
reader both use the virtual card's ordinary user data area.
