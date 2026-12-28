#![no_std]
#![no_main]
//! QEMU-only reset path for a generated ext4 card. All memory placements,
//! media limits, image sizes and reference CRCs are fixed at ROM build time.
//! No card command writes storage. No file field supplies a load address.
use core::arch::{asm, global_asm};
use core::ptr::{read_volatile, write_volatile};

#[path = "../src/ao5_gpt.rs"]
mod ao5_gpt;
mod boot_once;
#[allow(dead_code)]
#[path = "../src/journal.rs"]
mod journal;
#[allow(dead_code)]
#[path = "../src/bin/msdc_pio.rs"]
mod msdc_pio;
#[allow(dead_code)]
mod slot_logic;
mod user_ext4;

global_asm!(include_str!("slot_entry.S"));

const RECORD: *mut u32 = 0x4580_0000 as *mut u32;
const BUFFER: usize = 0x4580_1000;
const ACTIVE: usize = 0x4600_0000;
const ENTRY: usize = ACTIVE + 0x8000;
const IMAGE: usize = 3 << 20;
const STAGE: usize = 0x4640_0000;
const WORK_END: usize = 0x47e0_0000;
const SHELF: usize = 0x4800_0000;
const CAPACITY: usize = 16 << 20;
const RESIDENT: usize = 0x4900_0000;
const LIBRARY: usize = 0x4940_0000;
const FIRST: u32 = 6_897_680;
const END: u32 = 30_777_311;
const TREE_CRC: u32 = number(env!("ZERO_TREE_CRC"));
const RESIDENT_CRC: u32 = number(env!("ZERO_FALLBACK_CRC"));
const LIBRARY_CRC: u32 = number(env!("ZERO_LIBRARY_CRC"));
const SHELF_CRC: u32 = number(env!("ZERO_SHELF_CRC"));
const READER_CRC: u32 = number(env!("ZERO_READER_CRC"));
const FILE_CRC: u32 = number(env!("ZERO_FILE_CRC"));
const LENGTH: usize = number(env!("ZERO_FILE_SIZE")) as usize;
const _: () = assert!(
    LENGTH >= IMAGE + 12288
        && LENGTH <= IMAGE + CAPACITY
        && LENGTH % 8192 == 4096
        && STAGE + LENGTH <= WORK_END
);
const fn number(s: &str) -> u32 {
    match u32::from_str_radix(s, 10) {
        Ok(n) => n,
        Err(_) => panic!("Invalid ROM input"),
    }
}

// SAFETY: Only the simulator boot CPU uses the single aligned PIO buffer.
// The 96 KiB ROM stack and the reader's memory do not touch this page.
const HOST: msdc_pio::Host = unsafe { msdc_pio::Host::new(BUFFER, false, poll) };
fn poll() -> u32 {
    let status = 0x1123_000c as *mut u32;
    for _ in 0..100_000 {
        // SAFETY: fixed QEMU MSDC interrupt status register, write one to clear.
        unsafe {
            let bits = read_volatile(status);
            if bits != 0 {
                write_volatile(status, bits);
                return bits;
            }
        }
    }
    0
}

fn sector(lba: u32) -> Option<[u8; 512]> {
    // Defense in depth. Even a bad filesystem offset cannot reach p1..p9,
    // the p10 prefix or the power-of-two backing store past the card.
    if !(ao5_gpt::metadata_sector(lba) || (FIRST..END).contains(&lba)) || !HOST.read_sector(lba) {
        return None;
    }
    // SAFETY: copy the completed sector before allowing a new transfer.
    Some(unsafe { read_volatile(BUFFER as *const [u8; 512]) })
}

fn load() -> Result<(), u32> {
    if HOST.init() != Some(ao5_gpt::SECTORS) {
        return Err(20);
    }
    if !ao5_gpt::validate(ao5_gpt::SECTORS, |lba| {
        if !ao5_gpt::metadata_sector(lba) {
            return None;
        }
        let data = sector(lba)?;
        (lba != 0 || data.starts_with(msdc_pio::BOOK_MARKER)).then_some(data)
    }) {
        return Err(21);
    }
    // SAFETY: this private staging region is part of the future reader's
    // work area, separate from the entry point, rescue images and ROM stack.
    let output = unsafe { core::slice::from_raw_parts_mut(STAGE as *mut u8, LENGTH) };
    if !user_ext4::load(
        |relative| {
            if relative >= END - FIRST {
                return None;
            }
            sector(FIRST + relative)
        },
        output,
    ) {
        return Err(22);
    }
    barrier();
    // SAFETY: LENGTH is bounded and aligned at compile time.
    if unsafe { digest(STAGE, LENGTH) } != FILE_CRC {
        return Err(23);
    }
    Ok(())
}

