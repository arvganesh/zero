#![no_std]
#![no_main]
//! InkLab QEMU reset ROM. Only understands the emulator's own AO5 test FIT.
use core::arch::{asm, global_asm};
use core::ptr::{read_volatile, write_volatile};

#[path = "../src/bin/ao5_fdt.rs"]
mod ao5_fdt;
#[path = "../src/bin/fdt.rs"]
mod fdt;
#[path = "../src/bin/msdc_pio.rs"]
mod msdc_pio;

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
    mov x9, #0x40400000
    mov sp, x9
    msr cptr_el2, xzr
    isb
    bl load_card
    .if {ko}
    bl start_service
    .endif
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
    mov x9, #0x40000000
    add x9, x9, #8, lsl #12
    msr elr_el2, x9
    mov w0, wzr
    mov w1, wzr                 // Amaro 5.20.3 U-Boot in QEMU
    mov w2, #0x44000000
    isb
    eret
1:  wfe
    b 1b
"#, ko = const cfg!(ko_service) as u8
);
#[cfg(ko_service)]
global_asm!(include_str!("ko/start.S"));

const KERNEL: usize = 0x4000_8000;
const DTB: usize = 0x4400_0000;
// Before entering the kernel the display stack and frame pool are unused.
const SECTOR: usize = 0x407f_f000;
const SCRATCH: usize = 0x4080_0000;
const MAX_FIT: usize = 4 * 1024 * 1024;
// SAFETY: only CPU0 runs this ROM. The sector buffer is aligned and separate.
const HOST: msdc_pio::Host = unsafe { msdc_pio::Host::new(SECTOR, false, poll) };

fn poll() -> u32 {
    let status = 0x1123_000c as *mut u32;
    for _ in 0..100_000 {
        // SAFETY: MSDC0 status, write one to clear. GIC is still off.
        let value = unsafe { read_volatile(status) };
        if value != 0 {
            unsafe { write_volatile(status, value) };
            return value;
        }
    }
    0
}

fn serial(bytes: &[u8]) {
    for &byte in bytes {
        // SAFETY: the QEMU UART at the AO5 base, before translation.
        unsafe {
            while read_volatile(0x1100_2014 as *const u32) & 32 == 0 {}
            write_volatile(0x1100_2000 as *mut u32, u32::from(byte));
        }
    }
}

fn stop(reason: &[u8]) -> ! {
    serial(b"ROM ERROR ");
    serial(reason);
    serial(b"\n");
    // SAFETY: simulated board's PSCI system-off, CPU0 only.
    unsafe { asm!("smc #0", "2: wfe", "b 2b", in("x0") 0x84000008u64, options(noreturn)) }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    stop(b"internal")
}

fn read_sector(lba: u32, dst: &mut [u8]) {
    if dst.len() != 512 || !HOST.read_sector(lba) {
        stop(b"read");
    }
    // SAFETY: the caller supplies one separate 512-byte destination.
    unsafe { core::ptr::copy_nonoverlapping(SECTOR as *const u8, dst.as_mut_ptr(), 512) };
}

fn le32(bytes: &[u8], pos: usize) -> u32 {
    u32::from_le_bytes(bytes[pos..pos + 4].try_into().unwrap())
}

fn load_fit(buf: &mut [u8]) -> &[u8] {
    let capacity = HOST.init().unwrap_or_else(|| stop(b"card"));
    if capacity != msdc_pio::BOOK_SECTORS {
        stop(b"partition");
    }
    let mut mbr = [0; 512];
    read_sector(0, &mut mbr);
    let books = le32(&mbr, 454);
    let size = le32(&mbr, 458);
    let lba = le32(&mbr, 470);
    let blocks = le32(&mbr, 474);
    if !mbr.starts_with(msdc_pio::BOOK_MARKER)
        || mbr[510..] != [0x55, 0xaa]
        || mbr[450] != 0x0c
        || mbr[466] != 0xda
        || books == 0
        || size == 0
        || books.checked_add(size).is_none_or(|end| end > lba)
        || blocks == 0
        || blocks as usize > buf.len() / 512
        || lba.checked_add(blocks).is_none_or(|end| end > capacity)
    {
        stop(b"partition");
    }
    read_sector(lba, &mut buf[..512]);
    let total = fdt::word(buf, 4).unwrap();
    if fdt::word(buf, 0) != Some(0xd00dfeed) || total < 40 || total > blocks as usize * 512 {
        stop(b"header");
    }
    for i in 1..total.div_ceil(512) {
        read_sector(lba + i as u32, &mut buf[i * 512..(i + 1) * 512]);
    }
    &buf[..total]
}

