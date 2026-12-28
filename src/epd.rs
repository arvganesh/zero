//! Inklab EPD device MMIO interface.
//! Device address: 0x090c_0000 (VIRT_INKLAB_EPD in QEMU virt).

use core::ptr::{read_volatile, write_volatile};

/// Base MMIO address of the inklab-epd device in the virt machine.
pub const BASE: usize = 0x090c_0000;

/// Poll budget per submission, independent of the emulated device clock.
pub const MAX_POLLS: u32 = 10_000_000;

/// Register offsets in 32-bit words (multiply by 4 for byte addresses).
#[allow(dead_code)]
mod off {
    pub const FB_ADDR_LO: usize = 0;
    pub const FB_ADDR_HI: usize = 1;
    pub const FB_SIZE: usize = 0x08 / 4;
    pub const CONTROL: usize = 0x0C / 4;
    pub const STATUS: usize = 0x10 / 4;
    pub const WIDTH: usize = 0x14 / 4;
    pub const HEIGHT: usize = 0x18 / 4;
    pub const SYNTHETIC_NS: usize = 0x1C / 4;
    pub const TICKS: usize = 0x20 / 4;
    pub const COUNT: usize = 0x24 / 4;
}

const CONTROL: usize = off::CONTROL;
const STATUS: usize = off::STATUS;
const TICKS: usize = off::TICKS;

const CTRL_SUBMIT: u32 = 1 << 0;
const STAT_BUSY: u32 = 1 << 0;

fn reg(offset: usize) -> *mut u32 {
    (BASE + offset * 4) as *mut u32
}

/// Write the framebuffer physical address (low and high 32 bits).
///
/// # Safety
/// Caller must ensure the address points to a valid, pinned guest-physical buffer.
pub unsafe fn set_fb_addr(addr: u64) {
    // SAFETY: caller guarantees addr is a valid, pinned guest-physical address.
    unsafe {
        write_volatile(reg(off::FB_ADDR_LO), addr as u32);
        write_volatile(reg(off::FB_ADDR_HI), (addr >> 32) as u32);
    }
}

/// Read the geometry of the mapped QEMU display.
pub fn geometry() -> (usize, usize) {
    // SAFETY: the submitting task maps both device registers read-only or RW.
    unsafe {
        (
            read_volatile(reg(off::WIDTH)) as usize,
            read_volatile(reg(off::HEIGHT)) as usize,
        )
    }
}

/// Set the framebuffer size in bytes.
pub fn set_fb_size(bytes: u32) {
    unsafe { write_volatile(reg(off::FB_SIZE), bytes) };
}

/// Submit the current framebuffer to the pipeline. Does NOT wait.
pub fn submit() {
    // SAFETY: complete prior framebuffer and register stores before the
    // ARM guest rings the doorbell. Keep the compiler memory clobber.
    #[cfg(any(target_arch = "aarch64", target_arch = "arm"))]
    unsafe {
        core::arch::asm!("dsb st", options(nostack, preserves_flags));
    }
    unsafe { write_volatile(reg(CONTROL), CTRL_SUBMIT) };
}

/// True while a submission is in flight.
pub fn busy() -> bool {
    unsafe { read_volatile(reg(STATUS)) & STAT_BUSY != 0 }
}

/// Read the low 32 bits of the free-running virtual microsecond counter.
pub fn ticks() -> u32 {
    unsafe { read_volatile(reg(TICKS)) }
}

/// Wait for idle and return the virtual time, panicking if the poll budget expires.
pub fn wait_done() -> u32 {
    for _ in 0..MAX_POLLS {
        if !busy() {
            return ticks();
        }
        core::hint::spin_loop();
    }
    panic!("inklab-epd stuck busy")
}
