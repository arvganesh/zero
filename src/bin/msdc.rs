//! Read-only PIO MSDC0 subset for the AO5 QEMU board.
use super::irq32::{eoi, wait_irq};
use core::arch::asm;
use core::ptr::{read_volatile, write_volatile};

use super::msdc_pio::Host;
const IRQ: u32 = 32 + 20;
const BASE: usize = 0x1123_0000;
const INIT: u32 = u32::MAX;
// Last page of the shared frame region, beyond the renderer's frame pool.
const BUFFER: usize = 0x40ff_f000;
const _: () = assert!(0x4080_0000 + inklab::BYTES <= BUFFER);

// SAFETY: the storage task serializes requests, BUFFER is outside the frame pool.
const HOST: Host = unsafe { Host::new(BUFFER, true, acknowledge) };

fn acknowledge() -> u32 {
    assert_eq!(wait_irq(), IRQ);
    // SAFETY: storage driver's interrupt status register, write one to clear.
    let reg = (BASE + 0xc) as *mut u32;
    let status = unsafe { read_volatile(reg) };
    unsafe { write_volatile(reg, status) };
    eoi(IRQ);
    status
}

pub(super) fn storage_service(lba: u32, _generation: u32) -> u32 {
    // SAFETY: dedicated storage driver page, zeroed on boot and restart.
    let sectors = unsafe { &mut *(0x41c0_0000 as *mut u32) };
    if lba == INIT || *sectors == 0 {
        *sectors = HOST.init().unwrap_or(0);
    }
    if lba == INIT {
        return *sectors;
    }
    // Check every request in the isolated driver, including after a restart.
    // The inspector never follows a sector number supplied by a disk header.
    #[cfg(feature = "ao5-inspect")]
    let allowed = *sectors == inklab::ao5_gpt::SECTORS && inklab::ao5_gpt::metadata_sector(lba);
    #[cfg(not(feature = "ao5-inspect"))]
    let allowed = *sectors == super::msdc_pio::BOOK_SECTORS && lba < *sectors;
    u32::from(allowed && HOST.read_sector(lba))
}

fn request(lba: u32) -> u32 {
    // Only read-only requests reach this endpoint. Retry a service restart
    // once, always with the original LBA. Zero denotes unavailable storage.
    for _ in 0..2 {
        let result: u32;
        // SAFETY: SVC 6 accepts a sector number, with a fixed result buffer.
        unsafe {
            asm!("svc #6", inout("r0") lba => result, out("r1") _, out("r2") _, options(nostack))
        }
        if result != u32::MAX {
            return result;
        }
    }
    0
}

pub fn sectors() -> u32 {
    request(INIT)
}

pub fn sector(lba: u32) -> Option<[u8; 512]> {
    if lba == INIT || request(lba) != 1 {
        return None;
    }
    // SAFETY: no subsequent SVC can overwrite the result during this copy.
    Some(unsafe { read_volatile(BUFFER as *const [u8; 512]) })
}
