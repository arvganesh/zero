ENTRY(_start)
SECTIONS {
    . = 0x40080000;
    .text : { KEEP(*(.boot)) *(.text .text.*) }
    .rodata : { *(.rodata .rodata.*) }
    ASSERT(. < 0x40200000, "text exceeds shared read-only block")
    . = 0x40200000;
    .data : { *(.data .data.*) *(.got .got.*) }
    .bss (NOLOAD) : { *(.bss .bss.*) }
    ASSERT(. < 0x40300000, "kernel data overlaps kernel stack")
    /DISCARD/ : { *(.eh_frame*) *(.comment*) }
}
