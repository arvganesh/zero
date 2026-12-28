/* The offline supervisor links each placement independently. */
ENTRY(test_caller)
SECTIONS {
    . = PROBE_BASE;
    .text : { KEEP(*(.caller)) KEEP(*(.boot)) *(.text .text.*) }
    .rodata : { *(.rodata .rodata.*) *(.data.rel.ro .data.rel.ro.*) }
    .data : { *(.data .data.*) *(.got .got.*) }
    .bss : { *(.bss .bss.*) }
    ASSERT(SIZEOF(.bss) == 0 && SIZEOF(.data) == 0, "no mutable globals")
    ASSERT(. <= PROBE_BASE + 0x14000, "probe overlaps lower guard")
    .stack PROBE_BASE + 0x18000 (NOLOAD) : { KEEP(*(.probe_stack)) __stack_top = .; }
    ASSERT(SIZEOF(.stack) == 16384 && __stack_top == PROBE_BASE + 0x1c000, "unexpected probe stack")
    /DISCARD/ : { *(.eh_frame*) *(.comment*) }
}