fn barrier() {
    // SAFETY: order RAM stores before the next simulated boot phase.
    unsafe { asm!("dsb sy", options(nostack, preserves_flags)) }
}

// SAFETY: caller supplies only aligned, fixed-size windows in owned QEMU RAM.
unsafe fn digest(start: usize, length: usize) -> u32 {
    slot_logic::crc32(unsafe { core::slice::from_raw_parts(start as *const u32, length / 4) })
}

fn install(trial: bool) -> bool {
    let (code, books, size, expected) = if trial {
        (STAGE, STAGE + IMAGE, LENGTH - IMAGE, READER_CRC)
    } else {
        (RESIDENT, LIBRARY, IMAGE, RESIDENT_CRC)
    };
    // SAFETY: neither source aliases ACTIVE or SHELF. The entire staging
    // region is erased after both copies, including on a failed file read.
    unsafe {
        for i in (0..IMAGE).step_by(8) {
            write_volatile(
                (ACTIVE + i) as *mut u64,
                read_volatile((code + i) as *const u64),
            );
            #[cfg(interrupt_install)]
            if trial && i + 8 == IMAGE / 2 {
                barrier();
                asm!("b park", options(noreturn));
            }
        }
        for i in (0..CAPACITY).step_by(8) {
            let value = if i < size {
                read_volatile((books + i) as *const u64)
            } else {
                0
            };
            write_volatile((SHELF + i) as *mut u64, value);
        }
        for addr in (ACTIVE + IMAGE..WORK_END).step_by(8) {
            write_volatile(addr as *mut u64, 0);
        }
        barrier();
        let expected_shelf = if trial {
            SHELF_CRC
        } else {
            number(env!("ZERO_RESCUE_SHELF_CRC"))
        };
        digest(ACTIVE, IMAGE) == expected
            && digest(SHELF, CAPACITY) == expected_shelf
            && (ACTIVE + IMAGE..WORK_END)
                .step_by(8)
                .all(|p| read_volatile(p as *const u64) == 0)
    }
}

fn ticket() -> [u32; 4] {
    // SAFETY: fixed boot request in ROM-owned scratch.
    core::array::from_fn(|i| unsafe { read_volatile(RECORD.add(i)) })
}

fn consume() -> [u32; 4] {
    // SAFETY: invalidate the marker before clearing the rest of the ticket.
    unsafe {
        write_volatile(RECORD, 0);
        barrier();
        for i in 1..4 {
            write_volatile(RECORD.add(i), 0);
        }
    }
    barrier();
    ticket()
}

fn select() -> (u32, u32) {
    let request = ticket();
    // No card access without a consumed, matching request. The ROM checks
    // its resident reader, shelf and DTB even when a trial is requested.
    let decision = boot_once::decide(request, consume, || FILE_CRC);
    // SAFETY: the simulator preloads all three immutable ranges.
    if unsafe {
        digest(RESIDENT, IMAGE) != RESIDENT_CRC
            || digest(LIBRARY, IMAGE) != LIBRARY_CRC
            || digest(0x4400_0000, 512 << 10) != TREE_CRC
    } {
        return (24, 3);
    }
    let status = if decision == boot_once::Decision::Try {
        load().err().unwrap_or(decision as u32)
    } else {
        decision as u32
    };
    let trial = status == boot_once::Decision::Try as u32;
    if !install(trial) {
        return (25, 3);
    }
    (status, if trial { 1 } else { 2 })
}

#[unsafe(no_mangle)]
extern "C" fn restore_reader() -> usize {
    let (status, choice) = select();
    // SAFETY: the observation words are disjoint from the ticket and PIO buffer.
    unsafe {
        let count = read_volatile(RECORD.add(4));
        write_volatile(RECORD.add(4), count.saturating_add(1));
        if count == 0 {
            write_volatile(RECORD.add(5), status);
        }
        write_volatile(RECORD.add(6), status);
        barrier();
        write_volatile(RECORD.add(7), choice);
        barrier();
    }
    if choice == 3 { 0 } else { ENTRY }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    // SAFETY: remain in the ROM and never enter an incomplete reader.
    unsafe { asm!("b park", options(noreturn)) }
}
