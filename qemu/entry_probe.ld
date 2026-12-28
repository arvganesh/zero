ENTRY(_start)
SECTIONS {
    . = 0x40008000;
    .text : { KEEP(*(.boot)) *(.text .text.*) }
    .rodata : { *(.rodata .rodata.*) *(.data.rel.ro .data.rel.ro.*) }
    .data : { *(.data .data.*) *(.got .got.*) }
    .bss : { *(.bss .bss.*) }
    ASSERT(SIZEOF(.bss) == 0 && SIZEOF(.data) == 0, "probe must have no mutable globals")
    ASSERT(. <= 0x40014000, "probe overlaps stack")
    .stack 0x40014000 (NOLOAD) : { KEEP(*(.probe_stack)) __stack_top = .; }
    ASSERT(SIZEOF(.stack) == 16384 && __stack_top == 0x40018000, "unexpected probe stack")
    /DISCARD/ : { *(.eh_frame*) *(.comment*) }
}
