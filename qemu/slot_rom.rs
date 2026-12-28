#![no_std]
#![no_main]
//! amaro32 simulator only. The reset vector and expected checksums are
//! baked into this ROM. All other storage is pre-seeded virtual RAM.
mod slot_logic;

use core::arch::{asm, global_asm};
use core::ptr::{read_volatile, write_volatile};
use slot_logic::{Checksums, Region, Selected, crc32};

const RECORD: *mut u32 = 0x4580_0000 as *mut u32;
const READER: usize = 0x4600_0000;
const ENTRY: usize = READER + 0x8000;
const IMAGE: usize = 3 << 20;
const WORK_END: usize = 0x47e0_0000;
const FALLBACK: usize = 0x4900_0000;
const CANDIDATE: usize = 0x4940_0000;
const CHECKSUMS: Checksums = Checksums {
    fallback: decimal(env!("ZERO_FALLBACK_CRC")),
    tree: decimal(env!("ZERO_TREE_CRC")),
    shelf: decimal(env!("ZERO_SHELF_CRC")),
};

const fn decimal(value: &str) -> u32 {
    match u32::from_str_radix(value, 10) {
        Ok(crc) => crc,
        Err(_) => panic!("Expected decimal CRC32"),
    }
}

global_asm!(include_str!("slot_entry.S"));

fn barrier() {
    // SAFETY: serialize simulated RAM writes before subsequent readback.
    unsafe { asm!("dsb sy", options(nostack, preserves_flags)) }
}

fn ticket() -> [u32; 4] {
    // SAFETY: aligned private 16-byte record in the simulator scratch area.
    core::array::from_fn(|i| unsafe { read_volatile(RECORD.add(i)) })
}

fn consume() -> [u32; 4] {
    // SAFETY: only the boot CPU uses these four words. Invalidate the
    // magic first so a reset partway through cannot replay a valid ticket.
    unsafe {
        #[cfg(cut_ticket)]
        let intact = read_volatile(RECORD) != 0;
        write_volatile(RECORD, 0);
        barrier();
        // Only a dedicated test ROM suspends invalidation here. On the
        // second boot the remaining three words must count as torn.
        #[cfg(cut_ticket)]
        if intact {
            asm!("b park", options(noreturn));
        }
        for i in 1..4 {
            write_volatile(RECORD.add(i), 0);
        }
    }
    barrier();
    ticket()
}

// SAFETY: caller must own a readable, word-aligned RAM window for this
// whole call. The only callers supply fixed addresses and sizes.
unsafe fn digest(start: usize, length: usize) -> u32 {
    crc32(unsafe { core::slice::from_raw_parts(start as *const u32, length / 4) })
}

fn checksum(region: Region) -> u32 {
    let (start, length) = match region {
        Region::Fallback => (FALLBACK, IMAGE),
        Region::Candidate => (CANDIDATE, IMAGE),
        Region::Tree => (0x4400_0000, 512 << 10),
        Region::Shelf => (0x4800_0000, 16 << 20),
    };
    // SAFETY: each fixed window belongs to this simulator. No second
    // CPU, peripheral or host task writes it during ROM execution.
    unsafe { digest(start, length) }
}

fn install(region: Region, expected: u32) -> bool {
    let source = match region {
        Region::Fallback => FALLBACK,
        Region::Candidate => CANDIDATE,
        _ => return false,
    };
    // SAFETY: disjoint aligned windows in the third simulated bank. Clear
    // private task state, stacks and DMA pages even on a warm reset. Read
    // every installed word back before permitting the sole fixed entry.
    unsafe {
        for addr in (READER + IMAGE..WORK_END).step_by(8) {
            write_volatile(addr as *mut u64, 0);
        }
        for offset in (0..IMAGE).step_by(8) {
            // In the diagnostic ROM only, interrupt the trial copy at
            // its midpoint. The fallback path is never interrupted.
            #[cfg(cut_copy)]
            if source == CANDIDATE && offset == IMAGE / 2 {
                barrier();
                asm!("b park", options(noreturn));
            }
            let value = read_volatile((source + offset) as *const u64);
            write_volatile((READER + offset) as *mut u64, value);
        }
        // A third test build changes one bit after copy and before
        // verification. It must never reach the ARM32 entry point.
        #[cfg(bad_readback)]
        {
            let word = ENTRY as *mut u64;
            write_volatile(word, read_volatile(word) ^ 1);
        }
        barrier();
        for offset in (0..IMAGE).step_by(8) {
            if read_volatile((source + offset) as *const u64)
                != read_volatile((READER + offset) as *const u64)
            {
                return false;
            }
        }
        for addr in (READER + IMAGE..WORK_END).step_by(8) {
            if read_volatile(addr as *const u64) != 0 {
                return false;
            }
        }
        digest(READER, IMAGE) == expected
    }
}

#[unsafe(no_mangle)]
extern "C" fn restore_reader() -> usize {
    // SAFETY: the four observation words after the consumed ticket are
    // separate from all inputs. Publish the selected field last.
    unsafe { write_volatile(RECORD.add(7), 0) };
    barrier();
    let (code, choice) = slot_logic::select(CHECKSUMS, ticket(), consume, checksum, install);
    unsafe {
        let count = read_volatile(RECORD.add(4));
        write_volatile(RECORD.add(4), count.saturating_add(1));
        if count == 0 {
            write_volatile(RECORD.add(5), code);
        }
        write_volatile(RECORD.add(6), code);
        // The optional Mac monitor targets the relocated reader only.
        // Publish its first sample after the complete work-area zero check
        // and before exposing the selection to the refresh thread.
        #[cfg(mac_gauge)]
        if choice == Selected::Fallback && code == 1 && count == 0 {
            const GAUGE: u32 = decimal(env!("ZERO_INITIAL_GAUGE"));
            write_volatile((READER + (4 << 20)) as *mut u32, GAUGE);
        }
        #[cfg(mac_light)]
        if choice == Selected::Fallback && code == 1 && count == 0 {
            const LIGHT: u32 = decimal(env!("ZERO_INITIAL_LIGHT"));
            write_volatile((READER + 0x400104) as *mut u32, LIGHT);
        }
        barrier();
        write_volatile(RECORD.add(7), choice as u32);
        barrier();
    }
    if choice == Selected::Parked { 0 } else { ENTRY }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    // SAFETY: stop in the standalone simulator ROM, with no device access.
    unsafe { asm!("b park", options(noreturn)) }
}
