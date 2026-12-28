//! One book's native reading state, alternating between two 512-byte slots.
//! The caller owns I/O and must increment the recovered generation without
//! wrapping. CRC-32 detects accidental corruption and provides no authentication.

pub type Block = [u8; 512];
const MAGIC: &[u8; 8] = b"ZEROJNL1";
const MARKS: usize = 54;
const CHECKSUM: usize = 508;

#[derive(Copy, Clone, Eq, PartialEq, Debug)]
pub struct Snapshot {
    pub generation: u64,
    pub page: u16,
    pub size: u8,
    pub opened: bool,
    pub dark: bool,
    pub saved: u8,
    pub marks: [[u16; 3]; 48],
}

#[derive(Copy, Clone, Eq, PartialEq, Debug)]
pub enum Error {
    InvalidSnapshot,
    Corrupt,
    Nonconsecutive,
}

/// CRC-32 in the same format as zlib.crc32, shared with the RAM shelf.
pub fn crc32(bytes: &[u8]) -> u32 {
    const TABLE: [u32; 256] = {
        let mut table = [0; 256];
        let mut i = 0;
        while i < table.len() {
            let mut c = i as u32;
            let mut bit = 0;
            while bit < 8 {
                c = (c >> 1) ^ (0xedb8_8320 & 0u32.wrapping_sub(c & 1));
                bit += 1;
            }
            table[i] = c;
            i += 1;
        }
        table
    };
    let mut crc = !0u32;
    for &b in bytes {
        crc = (crc >> 8) ^ TABLE[(crc as u8 ^ b) as usize];
    }
    !crc
}

fn valid(value: &Snapshot, counts: [u16; 3]) -> bool {
    let Some(&pages) = counts.get(value.size as usize) else {
        return false;
    };
    let Some(marks) = value.marks.get(..value.saved as usize) else {
        return false;
    };
    value.generation != 0
        && !counts.contains(&0)
        && (1..=pages).contains(&value.page)
        && marks.iter().all(|mark| {
            mark.iter()
                .zip(counts)
                .all(|(page, max)| (1..=max).contains(page))
        })
}

/// Encode only active bookmarks. Removed bookmarks and padding are always zero.
/// Odd generations belong in slot 0 and even generations in slot 1.
pub fn encode(value: &Snapshot, key: &[u8; 32], counts: [u16; 3]) -> Result<Block, Error> {
    if !valid(value, counts) {
        return Err(Error::InvalidSnapshot);
    }
    let mut block = [0; 512];
    block[..8].copy_from_slice(MAGIC);
    block[8..16].copy_from_slice(&value.generation.to_le_bytes());
    block[16..48].copy_from_slice(key);
    block[48..50].copy_from_slice(&value.page.to_le_bytes());
    block[50] = value.size;
    block[51] = u8::from(value.opened);
    block[52] = u8::from(value.dark);
    block[53] = value.saved;
    let pages = value.marks[..value.saved as usize].iter().flatten();
    for (dst, page) in block[MARKS..].chunks_exact_mut(2).zip(pages) {
        dst.copy_from_slice(&page.to_le_bytes());
    }
    let crc = crc32(&block[..CHECKSUM]);
    block[CHECKSUM..].copy_from_slice(&crc.to_le_bytes());
    Ok(block)
}

fn canonical(block: &Block) -> bool {
    let saved = block[53];
    let end = MARKS + usize::from(saved) * 6;
    block[50] <= 2
        && block[51] <= 1
        && block[52] <= 1
        && saved <= 48
        && block[end..CHECKSUM].iter().all(|&b| b == 0)
}

fn decode(block: &Block, slot: u64, key: &[u8; 32], counts: [u16; 3]) -> Option<Snapshot> {
    let generation = u64::from_le_bytes(block[8..16].try_into().ok()?);
    let saved = block[53];
    let end = MARKS + usize::from(saved) * 6;
    if &block[..8] != MAGIC
        || generation % 2 == slot
        || &block[16..48] != key
        || !canonical(block)
        || block[CHECKSUM..] != crc32(&block[..CHECKSUM]).to_le_bytes()
    {
        return None;
    }
    let mut value = Snapshot {
        generation,
        page: u16::from_le_bytes([block[48], block[49]]),
        size: block[50],
        opened: block[51] == 1,
        dark: block[52] == 1,
        saved,
        marks: [[0; 3]; 48],
    };
    let pages = value.marks.iter_mut().flatten();
    for (dst, src) in pages.zip(block[MARKS..end].chunks_exact(2)) {
        *dst = u16::from_le_bytes([src[0], src[1]]);
    }
    valid(&value, counts).then_some(value)
}

