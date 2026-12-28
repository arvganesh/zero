# Paperwhite AO5 hardware observations

Source: the owner's live Kindle, first MTP dump, captured by PW7Dump.
The first read ran as framework. Its iomem addresses are all zero.
Use the matching boot log lines below for independent checks.
The raw log and DTB stay out of the source package because they may
contain device identifiers or boot parameters.

| Item | Live observation |
|---|---|
| Model | MT8113 Bellatrix device for AO5 |
| CPU | MIDR 0x410fd034, two CPUs online, MPIDRs 0x80000000 and 0x80000001 |
| Execution | Stock Linux runs in ARM32. The CPU advertises LPAE, NEON and VFPv4. Stock Linux has CONFIG_ARM_LPAE disabled. Zero uses LPAE in QEMU. |
| RAM | 0x40000000–0x7fffffff, 1 GiB, highmem starts at 0x70000000 |
| GICv3 | 256 SPIs, 16 PPIs, redistributors 0x0c080000 and 0x0c0a0000 |
| Timer | 13 MHz virtual architected timer |
| UART0 | ttyS0, ST16650V2, MMIO 0x11002000, base baud 1625000. Linux IRQ 166 is a virtual IRQ number. |
| Storage | DG4016 eMMC, 8-bit non-removable bus, Linux falcon_blk, ten partitions. The [QEMU card](storage.md) uses its own layout. |
| Touch | [FocalTech 0x5452](touch.md) at I²C2 address 0x38, GPIO 15, coordinates 0..1272 and 0..1696 |

## Stock Linux test

The on-device test reported `5.15.41-lab126 armv7l` and read the embedded
configuration through `/proc/config.gz`. It explicitly reported
`# CONFIG_KEXEC is not set` and `# CONFIG_ARM_LPAE is not set`.
The running kernel lacks the standard ARM kexec system call.
The report did not provide values for KEXEC_FILE or KEXEC_CORE.
A missing watchdog timeout file leaves the firmware handoff state unknown.

The [eMMC inventory](ao5-emmc.csv) covers the ten Linux-visible partitions
in the 15,758,000,128-byte user area. Each sector represents 512 bytes.
The [storage comparison](storage.md) identifies the overlaps with QEMU.
These measurements establish neither the contents of every partition
nor a restore procedure.

## Live hardware map

The second read returned an 86,144-byte FDT v17 from /sys/firmware/fdt and
an unmasked /proc/iomem. [Live physical map](ao5-live.csv) and
[stock physical map](ao5-stock.csv) agree on 109 of 110 reg ranges.
The live display pipeline occupies 0x44600000–0x455fffff (16 MiB).
The firmware package reserves 18 MiB. This comparison covers the exported
ranges, not every property.

The live tree adds two header reservations outside the device nodes.
The CSV lists them separately as `header-reserved`, for 112 rows in total.
End addresses in this table and the CSV are exclusive.

| Start | End | Meaning |
|---|---|---|
| 0x44000000 | 0x44015000 | 86,016 bytes at the DTB address |
| 0x44080000 | 0x44326600 | Matches the stock /chosen initrd bounds |

The captured blob extends to 0x44015080, **128 bytes beyond the first
reservation**. We keep all 86,144 bytes intact and set aside the full
512 KiB up to the initrd start for the tree. This is a conservative
emulator layout. The reason for the size difference is unknown.
Zero leaves the stock initrd region unused.

QEMU exposes four RAM banks matching the running Linux resource map.
The end addresses here are inclusive.

| Start | End |
|---|---|
| 0x40000000 | 0x42ffffff |
| 0x43500000 | 0x445fffff |
| 0x45600000 | 0x5effffff |
| 0x5f400000 | 0x7fffffff |

The emulator leaves the three no-map holes inaccessible as a development
guard. Real hardware can have special owners for these regions.
The mapped crash-log reservations at 0x44400000–0x445fffff remain
reserved by convention. Never treat the four banks as free memory.
In particular, the running stock kernel code occupies 0x40008000–0x40ffffff
and overlaps the guest's image, stacks and frame pool. ARM32 also
uses a 4 MiB staging area at 0x41000000 for the [HWTCON model](hwtcon.md). Driver stacks and state occupy 0x41800000–0x41dfffff. The QEMU ELF assumes a
fresh machine. Do not load it over the running OS.