// Accidental corruption check, no authenticity claim.
fn crc32(data: &[u8]) -> u32 {
    let mut crc = !0u32;
    for &b in data {
        crc ^= u32::from(b);
        for _ in 0..8 {
            crc = (crc >> 1) ^ (0xedb88320 & 0u32.wrapping_sub(crc & 1));
        }
    }
    !crc
}

// Only the names, types and destinations of this machine's own test image
// are supported. No redirection of a copy or entry address from disk.
const EXPECTED: &[(&str, &str, &[u8])] = &[
    ("/configurations", "default", b"inklab-qemu\0"),
    ("/configurations/inklab-qemu", "kernel", b"inklab\0"),
    ("/configurations/inklab-qemu", "fdt", b"ao5\0"),
    ("/images/inklab", "type", b"kernel\0"),
    ("/images/inklab", "arch", b"arm\0"),
    ("/images/inklab", "compression", b"none\0"),
    ("/images/inklab", "os", b"inklab\0"),
    ("/images/inklab", "load", &(KERNEL as u32).to_be_bytes()),
    ("/images/inklab", "entry", &(KERNEL as u32).to_be_bytes()),
    ("/images/inklab/hash-1", "algo", b"crc32\0"),
    ("/images/ao5", "type", b"flat_dt\0"),
    ("/images/ao5", "arch", b"arm\0"),
    ("/images/ao5", "compression", b"none\0"),
    ("/images/ao5", "load", &(DTB as u32).to_be_bytes()),
    ("/images/ao5/hash-1", "algo", b"crc32\0"),
];

fn contents(fit: &[u8]) -> Option<(&[u8], &[u8])> {
    // The outer emulator container must never reserve guest memory.
    fdt::reservations(fit, |_, _| None)?;
    let mut seen = 0u32;
    let mut parts = [None; 4];
    fdt::walk(fit, |path, key, value| {
        for (i, &(node, name, expected)) in EXPECTED.iter().enumerate() {
            if node.as_bytes() == path && name.as_bytes() == key {
                if value != expected || seen & (1 << i) != 0 {
                    return None;
                }
                seen |= 1 << i;
                return Some(());
            }
        }
        let index = match (path, key) {
            (b"/images/inklab", b"data") => 0,
            (b"/images/ao5", b"data") => 1,
            (b"/images/inklab/hash-1", b"value") => 2,
            (b"/images/ao5/hash-1", b"value") => 3,
            _ => return Some(()),
        };
        if parts[index].replace(value).is_some() {
            return None;
        }
        Some(())
    })?;
    if seen != (1 << EXPECTED.len()) - 1 {
        return None;
    }
    let (kernel, dtb) = (parts[0]?, parts[1]?);
    if !(4..=0x402fffc0 - KERNEL).contains(&kernel.len()) || !(40..=0x80000).contains(&dtb.len()) {
        return None;
    }
    if parts[2]? != crc32(kernel).to_be_bytes() {
        stop(b"kernel CRC");
    }
    if parts[3]? != crc32(dtb).to_be_bytes() {
        stop(b"DTB CRC");
    }
    if ao5_fdt::validate(dtb).is_none() {
        stop(b"AO5 resources");
    }
    Some((kernel, dtb))
}

#[unsafe(no_mangle)]
extern "C" fn load_card() {
    // SAFETY: MMU and caches are off, only CPU0 is active. Scratch resides
    // wholly inside the first RAM bank and is disjoint from all destinations.
    let scratch = unsafe { core::slice::from_raw_parts_mut(SCRATCH as *mut u8, MAX_FIT) };
    let fit = load_fit(scratch);
    let (kernel, dtb) = contents(fit).unwrap_or_else(|| stop(b"FIT"));
    let used = fit.len().next_multiple_of(512);
    unsafe {
        core::ptr::copy_nonoverlapping(kernel.as_ptr(), KERNEL as *mut u8, kernel.len());
        core::ptr::copy_nonoverlapping(dtb.as_ptr(), DTB as *mut u8, dtb.len());
        scratch[..used].fill(0);
        core::ptr::write_bytes(SECTOR as *mut u8, 0, 512);
    }
    serial(b"PASS ROM eMMC FIT ARM32 AO5 DTB\n");
}
