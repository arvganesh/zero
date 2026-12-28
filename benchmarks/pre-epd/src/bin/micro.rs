#![no_std]
#![no_main]
//! QEMU virt only. Two cooperating EL0 tasks, one synchronous IPC endpoint.
use core::{
    arch::{asm, global_asm},
    fmt::{self, Write},
    panic::PanicInfo,
};
use inklab::{Device, Frames, benchmark, consume};

global_asm!(include_str!("switch.S"));

const FRAMES: *mut Frames = 0x4080_0000 as *mut Frames;
const _: () = assert!(inklab::BYTES <= 8 * 1024 * 1024);
const USER_RW: u64 = 1 << 6;
const RO: u64 = 1 << 7;
const XN: u64 = 3 << 53;
const BLOCK: u64 = 1 | (3 << 8) | (1 << 10) | (1 << 11); // inner-shareable, AF, non-global

#[repr(C, align(4096))]
struct Maps {
    root: [u64; 512],
    ram: [u64; 512],
}
impl Maps {
    const fn empty() -> Self {
        Self {
            root: [0; 512],
            ram: [0; 512],
        }
    }

    fn init(&mut self, reader: bool) -> u64 {
        self.root[0] = BLOCK | XN | 4; // device memory, EL1 only (PL011)
        self.root[1] = self.ram.as_ptr() as u64 | 3;
        self.ram[0] = 0x4000_0000 | BLOCK | USER_RW | RO; // shared immutable image
        self.ram[1] = 0x4020_0000 | BLOCK | XN; // private kernel
        let stack = if reader { 2 } else { 3 };
        self.ram[stack] = (0x4000_0000 + ((stack as u64) << 21)) | BLOCK | XN | USER_RW;
        for i in 4..8 {
            self.ram[i] = (0x4000_0000 + ((i as u64) << 21))
                | BLOCK
                | XN
                | USER_RW
                | if reader { 0 } else { RO };
        }
        self.root.as_ptr() as u64 | (if reader { 1 } else { 2 } << 48)
    }
}

// Layout shared with switch.S. x0 is the message, delivered to the peer directly.
#[repr(C, align(16))]
struct Context {
    peer: u64,
    table: u64,
    pc: u64,
    sp: u64,
    status: u64,
    fpcr: u64,
    fpsr: u64,
    reserved: u64,
    x: [u64; 30],
    q: [u128; 32],
}
const _: () = assert!(core::mem::offset_of!(Context, q) == 304);
impl Context {
    const fn empty() -> Self {
        Self {
            peer: 0,
            table: 0,
            pc: 0,
            sp: 0,
            status: 0,
            fpcr: 0,
            fpsr: 0,
            reserved: 0,
            x: [0; 30],
            q: [0; 32],
        }
    }
}
static mut TABLES: [Maps; 2] = [Maps::empty(), Maps::empty()];
static mut TASKS: [Context; 2] = [Context::empty(), Context::empty()];

#[unsafe(no_mangle)]
extern "C" fn boot() -> ! {
    // SAFETY: single CPU, interrupts masked, only boot initializes these objects.
    // QEMU's ELF loader zeroes the BSS. Addresses are identity mapped.
    unsafe {
        let table_ptr = &raw mut TABLES;
        let tables = &mut *table_ptr;
        let task_ptr = &raw mut TASKS;
        let tasks = &mut *task_ptr;
        for i in 0..2 {
            tasks[i].peer = (&raw const tasks[1 - i]) as u64;
            tasks[i].table = tables[i].init(i == 0);
            tasks[i].pc = if i == 0 {
                reader as usize
            } else {
                display as usize
            } as u64;
            tasks[i].sp = if i == 0 { 0x4060_0000 } else { 0x4080_0000 };
            tasks[i].status = 0x3c0; // EL0t with interrupts masked
        }
        asm!("b enter", in("x0") &tasks[0], options(noreturn));
    }
}

fn exchange(mut message: u64) -> u64 {
    // SAFETY: the vector saves the register file and swaps only x0, including an
    // implicit compiler memory barrier for the producer/consumer ownership transfer.
    unsafe { asm!("svc #0",inout("x0") message,options(nostack)) }
    message
}

struct Reader;
impl Write for Reader {
    fn write_str(&mut self, s: &str) -> fmt::Result {
        for byte in s.bytes() {
            // SAFETY: console syscall takes one byte, x0..x2 scratch.
            unsafe {
                asm!("svc #1",inout("x0") u64::from(byte)=>_,out("x1") _,out("x2") _,options(nostack))
            }
        }
        Ok(())
    }
}
impl Device for Reader {
    fn ticks(&self) -> u64 {
        inklab::counter()
    }
    fn frequency(&self) -> u64 {
        inklab::frequency()
    }
    fn submit(&mut self, slot: u8) -> u64 {
        exchange(slot as u64)
    }
}

extern "C" fn reader() -> ! {
    let mut device = Reader;
    let _ = writeln!(device, "PASS EL0 translation checks");
    // SAFETY: sole writer of identity mapped RAM. The reader is suspended for
    // the entire lifetime of each display borrow.
    benchmark(&mut device, unsafe { &mut *FRAMES }).expect("console");
    let _ = writeln!(device, "DONE micro");
    // SAFETY: final poweroff syscall.
    unsafe { asm!("svc #2", options(noreturn)) }
}

extern "C" fn display(mut slot: u64) -> ! {
    loop {
        assert!(slot <= 255);
        // SAFETY: mapped read-only while the producer is blocked.
        let hash = consume(slot as u8, unsafe { &*FRAMES }).expect("valid ticket");
        slot = exchange(hash);
    }
}

#[panic_handler]
fn panic(_: &PanicInfo) -> ! {
    // SAFETY: invalid syscall or EL1 exception goes to the fail-stop vector.
    unsafe { asm!("brk #0", options(noreturn)) }
}
