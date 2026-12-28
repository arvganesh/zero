//! Read-only verifier for the same proposed GPT profile as stock/arm32/gpt.py.
//! The saved AO5 geometry does not establish a physical device's GPT format.
//! CRCs and matching mirrors establish internal consistency only.
use crate::journal::crc32;

pub const SECTORS: u32 = 30_777_344;
const LAST: u32 = SECTORS - 1;
const BACKUP: u32 = LAST - 32;
const FIRST_USABLE: u32 = 34;
const WIDTH: usize = 128;
const ENTRIES: usize = 128;
type Sector = [u8; 512];

// First sector, exclusive end, ASCII label. Match stock.arm32.layout.CAPTURE.
const CAPTURE: &[(u64, u64, &[u8])] = &[
    (2048, 28672, b"kernel"),
    (28672, 45056, b"wfm"),
    (45056, 47104, b"reserved0"),
    (47104, 49152, b"reserved1"),
    (49152, 1097728, b"persist"),
    (1097728, 1130496, b"miscdata"),
    (1130496, 3227648, b"snapshot"),
    (3227648, 5849088, b"system"),
    (5849088, 6897664, b"cache"),
    (6897664, 30777311, b"userdata"),
];

/// Only the protective MBR, two headers and two fixed entry arrays.
pub const fn metadata_sector(lba: u32) -> bool {
    lba < FIRST_USABLE || (lba >= BACKUP && lba < SECTORS)
}

fn protective_mbr(raw: &Sector) -> bool {
    raw[440..446] == [0; 6]
        && raw[446..454] == [0, 0, 2, 0, 0xee, 0xff, 0xff, 0xff]
        && raw[454..458] == 1u32.to_le_bytes()
        && raw[458..462] == LAST.to_le_bytes()
        && raw[462..510] == [0; 48]
        && raw[510..] == [0x55, 0xaa]
}

fn header(raw: &mut Sector, primary: bool) -> Option<([u8; 16], u32)> {
    let (current, alternate, table) = if primary {
        (1, LAST, 2)
    } else {
        (LAST, 1, BACKUP)
    };
    let disk: [u8; 16] = raw[56..72].try_into().ok()?;
    if &raw[..8] != b"EFI PART"
        || raw[8..12] != 0x10000u32.to_le_bytes()
        || raw[12..16] != 92u32.to_le_bytes()
        || raw[20..24] != [0; 4]
        || raw[24..32] != u64::from(current).to_le_bytes()
        || raw[32..40] != u64::from(alternate).to_le_bytes()
        || raw[40..48] != u64::from(FIRST_USABLE).to_le_bytes()
        || raw[48..56] != u64::from(BACKUP - 1).to_le_bytes()
        || disk == [0; 16]
        || raw[72..80] != u64::from(table).to_le_bytes()
        || raw[80..84] != (ENTRIES as u32).to_le_bytes()
        || raw[84..88] != (WIDTH as u32).to_le_bytes()
        || raw[92..].iter().any(|&b| b != 0)
    {
        return None;
    }
    let checksum = u32::from_le_bytes(raw[16..20].try_into().ok()?);
    raw[16..20].fill(0);
    if crc32(&raw[..92]) != checksum {
        return None;
    }
    Some((disk, u32::from_le_bytes(raw[88..92].try_into().ok()?)))
}

fn partitions(entries: &[u8; ENTRIES * WIDTH], disk: [u8; 16]) -> bool {
    for (i, &(start, end, label)) in CAPTURE.iter().enumerate() {
        let entry = &entries[i * WIDTH..(i + 1) * WIDTH];
        let identity = &entry[16..32];
        // Type GUIDs may repeat. Compare unique IDs in place rather than
        // retaining an extra set. Attribute bits 3 through 47 are reserved.
        if entry[..16] == [0; 16]
            || identity == [0; 16]
            || identity == disk
            || entries[..i * WIDTH]
                .chunks_exact(WIDTH)
                .any(|prev| &prev[16..32] == identity)
            || entry[32..40] != start.to_le_bytes()
            || entry[40..48] != (end - 1).to_le_bytes()
            || entry[48] & !7 != 0
            || entry[49..54] != [0; 5]
        {
            return false;
        }
        // Exact UTF-16LE code units, including all zero padding.
        for (j, unit) in entry[56..].chunks_exact(2).enumerate() {
            if unit != [label.get(j).copied().unwrap_or(0), 0] {
                return false;
            }
        }
    }
    entries[CAPTURE.len() * WIDTH..].iter().all(|&b| b == 0)
}