// A first write can leave just a prefix in slot 0. Never treat an intact
// foreign record or a recognizable later generation as a fresh journal.
fn empty_or_torn_first(block: &Block, key: &[u8; 32]) -> bool {
    let Some(last) = block.iter().rposition(|&b| b != 0) else {
        return true;
    };
    let generation = 1u64.to_le_bytes();
    let identity = MAGIC.iter().chain(&generation).chain(key);
    if !canonical(block) || !identity.zip(&block[..=last]).all(|(a, b)| a == b) {
        return false;
    }
    let expected = crc32(&block[..CHECKSUM]).to_le_bytes();
    let present = (last + 1).saturating_sub(CHECKSUM);
    block[CHECKSUM..] != expected && block[CHECKSUM..CHECKSUM + present] == expected[..present]
}

/// Select the newest complete snapshot, or None for an empty journal or
/// interrupted first save. An error leaves no safe choice of slot to write.
pub fn recover(
    slots: &[Block; 2],
    key: &[u8; 32],
    counts: [u16; 3],
) -> Result<Option<Snapshot>, Error> {
    if counts.contains(&0) {
        return Err(Error::InvalidSnapshot);
    }
    let a = decode(&slots[0], 0, key, counts);
    let b = decode(&slots[1], 1, key, counts);
    match (a, b) {
        (Some(a), Some(b)) => {
            if a.generation.abs_diff(b.generation) != 1 {
                return Err(Error::Nonconsecutive);
            }
            Ok(Some(if a.generation > b.generation { a } else { b }))
        }
        (Some(value), None) | (None, Some(value)) => Ok(Some(value)),
        (None, None) if slots[1] == [0; 512] && empty_or_torn_first(&slots[0], key) => Ok(None),
        (None, None) => Err(Error::Corrupt),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const KEY: [u8; 32] = [0x42; 32];
    const COUNTS: [u16; 3] = [0x156, 0x234, 0x345];
    const BLANK: Block = [0; 512];

    fn sample(generation: u64) -> Snapshot {
        let mut marks = [[0; 3]; 48];
        marks[0] = [1, 2, 3];
        marks[1] = COUNTS;
        Snapshot {
            generation,
            page: 0x123,
            size: 2,
            opened: true,
            dark: false,
            saved: 2,
            marks,
        }
    }

    fn block(generation: u64) -> Block {
        encode(&sample(generation), &KEY, COUNTS).unwrap()
    }

    fn read(slots: [Block; 2]) -> Result<Option<Snapshot>, Error> {
        recover(&slots, &KEY, COUNTS)
    }

    #[test]
    fn wire_matches_little_endian_and_zlib() {
        assert_eq!(crc32(b"123456789"), 0xcbf4_3926);
        let bytes = block(0x0102_0304_0506_0708);
        assert_eq!(&bytes[..8], b"ZEROJNL1");
        assert_eq!(&bytes[8..16], &[8, 7, 6, 5, 4, 3, 2, 1]);
        assert_eq!(&bytes[16..48], &KEY);
        assert_eq!(&bytes[48..54], &[0x23, 1, 2, 1, 0, 2]);
        assert_eq!(
            &bytes[54..66],
            &[1, 0, 2, 0, 3, 0, 0x56, 1, 0x34, 2, 0x45, 3]
        );
        assert!(bytes[66..508].iter().all(|&b| b == 0));
        // Independent struct.pack + zlib.crc32 fixture.
        assert_eq!(&bytes[508..], &[0x54, 0xf2, 0x6d, 0x35]);
    }

    #[test]
    fn capacity_and_deleted_bookmarks() {
        for size in 0..3 {
            let mut s = sample(1);
            s.size = size;
            s.page = COUNTS[size as usize];
            s.opened = false;
            s.dark = true;
            s.marks = [COUNTS; 48];
            for saved in 0..=48 {
                s.saved = saved;
                let bytes = encode(&s, &KEY, COUNTS).unwrap();
                assert!(bytes[54 + 6 * saved as usize..508].iter().all(|&b| b == 0));
                let mut expected = s;
                expected.marks[saved as usize..].fill([0; 3]);
                assert_eq!(read([bytes, BLANK]), Ok(Some(expected)));
            }
        }
    }

    #[test]
    fn invalid_state_cannot_be_saved() {
        let invalid = |s| assert_eq!(encode(&s, &KEY, COUNTS), Err(Error::InvalidSnapshot));
        let s = sample(1);
        invalid(sample(0));
        invalid(Snapshot { size: 3, ..s });
        invalid(Snapshot { saved: 49, ..s });
        invalid(Snapshot { page: 0, ..s });
        for (i, &max) in COUNTS.iter().enumerate() {
            invalid(Snapshot {
                size: i as u8,
                page: max + 1,
                ..s
            });
            let mut counts = COUNTS;
            counts[i] = 0;
            assert!(encode(&s, &KEY, counts).is_err());
            assert!(recover(&[BLANK; 2], &KEY, counts).is_err());
            for page in [0, max + 1] {
                let mut bad = s;
                bad.marks[1][i] = page;
                invalid(bad);
            }
        }
    }

    #[test]
    fn recomputed_crc_does_not_excuse_malformed_records() {
        for (offset, byte) in [
            (0, 0),
            (8, 0),
            (16, 0),
            (49, 4),
            (50, 3),
            (51, 2),
            (52, 2),
            (53, 49),
            (53, 255),
            (54, 0),
            (56, 0),
            (58, 0),
            (60, 0x57),
            (62, 0x35),
            (64, 0x46),
            (66, 1),
            (342, 1),
            (507, 1),
        ] {
            let mut bad = block(1);
            bad[offset] = byte;
            let crc = crc32(&bad[..508]);
            bad[508..].copy_from_slice(&crc.to_le_bytes());
            assert_eq!(read([bad, BLANK]), Err(Error::Corrupt), "offset {offset}");
            assert_eq!(read([BLANK, bad]), Err(Error::Corrupt), "offset {offset}");
            assert_eq!(read([bad, block(2)]), Ok(Some(sample(2))));
        }
    }

    #[test]
    fn parity_identity_and_generation_order() {
        assert_eq!(read([BLANK, BLANK]), Ok(None));
        assert_eq!(read([block(2), block(1)]), Err(Error::Corrupt));
        assert_eq!(read([block(1), block(4)]), Err(Error::Nonconsecutive));
        assert_eq!(
            read([block(u64::MAX), block(2)]),
            Err(Error::Nonconsecutive)
        );
        assert_eq!(
            read([block(u64::MAX), block(u64::MAX - 1)]),
            Ok(Some(sample(u64::MAX)))
        );
        let foreign = encode(&sample(3), &[1; 32], COUNTS).unwrap();
        assert_eq!(read([foreign, block(2)]), Ok(Some(sample(2))));
        assert_eq!(
            recover(&[block(1), block(2)], &[1; 32], COUNTS),
            Err(Error::Corrupt)
        );
    }

    #[test]
    fn every_interrupted_write_retains_the_last_complete_snapshot() {
        let mut slots = [BLANK; 2];
        let mut previous = None;
        for generation in 1..=4 {
            let mut next = sample(generation);
            next.page += generation as u16;
            next.dark = generation > 2;
            let bytes = encode(&next, &KEY, COUNTS).unwrap();
            let index = (generation as usize - 1) % 2;
            for cut in 0..=512 {
                let mut interrupted = slots;
                interrupted[index][..cut].copy_from_slice(&bytes[..cut]);
                let expected = if interrupted[index] == bytes {
                    Some(next)
                } else {
                    previous
                };
                assert_eq!(
                    read(interrupted),
                    Ok(expected),
                    "generation {generation} cut {cut}"
                );
            }
            slots[index] = bytes;
            previous = Some(next);
        }
    }

    #[test]
    fn impossible_first_save_prefixes_do_not_erase_history() {
        let mut torn = block(1);
        torn[508..].fill(0);
        assert_eq!(read([torn, BLANK]), Ok(None));
        assert_eq!(read([BLANK, torn]), Err(Error::Corrupt));
        assert_eq!(read([torn, torn]), Err(Error::Corrupt));
        for offset in [0, 8, 16, 47, 50, 51, 52, 53, 66, 342, 507, 508] {
            let mut bad = torn;
            bad[offset] = 255;
            assert_eq!(read([bad, BLANK]), Err(Error::Corrupt), "offset {offset}");
        }
    }

    #[test]
    fn any_single_bit_error_falls_back_to_the_undamaged_slot() {
        // Damage the newest generation in each slot in turn.
        for (i, slots) in [[block(3), block(2)], [block(1), block(2)]]
            .into_iter()
            .enumerate()
        {
            let other = sample(2 - i as u64);
            for bit in 0..4096 {
                let mut damaged = slots;
                damaged[i][bit / 8] ^= 1 << (bit % 8);
                assert_eq!(read(damaged), Ok(Some(other)), "slot {i} bit {bit}");
            }
        }
    }
}
