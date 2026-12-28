//! Decode one contact from a 21-byte FocalTech report read at register 1.
//! Unsupported gestures cancel the active contact instead of turning a page.
pub const LEN: usize = 21;
pub const CONTACT: u32 = 1 << 31;
/// Clear any pending press, including when the bus returned no complete report.
pub const CANCEL: u32 = CONTACT | (3 << 24);

pub fn decode(report: &[u8]) -> u32 {
    if report.len() != LEN || report[0] != 0 {
        return CANCEL;
    }
    // Verify the unused slots too. A corrupted count alone must not turn
    // a second finger or a different report format into a slot-zero tap.
    let point = match report[1] {
        // Amaro counts active fingers and fills unused records with 0xff.
        0 | 1 if report[8..].iter().all(|&b| b == 0xff) => &report[2..8],
        // Bellatrix v2 counts records (including a release). The header
        // extension and space after its one seven-byte record are zero.
        0x21 if report[2..4] == [0, 0] && report[11..].iter().all(|&b| b == 0) => &report[4..11],
        _ => return CANCEL,
    };
    let flag = point[0] >> 6;
    if flag == 3
        || point[0] & 0x30 != 0
        || point[2] >> 4 != 0
        || (point[0] & 15 == 0 && point[1..].iter().all(|&b| b == 0))
        || (report[1] != 0x21 && report[1] != u8::from(flag != 1))
    {
        return CANCEL;
    }
    // Both formats store the integer part in 12 bits. V2 also stores the
    // fractional nibbles in point[4]. Dropping them is floor(coord / 16).
    let x = u32::from(u16::from_be_bytes([point[0] & 15, point[1]]));
    let y = u32::from(u16::from_be_bytes([point[2] & 15, point[3]]));
    if x > crate::WIDTH as u32 || y > crate::HEIGHT as u32 {
        return CANCEL;
    }
    CONTACT | (u32::from(flag) << 24) | (y << 12) | x
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn equivalent_integer_coordinates() {
        for flag in [0u8, 1, 2] {
            let mut default = [0xff; LEN];
            default[..6].copy_from_slice(&[0, u8::from(flag != 1), (flag << 6) | 4, 248, 6, 160]);
            let mut v2 = [0; LEN];
            v2[1] = 0x21;
            v2[4..8].copy_from_slice(&default[2..6]);
            v2[8] = 0xf3;
            let expected = CONTACT | u32::from(flag) << 24 | (1696 << 12) | 1272;
            assert_eq!(decode(&default), expected);
            assert_eq!(decode(&v2), expected);
        }
    }

    #[test]
    fn v2_count_and_release() {
        let mut v2 = [0; LEN];
        v2[1] = 0x21;
        v2[4..9].copy_from_slice(&[0x40, 229, 1, 248, 0x7b]);
        assert_eq!(decode(&v2), CONTACT | (1 << 24) | (504 << 12) | 229);
        for (index, value) in [
            (1, 0x20),
            (1, 0x22),
            (1, 0x31),
            (4, 0xc0),
            (6, 0x11),
            (4, 0x45),
            (6, 7),
        ] {
            let mut bad = v2;
            bad[index] = value;
            assert_eq!(decode(&bad), CANCEL);
        }
    }

    #[test]
    fn invalid_default_reports_cancel() {
        let mut bytes = [0xff; LEN];
        bytes[..8].copy_from_slice(&[0, 0, 0, 0, 0, 0, 63, 9]);
        assert_eq!(decode(&bytes), CANCEL);
        bytes[1] = 1;
        assert_eq!(decode(&bytes), CONTACT);
        bytes[2] = 0x40;
        assert_eq!(decode(&bytes), CANCEL);
        bytes[1] = 0;
        bytes[4] = 0x10;
        assert_eq!(decode(&bytes), CANCEL);
        assert_eq!(decode(&[0xff; LEN]), CANCEL);
    }

    fn origin_reports() -> [([u8; LEN], usize, usize); 2] {
        // Slot zero at the origin. Both emulators supply area information
        // there, so a header with an entirely blank record is distinguishable.
        let mut legacy = [0xff; LEN];
        legacy[..8].copy_from_slice(&[0, 1, 0, 0, 0, 0, 63, 9]);
        let mut v2 = [0; LEN];
        v2[1] = 0x21;
        v2[9..11].fill(0x20);
        [(legacy, 2, 8), (v2, 4, 11)]
    }

    #[test]
    fn incomplete_transfers_cancel() {
        for (report, _, _) in origin_reports() {
            assert_eq!(decode(&report), CONTACT);
            for n in 0..LEN {
                assert_eq!(decode(&report[..n]), CANCEL);
                // A short DMA transfer may still be presented as a full
                // buffer with the input driver's untouched poison suffix.
                let mut dma = [0xa5; LEN];
                dma[..n].copy_from_slice(&report[..n]);
                assert_eq!(decode(&dma), CANCEL);
            }
            let mut long = [0; LEN + 1];
            long[..LEN].copy_from_slice(&report);
            assert_eq!(decode(&long), CANCEL);
        }
    }

    #[test]
    fn empty_contact_or_extra_record_cancels() {
        for (report, offset, end) in origin_reports() {
            for flag in [0, 1, 2] {
                let mut blank = report;
                blank[offset..end].fill(0);
                blank[offset] = flag << 6;
                if offset == 2 && flag == 1 {
                    blank[1] = 0;
                }
                assert_eq!(decode(&blank), CANCEL);
            }
            for i in (0..1).chain(2..offset).chain(end..LEN) {
                let mut bad = report;
                bad[i] ^= 1;
                assert_eq!(decode(&bad), CANCEL, "unexpected data at byte {i}");
            }
        }
    }

    #[test]
    fn only_slot_zero_with_matching_count_is_accepted() {
        for (report, offset, _) in origin_reports() {
            for slot in 1..=15 {
                let mut bad = report;
                bad[offset + 2] |= slot << 4;
                assert_eq!(decode(&bad), CANCEL);
            }
            for bits in [0x10, 0x20, 0x30, 0xc0] {
                let mut bad = report;
                bad[offset] |= bits;
                assert_eq!(decode(&bad), CANCEL);
            }
            for header in 0..=255 {
                if header != report[1] {
                    let mut bad = report;
                    bad[1] = header;
                    assert_eq!(decode(&bad), CANCEL, "wrong count/type {header:#x}");
                }
            }
        }
    }
}
