ENTRY(_start)
SECTIONS {
    /* ARM32 supplies the same absolute symbol used by its startup probes. */
    ram_base = 0x40000000 + (DEFINED(ARM32) ? __zero_ram_delta : 0);
    ASSERT(ram_base == 0x40000000 || ram_base == 0x46000000, "invalid RAM base")
    . = ram_base + (DEFINED(ARM32) ? 0x8000 : 0x80000);
    .text : { KEEP(*(.boot)) *(.text .text.*) }
    .rodata : { *(.rodata .rodata.*) }
    ASSERT(. < ram_base + 0x200000, "text exceeds shared read-only block")
    . = ram_base + 0x200000;
    .data : { *(.data .data.*) *(.got .got.*) }
    .bss (NOLOAD) : ALIGN(16) {
        __bss_start = .;
        *(.bss .bss.*)
        . = ALIGN(16);
        __bss_end = .;
    }
    /* One privileged cache line below the kernel stack. Kept outside BSS
       so the stackless terminal handler can commit independently of Rust. */
    __zero_fault_record = ram_base + 0x2fffc0;
    ASSERT(. <= (DEFINED(ARM32) ? __zero_fault_record : ram_base + 0x300000), "kernel data exceeds private area")
    /DISCARD/ : { *(.eh_frame*) *(.comment*) }
}
