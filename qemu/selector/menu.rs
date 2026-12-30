//! Standalone QEMU virt guest. All boot targets are simulated.
#![no_std]
#![no_main]

use core::arch::{asm, global_asm};
use core::ptr::{read_volatile, write_volatile};

global_asm!(
    ".section .boot, \"ax\"",
    ".global _start",
    "_start:",
    "ldr sp, =__stack_top",
    "b menu",
    ".section .probe_stack, \"aw\", %nobits",
    ".space 16384",
);

const UART: *mut u32 = 0x0900_0000 as *mut u32;

fn print(text: &str) {
    for byte in text.bytes() {
        unsafe {
            while read_volatile(UART.add(6)) & 0x20 != 0 {}
            write_volatile(UART, byte.into());
        }
    }
}

fn ticks() -> u64 {
    let (lo, hi): (u32, u32);
    unsafe { asm!("isb", "mrrc p15, 0, {}, {}, c14", out(reg) lo, out(reg) hi) };
    (u64::from(hi) << 32) | u64::from(lo)
}

fn finish() -> ! {
    // ARM semihosting SYS_EXIT, ADP_Stopped_ApplicationExit.
    unsafe { asm!("svc 0x123456", in("r0") 0x18u32, in("r1") 0x20026u32, options(noreturn)) }
}

fn stock() -> ! {
    print("Kindle OS ready (simulation)\r\n");
    finish()
}

#[repr(C)]
pub struct BootInfo {
    version: u32,
    trial: u32,
}

#[no_mangle]
#[inline(never)]
pub extern "C" fn zero_entry(info: &BootInfo) -> ! {
    if info.version != 1 || info.trial != 1 || cfg!(zero_fail) {
        print("Zero startup failed\r\n");
        stock()
    }
    if cfg!(zero_hang) {
        loop {
            core::hint::spin_loop()
        }
    }
    print("Zero ready (simulation)\r\n");
    finish()
}

#[no_mangle]
extern "C" fn menu() -> ! {
    if cfg!(recovery) {
        print("Recovery boot\r\n");
        stock()
    }
    print(
        "\r\n  ZERO    /    BOOT SELECTOR    /    QEMU\r\n\
           ----------------------------------------\r\n\
           [1]  Kindle OS       default\r\n\
           [2]  Zero            try once\r\n\
           ----------------------------------------\r\n\
           Press 1 or 2. Kindle OS starts in 5s.\r\n",
    );
    let hz: u32;
    unsafe { asm!("mrc p15, 0, {}, c14, c0, 0", out(reg) hz) };
    let start = ticks();
    while ticks().wrapping_sub(start) < 5 * u64::from(hz) {
        if unsafe { read_volatile(UART.add(6)) } & 0x10 == 0 {
            match unsafe { read_volatile(UART) } as u8 {
                b'1' | b'\r' | b'\n' => stock(),
                b'2' => {
                    print("Starting Zero\r\n");
                    zero_entry(&BootInfo {
                        version: 1,
                        trial: 1,
                    })
                }
                _ => {}
            }
        }
    }
    print("Timeout\r\n");
    stock()
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    stock()
}
