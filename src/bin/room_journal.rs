//! Native reading state. The guest validates and selects both copies itself.
//! Ordinary journals use the Mac for block I/O. The high-RAM reader can
//! instead keep its own pairs across simulated warm resets. The sim-journal
//! build also supports a dedicated virtual sector device for cold restarts.
use super::*;
use inklab::journal::{Block, Snapshot, encode, recover};

#[cfg(feature = "sim-journal")]
#[path = "room_nvm.rs"]
mod nvm;

pub(super) struct Journal {
    key: [u8; 32],
    counts: Anchor,
    // Confirmed state in interactive mode. Legacy replay records emissions.
    last: Cell<Snapshot>,
}

// One in-flight request per reader. The gauge occupies the first word
// in the private reader bank. This word is shared only with the host.
const ACK: *mut u32 = (inklab::RAM_BASE + 0x040_0010) as *mut u32;
const REJECTED: u32 = 1 << 31;

fn wait_for_commit(device: &Reader, sequence: u32) -> Result<(), &'static str> {
    let start = device.ticks();
    let deadline = 3 * device.frequency();
    loop {
        // SAFETY: aligned shared word in mapped reader RAM below the stack.
        // Only the Mac writes it between request and reply.
        let response = unsafe { core::ptr::read_volatile(ACK) };
        if response != 0 {
            return match response {
                n if n == sequence => Ok(()),
                n if n == (sequence | REJECTED) => Err("storage"),
                _ => Err("sequence"),
            };
        }
        if device.ticks().wrapping_sub(start) >= deadline {
            return Err("timeout");
        }
        core::hint::spin_loop();
    }
}

fn snapshot(state: &State, generation: u64) -> Snapshot {
    let mut marks = [[0; 3]; MAX_MARKS];
    marks[..state.saved].copy_from_slice(&state.marks[..state.saved]);
    Snapshot {
        generation,
        page: state.p as u16,
        size: state.size as u8,
        opened: state.opened,
        dark: state.dark,
        saved: state.saved as u8,
        marks,
    }
}

// The slot ROM retains this noncacheable bank across warm resets. Only
// the high-RAM reader can access it. It does not survive a loss of RAM.
#[cfg(feature = "high-ram")]
mod retained {
    use super::*;

    fn barrier() {
        // SAFETY: complete all earlier volatile stores before publication.
        unsafe { core::arch::asm!("dsb sy", options(nostack, preserves_flags)) };
    }

    fn address(id: usize, slot: usize, word: usize) -> *mut u32 {
        assert!(id < 32 && slot < 2 && word < 128);
        core::ptr::without_provenance_mut(crate::RETAINED_BASE + id * 1024 + slot * 512 + word * 4)
    }

    pub(super) fn read(id: usize) -> [Block; 2] {
        let mut pair = [[0; 512]; 2];
        for (slot, block) in pair.iter_mut().enumerate() {
            for (word, bytes) in block.chunks_exact_mut(4).enumerate() {
                // SAFETY: address checks the aligned word is in the reader's bank.
                let value = unsafe { core::ptr::read_volatile(address(id, slot, word)) };
                bytes.copy_from_slice(&value.to_le_bytes());
            }
        }
        pair
    }

    fn store(id: usize, slot: usize, word: usize, bytes: [u8; 4]) {
        // SAFETY: address checks the bounds. This task is the only writer.
        unsafe { core::ptr::write_volatile(address(id, slot, word), u32::from_le_bytes(bytes)) };
    }

