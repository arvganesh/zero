//! Shared QEMU MSDC0 PIO, polled in the reset ROM and IRQ-driven in the guest.
use core::ptr::{read_volatile, write_volatile};

// Ordinary book images are disposable 16 GiB QEMU fixtures.
pub const BOOK_SECTORS: u32 = 32 * 1024 * 1024;
pub const BOOK_MARKER: &[u8] = b"InkLab QEMU disk only - never flash to a Kindle";

const BASE: usize = 0x1123_0000;
const READY: u32 = 1 << 8;
const DONE: u32 = 1 << 12;
const ERRORS: u32 = (1 << 9) | (1 << 14);
fn write(offset: usize, value: u32) {
    // SAFETY: the reset ROM and MSDC service each map the controller.
    unsafe { write_volatile((BASE + offset) as *mut u32, value) }
}

fn read(offset: usize) -> u32 {
    // SAFETY: same mapping as write().
    unsafe { read_volatile((BASE + offset) as *const u32) }
}

pub struct Host {
    buffer: usize,
    irq: bool,
    acknowledge: fn() -> u32,
}

impl Host {
    /// # Safety
    /// The aligned buffer must remain reserved for 512 bytes. Callers must
    /// serialize controller access and consume each sector before the next.
    pub const unsafe fn new(buffer: usize, irq: bool, acknowledge: fn() -> u32) -> Self {
        Self {
            buffer,
            irq,
            acknowledge,
        }
    }
    pub fn read_sector(&self, lba: u32) -> bool {
        self.command(17, lba, 1).is_some()
    }
    fn command(&self, cmd: u32, arg: u32, response: u32) -> Option<u32> {
        let data = matches!(cmd, 8 | 17);
        let flags = if data { (512 << 16) | (1 << 11) } else { 0 };
        write(0x50, u32::from(data));
        write(0x38, arg);
        write(0x34, cmd | (response << 7) | flags);
        let status = (self.acknowledge)();
        if status & (READY | ERRORS) != READY {
            return None;
        }
        if data {
            // The emulator makes a fresh 128-byte FIFO window available as
            // each previous one is drained. The host fixes the destination.
            for i in 0..128 {
                if read(0x14) & 255 < 4 {
                    return None;
                }
                // SAFETY: aligned destination in the 512-byte sector buffer.
                unsafe { write_volatile((self.buffer as *mut u32).add(i), read(0x1c)) };
            }
            if (self.acknowledge)() != DONE {
                return None;
            }
        }
        Some(read(0x40))
    }

    pub fn init(&self) -> Option<u32> {
        write(0, 4);
        write(0, 9);
        if read(0) & 0x84 != 0x80 {
            return None;
        }
        write(0x14, 1 << 31);
        write(0x0c, u32::MAX);
        write(0x10, if self.irq { READY | DONE | ERRORS } else { 0 });
        self.command(0, 0, 0)?;
        let ocr = self.command(1, 0x40ff_8000, 3)?;
        if ocr & 0xc000_0000 != 0xc000_0000 {
            return None;
        }
        self.command(2, 0, 2)?; // CID
        self.command(3, 1 << 16, 1)?; // RCA 1
        self.command(9, 1 << 16, 2)?; // CSD
        self.command(7, 1 << 16, 7)?;
        self.command(8, 0, 1)?; // EXT_CSD
        // SAFETY: EXT_CSD bytes 212..216 in the completed little-endian sector.
        Some(unsafe { read_volatile((self.buffer + 212) as *const u32) })
    }
}
