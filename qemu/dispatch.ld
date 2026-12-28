ENTRY(_start)
SECTIONS {
    . = 0x45800000;
    .text : { KEEP(*(.boot)) *(.text .text.*) }
    ASSERT(_start == 0x45800000 && dispatch_park == 0x45800100, "wrong dispatcher entry or park")
    .rodata : { *(.rodata .rodata.*) *(.data.rel.ro .data.rel.ro.*) }
    .data : { *(.data .data.*) *(.got .got.*) }
    .bss : { *(.bss .bss.*) }
    ASSERT(SIZEOF(.bss) == 0 && SIZEOF(.data) == 0, "dispatcher must have no mutable globals")
    ASSERT(. <= 0x45810000, "dispatcher overlaps stack")
    .stack 0x45810000 (NOLOAD) : { KEEP(*(.dispatch_stack)) __stack_top = .; }
    ASSERT(SIZEOF(.stack) == 0xf000 && __stack_top == 0x4581f000, "unexpected dispatcher stack")
    /DISCARD/ : { *(.eh_frame*) *(.comment*) }
}