fn inspect(mut read: impl FnMut(u32) -> Option<Sector>) -> Option<bool> {
    if !protective_mbr(&read(0)?) {
        return None;
    }
    let primary = header(&mut read(1)?, true)?;
    let mut entries = [0; ENTRIES * WIDTH];
    for (lba, dest) in (2..FIRST_USABLE).zip(entries.chunks_exact_mut(512)) {
        dest.copy_from_slice(&read(lba)?);
    }
    let mut identical = true;
    for (lba, expected) in (BACKUP..LAST).zip(entries.chunks_exact(512)) {
        identical &= expected == read(lba)?;
    }
    let alternate = header(&mut read(LAST)?, false)?;
    // Byte-for-byte identical tables necessarily have the same CRC. Check
    // both headers' declared CRCs against that single retained copy.
    Some(
        identical
            && primary == alternate
            && crc32(&entries) == primary.1
            && partitions(&entries, primary.0),
    )
}

/// Never follow addresses from the supplied media. A failed read, invalid
/// header or capacity mismatch aborts without requesting another sector.
pub fn validate(capacity: u32, read: impl FnMut(u32) -> Option<[u8; 512]>) -> bool {
    capacity == SECTORS && inspect(read) == Some(true)
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Fixture {
        mbr: Sector,
        primary: Sector,
        entries: [u8; 16384],
        backup: Sector,
    }

    fn seal(raw: &mut Sector) {
        raw[16..20].fill(0);
        let crc = crc32(&raw[..92]);
        raw[16..20].copy_from_slice(&crc.to_le_bytes());
    }

    impl Fixture {
        // Same synthetic bytes as stock.arm32.test_gpt.make_metadata().
        fn new() -> Self {
            let mut mbr = [0; 512];
            mbr[446..454].copy_from_slice(&[0, 0, 2, 0, 0xee, 0xff, 0xff, 0xff]);
            mbr[454] = 1;
            mbr[458..462].copy_from_slice(&30_777_343u32.to_le_bytes());
            mbr[510..].copy_from_slice(&[0x55, 0xaa]);
            let mut entries = [0; 16384];
            for (i, &(first, end, label)) in CAPTURE.iter().enumerate() {
                let record = &mut entries[128 * i..128 * (i + 1)];
                record[..16].copy_from_slice(b"synthetic-type!!");
                record[16] = i as u8 + 1;
                record[32..40].copy_from_slice(&first.to_le_bytes());
                record[40..48].copy_from_slice(&(end - 1).to_le_bytes());
                for (j, &byte) in label.iter().enumerate() {
                    record[56 + 2 * j] = byte;
                }
            }
            let make_header = |current: u64, other: u64, table: u64| {
                let mut raw = [0; 512];
                raw[..8].copy_from_slice(b"EFI PART");
                raw[10] = 1;
                raw[12] = 92;
                raw[24..32].copy_from_slice(&current.to_le_bytes());
                raw[32..40].copy_from_slice(&other.to_le_bytes());
                raw[40] = 34;
                raw[48..56].copy_from_slice(&30_777_310u64.to_le_bytes());
                raw[56..72].copy_from_slice(b"fixture-disk-id!");
                raw[72..80].copy_from_slice(&table.to_le_bytes());
                raw[80] = 128;
                raw[84] = 128;
                raw
            };
            let mut result = Self {
                mbr,
                primary: make_header(1, 30_777_343, 2),
                entries,
                backup: make_header(30_777_343, 1, 30_777_311),
            };
            result.reseal();
            result
        }

        fn reseal(&mut self) {
            let crc = crc32(&self.entries).to_le_bytes();
            for header in [&mut self.primary, &mut self.backup] {
                header[88..92].copy_from_slice(&crc);
                seal(header);
            }
        }

        fn read(&self, lba: u32) -> Option<Sector> {
            let index = match lba {
                0 => return Some(self.mbr),
                1 => return Some(self.primary),
                2..=33 => lba - 2,
                30_777_311..=30_777_342 => lba - 30_777_311,
                30_777_343 => return Some(self.backup),
                _ => panic!("unexpected non-metadata access"),
            } as usize;
            self.entries[index * 512..(index + 1) * 512].try_into().ok()
        }
    }

    #[test]
    fn python_fixture_and_exact_read_order() {
        let f = Fixture::new();
        // Independent zlib values from the Python generator, including the
        // ten labels and all sector boundaries.
        assert_eq!(f.primary[16..20], 0xea0f07bau32.to_le_bytes());
        assert_eq!(f.primary[88..92], 0x86141ba5u32.to_le_bytes());
        assert_eq!(f.backup[16..20], 0x754ab91eu32.to_le_bytes());
        let mut expected = (0..34).chain(30_777_311..30_777_344);
        assert!(validate(30_777_344, |lba| {
            assert_eq!(Some(lba), expected.next());
            assert!(metadata_sector(lba));
            f.read(lba)
        }));
        assert_eq!(expected.next(), None);
        for lba in [34, 2048, 30_777_310, 30_777_344, u32::MAX] {
            assert!(!metadata_sector(lba));
        }
        for count in [0, SECTORS - 1, SECTORS + 1, u32::MAX] {
            assert!(!validate(count, |_| panic!("unexpected sector read")));
        }
    }

    #[test]
    fn missing_or_damaged_sector_in_either_copy() {
        let f = Fixture::new();
        for bad in (0..34).chain(BACKUP..SECTORS) {
            let mut failed = false;
            assert!(!validate(SECTORS, |lba| {
                assert!(!failed, "reader retried after failure");
                failed = lba == bad;
                if failed { None } else { f.read(lba) }
            }));
            assert!(failed);
            assert!(!validate(SECTORS, |lba| {
                let mut block = f.read(lba)?;
                if lba == bad {
                    block[if lba == 0 { 450 } else { 16 }] ^= 1;
                }
                Some(block)
            }));
        }
    }

    #[test]
    fn protective_entry_and_resealed_headers() {
        let mut f = Fixture::new();
        for pos in [
            440, 444, 446, 448, 450, 451, 454, 458, 462, 478, 509, 510, 511,
        ] {
            f.mbr[pos] ^= 1;
            assert!(!validate(SECTORS, |lba| f.read(lba)));
            f.mbr[pos] ^= 1;
        }
        for target in [1, LAST] {
            for pos in [0, 8, 12, 20, 24, 32, 40, 48, 56, 72, 80, 84, 88, 92, 511] {
                assert!(!validate(SECTORS, |lba| {
                    let mut block = f.read(lba)?;
                    if lba == target {
                        block[pos] ^= 1;
                        seal(&mut block);
                    }
                    Some(block)
                }));
            }
        }
        for raw in [&mut f.primary, &mut f.backup] {
            raw[56..72].fill(0);
        }
        f.reseal();
        assert!(!validate(SECTORS, |lba| f.read(lba)));
    }

    #[test]
    fn resealed_mirrors_cannot_change_the_captured_layout() {
        let mut f = Fixture::new();
        for (pos, value) in [
            (0, &[0; 16][..]),
            (16, &[0; 16]),
            (16, b"fixture-disk-id!"),
            (144, &[1]),
            (32, &[1]),
            (40, &[0]),
            (48, &[8]),
            (53, &[128]),
            (56, b"other"),
            (57, &[0xd8]),
            (127, &[1]),
            (1280, &[1]),
            (16383, &[1]),
        ] {
            let mut original = [0; 16];
            let end = pos + value.len();
            original[..value.len()].copy_from_slice(&f.entries[pos..end]);
            f.entries[pos..end].copy_from_slice(value);
            f.reseal();
            assert!(!validate(SECTORS, |lba| f.read(lba)), "{pos}");
            f.entries[pos..end].copy_from_slice(&original[..value.len()]);
        }
        f.entries[48] = 7;
        f.entries[54..56].fill(0xff);
        f.reseal();
        assert!(validate(SECTORS, |lba| f.read(lba)));
    }
}
