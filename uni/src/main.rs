#![no_std]
#![no_main]
//! Single EL1 address space on the QEMU virt board. No scheduler or SVC round trip.
use core::{
    arch::{asm, global_asm},
    fmt::{self, Write},
    hint::black_box,
    panic::PanicInfo,
};
pub use inklab::{Frames, Page, SIZE, cache, packed, render, sample};
mod direct {
    include!(concat!(env!("OUT_DIR"), "/direct.rs"));
}
use direct::{Device, PING, PONG, benchmark, consume};

global_asm!(include_str!("boot.S"));

const BLOCK: u64 = 1 | (3 << 8) | (1 << 10) | (1 << 11);
const XN: u64 = 3 << 53;
const RO: u64 = 1 << 7;
const _: () = assert!(inklab::BYTES <= 8 * 1024 * 1024);

#[repr(C, align(4096))]
struct Maps {
    root: [u64; 512],
    ram: [u64; 512],
}

static mut MAPS: Maps = Maps {
    root: [0; 512],
    ram: [0; 512],
};

#[unsafe(no_mangle)]
extern "C" fn boot() -> ! {
    // SAFETY: QEMU loads and zeroes BSS. This single masked core creates
    // both tables once before enabling identity translation and the caches.
    unsafe {
        let ptr = &raw mut MAPS;
        let maps = &mut *ptr;
        maps.root[0] = BLOCK | XN | 4;
        maps.root[1] = maps.ram.as_ptr() as u64 | 3;
        maps.ram[0] = 0x40000000 | BLOCK | RO;
        maps.ram[1] = 0x40200000 | BLOCK | XN;
        for i in 4..8 {
            maps.ram[i] = (0x40000000 + (i as u64) * 0x200000) | BLOCK | XN;
        }
        // Same TCR, MAIR, 2 MiB blocks, cache and counter settings as micro.
        asm!(
            "msr ttbr0_el1, {root}",
            "msr mair_el1, {mair}",
            "msr tcr_el1, {tcr}",
            "dsb sy",
            "isb",
            "mrs x9, sctlr_el1",
            "orr x9,x9,#1",
            "orr x9,x9,#4",
            "orr x9,x9,#0x1000",
            "msr sctlr_el1,x9",
            "isb",
            root=in(reg) ((maps.root.as_ptr() as u64)|(1<<48)),
            mair=in(reg) 0x04ffu64, tcr=in(reg) 0x803519u64,
            out("x9") _,
            options(nostack),
        );
    }
    let mut d = Direct;
    // SAFETY: fixed reserved frame pool, disjoint from image and stack.
    let frames = unsafe { &mut *(0x40800000 as *mut Frames) };
    // Short calls may fit inside one timer tick. A separate batched timing
    // retains aggregate counts without changing the shared per-call probe.
    for _ in 0..32 {
        assert_eq!(d.submit_with_frame(PING, frames), PONG);
    }
    let start = d.ticks();
    for _ in 0..8192 {
        assert_eq!(d.submit_with_frame(PING, frames), PONG);
    }
    let elapsed = d.ticks() - start;
    let _ = writeln!(
        d,
        "BATCH op=ping count=8192 ticks={elapsed} hz={}",
        inklab::frequency()
    );
    benchmark(&mut d, frames).expect("console");
    let _ = writeln!(d, "DONE uni");
    // SAFETY: PSCI SYSTEM_OFF for this QEMU virt VM only.
    unsafe { asm!("hvc #0",in("x0")0x84000008u64,options(noreturn)) }
}

struct Direct;
impl Write for Direct {
    fn write_str(&mut self, s: &str) -> fmt::Result {
        for b in s.bytes() {
            // SAFETY: PL011 TX is identity mapped as device memory on virt.
            unsafe { (0x09000000 as *mut u8).write_volatile(b) }
        }
        Ok(())
    }
}

#[inline(never)]
fn display(ticket: u8, frames: &Frames) -> u64 {
    black_box(consume(black_box(ticket), black_box(frames)).expect("valid ticket"))
}
impl Device for Direct {
    fn ticks(&self) -> u64 {
        inklab::counter()
    }
    fn frequency(&self) -> u64 {
        inklab::frequency()
    }
    fn submit(&mut self, _ticket: u8) -> u64 {
        unreachable!("direct calls require a borrowed frame")
    }
    fn submit_with_frame(&mut self, ticket: u8, frames: &Frames) -> u64 {
        display(ticket, frames)
    }
}
#[panic_handler]
fn panic(_: &PanicInfo) -> ! {
    // SAFETY: fail closed through the EL1 fault vector.
    unsafe { asm!("brk #0", options(noreturn)) }
}