    pub(super) fn commit(
        journal: &Journal,
        device: &mut Reader,
        id: usize,
        next: &Snapshot,
        block: &Block,
    ) -> Result<(), &'static str> {
        let last = journal.last.get();
        let slot = (last.generation & 1) as usize;
        let before = read(id);
        let expected = (last.generation != 0).then_some(last);
        if recover(&before, &journal.key, journal.counts) != Ok(expected) {
            return Err("changed");
        }
        let first = last.generation == 0;
        if first {
            // Even a reset during a retry must leave a recognizable prefix
            // of generation one. Erase any torn first write in reverse.
            for word in (0..128).rev() {
                if before[0][word * 4..word * 4 + 4] != [0; 4] {
                    store(id, slot, word, [0; 4]);
                    barrier();
                }
            }
        } else {
            // Invalidate the older slot before replacing its payload. The
            // other slot remains intact until the next confirmed save.
            store(id, slot, 0, [0; 4]);
            barrier();
        }
        let (words, _) = block.as_chunks::<4>();
        for (word, &bytes) in words.iter().enumerate().skip(usize::from(!first)) {
            store(id, slot, word, bytes);
            if word == 15 {
                barrier();
                // Retained payload reached 64 bytes.
            } else if first {
                barrier();
            }
        }
        if !first {
            barrier();
            store(id, slot, 0, words[0]);
            barrier();
        }
        let after = read(id);
        if after[slot] != *block
            || after[1 - slot] != before[1 - slot]
            || recover(&after, &journal.key, journal.counts) != Ok(Some(*next))
        {
            return Err("readback");
        }
        journal.last.set(*next);
        let _ = writeln!(
            device,
            "JOURNAL retained book={} generation={}",
            id + 1,
            next.generation
        );
        // Retained readback confirmed.
        Ok(())
    }
}

impl Journal {
    fn load(header: &Record, state: &State, local: Option<(usize, &Record)>) -> Option<Self> {
        if &header[..8] != b"INKROOM1" || &header[4096..4104] != b"ZEROPAIR" {
            return None;
        }
        let counts = loc(&header[12..]);
        let key = header[4104..4136].try_into().ok()?;
        let (blocks, _) = header[4136..].as_chunks::<512>();
        let pair: &[Block; 2] = blocks[..2].try_into().ok()?;
        #[cfg(feature = "high-ram")]
        let saved;
        #[cfg(feature = "high-ram")]
        let pair = if let Some((id, index)) = local {
            if key == [0; 32] || pair != &[[0; 512]; 2] {
                return None;
            }
            saved = match &index[128..137] {
                b"ZERORAMJ1" => retained::read(id),
                #[cfg(feature = "sim-journal")]
                b"ZERONVM01" => nvm::load(id, index).ok()?,
                _ => return None,
            };
            &saved
        } else {
            pair
        };
        #[cfg(not(feature = "high-ram"))]
        if local.is_some() {
            return None;
        }
        let last = recover(pair, &key, counts)
            .ok()?
            .unwrap_or_else(|| snapshot(state, 0));
        Some(Self {
            key,
            counts,
            last: Cell::new(last),
        })
    }

    fn emit(
        &self,
        device: &mut Reader,
        id: usize,
        state: &State,
        shelf: &Shelf<'_>,
    ) -> Result<(), &'static str> {
        let last = self.last.get();
        let mut next = snapshot(state, last.generation);
        if last == next || state.read_only {
            return Ok(());
        }
        next.generation = last.generation.checked_add(1).ok_or("generation")?;
        let block = encode(&next, &self.key, self.counts).map_err(|_| "rejected")?;
        #[cfg(feature = "high-ram")]
        if &shelf.index[128..137] == b"ZERORAMJ1" {
            return retained::commit(self, device, id, &next, &block);
        }
        #[cfg(feature = "sim-journal")]
        if &shelf.index[128..137] == b"ZERONVM01" {
            return nvm::commit(self, device, id, shelf.index, &next, &block);
        }
        let sequence = &shelf.sequence;
        let mut hex = [0; 1024];
        const DIGITS: &[u8; 16] = b"0123456789abcdef";
        for (pair, byte) in hex.chunks_exact_mut(2).zip(block) {
            pair[0] = DIGITS[usize::from(byte >> 4)];
            pair[1] = DIGITS[usize::from(byte & 15)];
        }
        let payload = core::str::from_utf8(&hex).map_err(|_| "encoding")?;
        if let Some(seq) = sequence.get() {
            if seq == 0 || seq >= REJECTED {
                return Err("sequence");
            }
            // SAFETY: no outstanding request. Clear the previous response
            // before the first byte of the next frame can reach the host.
            unsafe { core::ptr::write_volatile(ACK, 0) };
            writeln!(device, "ZEROJNL2 {seq} {id} {payload}").map_err(|_| "serial")?;
            wait_for_commit(device, seq)?;
            sequence.set(Some(seq + 1));
        } else {
            writeln!(device, "ZEROJNL1 {id} {payload}").map_err(|_| "serial")?;
        }
        self.last.set(next);
        Ok(())
    }
}

