//! Synchronous, simulator-only sector I/O. The synthetic controller has
//! exactly 64 journal slots. No command accepts a disk address or DMA pointer.
use super::*;
use crate::irq32::barrier;

const BASE: usize = 0x110f_f000;
const MAGIC: u32 = 0x314d_564e;
const INDEX: usize = 4;
const COMMAND: usize = 8;
const STATUS: usize = 12;
const IDENTITY: usize = 0x20;
const DATA: usize = 0x200;
const READ: u32 = 1;
const WRITE_AND_FLUSH: u32 = 2;

fn read(offset: usize) -> u32 {
    // SAFETY: all offsets are aligned words in the synthetic device page
    // mapped only for the sim-journal reader. Missing media reads as magic 0.
    unsafe { core::ptr::read_volatile((BASE + offset) as *const u32) }
}

fn write(offset: usize, value: u32) {
    // SAFETY: same fixed page as read(). The reader is the sole owner.
    unsafe { core::ptr::write_volatile((BASE + offset) as *mut u32, value) }
}

fn select(id: usize, slot: usize) -> Result<(), &'static str> {
    if id >= 32 || slot >= 2 {
        return Err("storage");
    }
    let address = (2 * id + slot) as u32;
    barrier();
    write(INDEX, address);
    barrier();
    if read(INDEX) != address {
        return Err("storage");
    }
    Ok(())
}

fn command(op: u32) -> Result<(), &'static str> {
    barrier();
    write(COMMAND, op);
    barrier();
    // Completion is synchronous. A failed write may have changed the medium.
    // Do not retry until a new boot has inspected the two copies.
    if read(STATUS) != 1 {
        return Err("storage");
    }
    barrier();
    Ok(())
}

pub(super) fn load(id: usize, index: &Record) -> Result<[Block; 2], &'static str> {
    let identity = &index[144..176];
    if identity == [0; 32] || read(0) != MAGIC {
        return Err("storage");
    }
    for (word, expected) in identity.chunks_exact(4).enumerate() {
        if read(IDENTITY + word * 4).to_le_bytes() != expected {
            return Err("storage");
        }
    }
    let mut pair = [[0; 512]; 2];
    for (slot, block) in pair.iter_mut().enumerate() {
        select(id, slot)?;
        command(READ)?;
        for (word, bytes) in block.chunks_exact_mut(4).enumerate() {
            bytes.copy_from_slice(&read(DATA + word * 4).to_le_bytes());
        }
    }
    Ok(pair)
}

pub(super) fn commit(
    journal: &Journal,
    device: &mut Reader,
    id: usize,
    index: &Record,
    next: &Snapshot,
    block: &Block,
) -> Result<(), &'static str> {
    let last = journal.last.get();
    let slot = (last.generation & 1) as usize;
    let before = load(id, index)?;
    let expected = (last.generation != 0).then_some(last);
    if recover(&before, &journal.key, journal.counts) != Ok(expected) {
        return Err("changed");
    }

    select(id, slot)?;
    let (words, _) = block.as_chunks::<4>();
    for (word, &bytes) in words.iter().enumerate() {
        write(DATA + word * 4, u32::from_le_bytes(bytes));
    }
    command(WRITE_AND_FLUSH)?;

    let after = load(id, index).map_err(|_| "readback")?;
    if after[slot] != *block
        || after[1 - slot] != before[1 - slot]
        || recover(&after, &journal.key, journal.counts) != Ok(Some(*next))
    {
        return Err("readback");
    }
    journal.last.set(*next);
    let _ = writeln!(
        device,
        "JOURNAL durable book={} generation={}",
        id + 1,
        next.generation
    );
    Ok(())
}
