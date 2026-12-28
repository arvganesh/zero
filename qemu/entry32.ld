ENTRY(_start)
SECTIONS {
    . = 0x40000000;
    .text : { KEEP(*(.text.entry)) *(.text .text.*) }
    ASSERT(. <= 0x40008000, "EL2 stub overlaps ARM32 entry")
    /DISCARD/ : { *(.eh_frame*) *(.comment*) }
}
