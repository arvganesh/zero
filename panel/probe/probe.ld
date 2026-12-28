ENTRY(_start)
SECTIONS {
    . = 0x40080000;
    .text : { KEEP(*(.boot)) *(.text .text.*) }
    .rodata : { *(.rodata .rodata.*) }
    .data : { *(.data .data.*) *(.got .got.*) }
    .bss (NOLOAD) : { *(.bss .bss.*) }
    ASSERT(. < 0x40700000, "probe data overlaps stack")
    /DISCARD/ : { *(.eh_frame*) *(.ARM.exidx*) *(.ARM.extab*) *(.comment*) }
}
