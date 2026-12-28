//! Selection for a one-attempt, RAM-only amaro32 reboot rehearsal.
//! CRCs detect damaged data. The simulator supplies all images and metadata.
#[path = "boot_once.rs"]
mod boot_once;

use boot_once::{Decision, Ticket};

#[derive(Copy, Clone, PartialEq, Eq, Debug)]
pub enum Region {
    Fallback,
    Candidate,
    Tree,
    Shelf,
}

#[derive(Copy, Clone, PartialEq, Eq, Debug)]
#[repr(u32)]
pub enum Selected {
    Candidate = 1,
    Fallback = 2,
    Parked = 3,
}

pub struct Checksums {
    pub fallback: u32,
    pub tree: u32,
    pub shelf: u32,
}

// Process four bytes at once without requiring ARM's optional CRC extension.
// Each successive table advances the reflected remainder by one zero byte.
static TABLES: [[u32; 256]; 4] = {
    let mut tables = [[0; 256]; 4];
    let mut i = 0;
    while i < 256 {
        let mut crc = i as u32;
        let mut n = 0;
        while n < 4 {
            let mut bit = 0;
            while bit < 8 {
                crc = (crc >> 1) ^ (0xedb88320 & 0u32.wrapping_sub(crc & 1));
                bit += 1;
            }
            tables[n][i] = crc;
            n += 1;
        }
        i += 1;
    }
    tables
};

pub fn crc32(words: &[u32]) -> u32 {
    let mut crc = !0u32;
    for word in words {
        // SAFETY: aligned words belonging to a fixed-size simulated RAM range.
        let word = unsafe { core::ptr::read_volatile(word) };
        let [a, b, c, d] = (crc ^ u32::from_le(word)).to_le_bytes();
        crc = TABLES[3][a as usize]
            ^ TABLES[2][b as usize]
            ^ TABLES[1][c as usize]
            ^ TABLES[0][d as usize];
    }
    !crc
}

pub fn select(
    expected: Checksums,
    ticket: Ticket,
    consume: impl FnOnce() -> Ticket,
    checksum: impl Fn(Region) -> u32,
    install: impl FnOnce(Region, u32) -> bool,
) -> (u32, Selected) {
    // The fallback and both shared inputs must be intact, even if there
    // is a valid trial. Invalidate any pending ticket on a failed check.
    let failure = if checksum(Region::Fallback) != expected.fallback {
        6
    } else if checksum(Region::Tree) != expected.tree {
        8
    } else if checksum(Region::Shelf) != expected.shelf {
        9
    } else {
        0
    };
    if failure != 0 {
        consume();
        return (failure, Selected::Parked);
    }

    let decision = boot_once::decide(ticket, consume, || checksum(Region::Candidate));
    let (source, crc, choice) = if decision == Decision::Try {
        (Region::Candidate, ticket[1], Selected::Candidate)
    } else {
        (Region::Fallback, expected.fallback, Selected::Fallback)
    };
    if !install(source, crc) {
        return (7, Selected::Parked);
    }
    (decision as u32, choice)
}

#[cfg(test)]
mod tests {
    use super::*;
    use core::cell::Cell;

    const SUM: Checksums = Checksums {
        fallback: 11,
        tree: 33,
        shelf: 44,
    };
    const TRY: Ticket = [boot_once::MAGIC, 22, !22, !boot_once::MAGIC];

    fn good(r: Region) -> u32 {
        match r {
            Region::Fallback => 11,
            Region::Candidate => 22,
            Region::Tree => 33,
            Region::Shelf => 44,
        }
    }

    #[test]
    fn crc_matches_bytewise_reference() {
        let words: [u32; 256] = core::array::from_fn(|i| (i as u32).wrapping_mul(0x9e3779b9));
        let mut crc = !0u32;
        assert_eq!(crc32(&[]), 0);
        for (i, word) in words.iter().enumerate() {
            for byte in word.to_ne_bytes() {
                crc ^= byte as u32;
                for _ in 0..8 {
                    crc = if crc & 1 != 0 {
                        0xedb88320 ^ (crc >> 1)
                    } else {
                        crc >> 1
                    };
                }
            }
            assert_eq!(crc32(&words[..=i]), !crc);
        }
    }

    #[test]
    fn no_trial_if_shared_inputs_or_fallback_damaged() {
        for (bad, reason) in [(Region::Fallback, 6), (Region::Tree, 8), (Region::Shelf, 9)] {
            for ticket in [TRY, [0; 4]] {
                let cleared = Cell::new(false);
                let outcome = select(
                    SUM,
                    ticket,
                    || {
                        cleared.set(true);
                        [0; 4]
                    },
                    |r| {
                        assert_ne!(r, Region::Candidate);
                        good(r) ^ u32::from(r == bad)
                    },
                    |_, _| panic!("unexpected install"),
                );
                assert!(cleared.get());
                assert_eq!(outcome, (reason, Selected::Parked));
            }
        }
    }

    #[test]
    fn single_attempt_then_restore_and_verify() {
        let pending = Cell::new(TRY);
        for (reason, choice, src) in [
            (5, Selected::Candidate, Region::Candidate),
            (1, Selected::Fallback, Region::Fallback),
        ] {
            let outcome = select(
                SUM,
                pending.get(),
                || {
                    pending.set([0; 4]);
                    pending.get()
                },
                |r| {
                    if r == Region::Candidate {
                        assert_eq!(src, r);
                        assert_eq!(pending.get(), [0; 4]);
                    }
                    good(r)
                },
                |r, crc| {
                    assert_eq!(src, r);
                    assert_eq!(crc, good(src));
                    assert_eq!(pending.get(), [0; 4]);
                    true
                },
            );
            assert_eq!(outcome, (reason, choice));
        }
    }

    #[test]
    fn reject_incomplete_copy_and_failed_consumption() {
        for ticket in [TRY, [0; 4]] {
            assert_eq!(
                select(SUM, ticket, || [0; 4], good, |_, _| false),
                (7, Selected::Parked)
            );
        }
        assert_eq!(
            select(
                SUM,
                TRY,
                || TRY,
                |r| {
                    assert_ne!(r, Region::Candidate);
                    good(r)
                },
                |r, crc| r == Region::Fallback && crc == SUM.fallback
            ),
            (3, Selected::Fallback)
        );
    }
}