impl Shelf<'_> {
    pub(in super::super) fn commit_journal(
        &self,
        device: &mut Reader,
        id: usize,
        state: &State,
    ) -> Result<(), &'static str> {
        if !cfg!(feature = "sim-read-only")
            && let Some(journal) = &self.journals[id]
        {
            journal.emit(device, id, state, self)?;
        }
        Ok(())
    }

    pub(super) fn restore_journals(&mut self, device: &mut Reader, states: &mut [State]) {
        // This profile acknowledges saves only through its dedicated device.
        // A missing binding must never select a legacy serial or warm-RAM writer.
        #[cfg(feature = "sim-live-journal")]
        if &self.index[128..137] != b"ZERONVM01" {
            for (id, state) in states.iter_mut().enumerate() {
                state.read_only = true;
                let _ = writeln!(device, "JOURNAL unavailable book={}", id + 1);
            }
            return;
        }
        #[cfg(feature = "sim-read-only")]
        let local = {
            let _ = writeln!(device, "JOURNAL read-only snapshot books={}", states.len());
            if &self.index[128..137] != b"ZEROVIEW1" {
                return;
            }
            false
        };
        #[cfg(not(feature = "sim-read-only"))]
        let local = match &self.index[128..137] {
            b"ZEROACK01" => {
                self.sequence.set(Some(1));
                false
            }
            b"ZEROPAIRS" => false,
            b"ZERORAMJ1" | b"ZERONVM01" => true,
            _ => return,
        };
        // Check all identities before adopting any state. Two copies of
        // one edition cannot unambiguously own separate local pairs.
        let mut keys = [[0; 32]; 32];
        for (id, state) in states.iter().enumerate() {
            let mut header = [0; 8192];
            self.journals[id] = self
                .book(id)
                .and_then(|volume| volume.record(1, &mut header))
                .and_then(|_| {
                    keys[id].copy_from_slice(&header[4104..4136]);
                    Journal::load(&header, state, local.then_some((id, self.index)))
                });
        }
        for (id, state) in states.iter_mut().enumerate() {
            if (local || cfg!(feature = "sim-read-only"))
                && keys[..self.count]
                    .iter()
                    .filter(|&&key| key == keys[id])
                    .count()
                    != 1
            {
                self.journals[id] = None;
            }
            if let Some(current) = &self.journals[id] {
                let last = current.last.get();
                state.p = last.page.into();
                state.size = last.size.into();
                state.opened = last.opened;
                state.dark = last.dark;
                state.saved = last.saved.into();
                state.marks = last.marks;
                let generation = last.generation;
                if generation != 0 {
                    let _ = writeln!(
                        device,
                        "JOURNAL recovered book={} generation={generation}",
                        id + 1
                    );
                }
                state.read_only = cfg!(feature = "sim-read-only") || generation == u64::MAX;
            } else {
                state.read_only = true;
            }
            if state.read_only && (!cfg!(feature = "sim-read-only") || self.journals[id].is_none())
            {
                let _ = writeln!(device, "JOURNAL unavailable book={}", id + 1);
            }
        }
    }
}

#[cfg(all(
    feature = "sim-read-only",
    any(feature = "sim-journal", feature = "bellatrix-mdp")
))]
compile_error!("sim-read-only requires the diskless amaro32 reader");

#[cfg(feature = "sim-read-only")]
#[used]
static SNAPSHOT_BUILD: [u8; 16] = *b"ZERO-SIM-VIEW-01";
