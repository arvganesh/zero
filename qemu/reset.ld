ENTRY(_start)
SECTIONS {
    . = 0;
    .text : { KEEP(*(.text.reset)) *(.text .text.*) }
    .rodata : { *(.rodata .rodata.*) *(.data.rel.ro .data.rel.ro.*) }
    .data : { *(.data .data.*) *(.got .got.*) }
    .bss : { *(.bss .bss.*) }
    ASSERT(SIZEOF(.bss) == 0, "reset ROM must have no writable state")
    ASSERT(. <= 0x10000, "AO5 reset ROM larger than 64 KiB")
    /DISCARD/ : { *(.eh_frame*) *(.comment*) }
}
