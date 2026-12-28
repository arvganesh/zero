#![no_std]
#![no_main]
//! QEMU amaro32 only. The loader supplies a separate ARM32 trial and reader.
mod boot_once;
#[allow(dead_code)]
#[path = "../src/journal.rs"]
mod journal;

use boot_once::{Decision, Ticket};
use core::arch::{asm, global_asm};
use core::ptr::{read_volatile, write_volatile};

const REQUEST: *mut u32 = 0x40007000 as *mut u32;
const READER: u32 = 0x40008000;
const TRIAL: u32 = 0x45800000;

global_asm!(
    r#"
    .section .text.reset,"ax"
    .global _start
_start:
    msr daifset, #15
    mrs x9, CurrentEL
    cmp x9, #8
    b.ne 1f
    mrs x9, mpidr_el1
    tst x9, #255
    b.ne 1f
    mov x9, #0x40000000
    add sp, x9, #6, lsl #12
    msr cptr_el2, xzr
    isb
    bl choose_entry
    dsb sy
    ic iallu
    dsb sy
    isb
    msr hcr_el2, xzr
    msr cntvoff_el2, xzr
    mov x9, #3
    msr cnthctl_el2, x9
    mov x9, #0x1d3
    msr spsr_el2, x9
    msr elr_el2, x0
    mov w0, wzr
    mov w1, wzr
    mov w2, #0x44000000
    isb
    eret
1:  wfe
    b 1b
"#
);

fn request() -> Ticket {
    // SAFETY: The QEMU harness owns this aligned 16-byte RAM record. No
    // other CPU or device accesses it before the EL2 trampoline finishes.
    core::array::from_fn(|index| unsafe { read_volatile(REQUEST.add(index)) })
}

fn consume() -> Ticket {
    // SAFETY: Private scratch RAM. Invalidate the leading word first and
    // complete the writes before checking all four words again.
    unsafe {
        write_volatile(REQUEST, 0);
        asm!("dsb sy", options(nostack));
        for i in 1..4 {
            write_volatile(REQUEST.add(i), 0);
        }
        asm!("dsb sy", options(nostack));
    }
    request()
}

#[unsafe(no_mangle)]
extern "C" fn choose_entry() -> u32 {
    let decision = boot_once::decide(request(), consume, || {
        // SAFETY: Fixed 80 KiB guest window from the validated test layout.
        // No address, extent or entry point comes from the request.
        let image = unsafe { core::slice::from_raw_parts(TRIAL as *const u8, 0x14000) };
        journal::crc32(image)
    });
    // SAFETY: These separate scratch words are sampled after VM exit. They
    // describe the trial but never influence the choice of entry point.
    unsafe {
        let count = read_volatile(REQUEST.add(4));
        write_volatile(REQUEST.add(4), count.saturating_add(1));
        if count == 0 {
            write_volatile(REQUEST.add(5), decision as u32);
        }
        write_volatile(REQUEST.add(6), decision as u32);
    }
    if decision == Decision::Try {
        TRIAL
    } else {
        READER
    }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    loop {
        core::hint::spin_loop();
    }
}
