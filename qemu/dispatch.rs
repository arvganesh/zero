#![no_std]
#![no_main]
//! RAM-only dispatcher for an isolated Bellatrix4 simulation. The harness
//! supplies a separate build-time header for this exact trial. CRCs detect
//! accidental corruption and do not authenticate code or establish ownership.

use core::ptr::{read_volatile, write_volatile};

#[cfg(all(cut_copy, bad_copy))]
compile_error!("choose only one simulated copy interruption");

core::arch::global_asm!(include_str!("dispatch.S"));

const BASE: usize = 0x4c00_0000;
const KERNEL_BYTES: usize = 0x30_0000;
static EXPECTED: &[u8; 512] = include_bytes!("expected.bin");

// Little-endian CRC-32, identical to zlib. The tail need not be word aligned.
static TABLE: [u32; 256] = {
    let mut t = [0; 256];
    let mut i = 0;
    while i < t.len() {
        let mut crc = i as u32;
        let mut bit = 0;
        while bit < 8 {
            crc = (crc >> 1) ^ (0xedb8_8320 & 0u32.wrapping_sub(crc & 1));
            bit += 1;
        }
        t[i] = crc;
        i += 1;
    }
    t
};

fn word(index: usize) -> u32 {
    let i = index * 4;
    u32::from_le_bytes([
        EXPECTED[i],
        EXPECTED[i + 1],
        EXPECTED[i + 2],
        EXPECTED[i + 3],
    ])
}

fn checksum(start: usize, len: usize) -> u32 {
    let mut crc = !0u32;
    for offset in 0..len {
        // SAFETY: the caller has bounded this payload within one of the
        // fixed, disjoint QEMU input or destination windows.
        let byte = unsafe { read_volatile((start + offset) as *const u8) };
        crc = (crc >> 8) ^ TABLE[(crc as u8 ^ byte) as usize];
    }
    !crc
}

fn copy(src: usize, dst: usize, len: usize) {
    // SAFETY: every address is word aligned and all lengths have been
    // checked before any copy. Only the final tail may be shorter than a word.
    unsafe {
        for i in 0..len / 4 {
            let word = read_volatile((src + i * 4) as *const u32);
            write_volatile((dst + i * 4) as *mut u32, word);
        }
        for i in (len & !3)..len {
            let byte = read_volatile((src + i) as *const u8);
            write_volatile((dst + i) as *mut u8, byte);
        }
        core::arch::asm!("dsb sy", options(nostack, preserves_flags));
    }
}

#[unsafe(no_mangle)]
extern "C" fn dispatch() -> u32 {
    let tree = word(3) as usize;
    let shelf = word(4) as usize;
    if word(0) != 0x314d_525a
        || word(1) != 1
        || word(2) as usize != KERNEL_BYTES
        || !(40..=0x8_0000).contains(&tree)
        || !(1..=0x100_0000).contains(&shelf)
        || EXPECTED[32..].iter().any(|&byte| byte != 0)
    {
        return 1;
    }
    for (i, expected) in EXPECTED.iter().enumerate() {
        // SAFETY: this 512-byte header is always inside the input window.
        if unsafe { read_volatile((BASE + i) as *const u8) } != *expected {
            return 1;
        }
    }

    // No addresses come from shared memory. Validate all three payloads
    // before the first write to any of the reader's destination windows.
    let parts = [
        (BASE + 0x10_0000, 0x4600_0000, KERNEL_BYTES, word(5)),
        (BASE + 0x08_0000, 0x4400_0000, tree, word(6)),
        (BASE + 0x40_0000, 0x4800_0000, shelf, word(7)),
    ];
    for (i, &(src, _, len, crc)) in parts.iter().enumerate() {
        if checksum(src, len) != crc {
            return 2 + i as u32;
        }
    }
    for (src, dst, len, _) in parts {
        #[cfg(cut_copy)]
        if dst == 0x4600_0000 {
            copy(src, dst, KERNEL_BYTES / 2);
            return 6;
        }
        copy(src, dst, len);
    }
    #[cfg(bad_copy)]
    {
        // SAFETY: damage only the private test copy after all three transfers.
        let entry = 0x4600_8000 as *mut u8;
        unsafe {
            write_volatile(entry, read_volatile(entry) ^ 1);
            core::arch::asm!("dsb sy", options(nostack, preserves_flags));
        }
    }
    for (_, dst, len, crc) in parts {
        if checksum(dst, len) != crc {
            return 5;
        }
    }
    0
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    // SAFETY: park without claiming completion. Only the emulator can reset.
    unsafe { core::arch::asm!("b dispatch_park", options(noreturn)) }
}
