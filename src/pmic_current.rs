//! Read-only interpretation of completed AO5 BD71828 register reads.
//! This module makes no bus requests and supplies no charger or gauge policy.

/// The supported device-tree sense resistor is 30 mΩ in nano-ohms.
pub const SENSE_NOHM: u32 = 30_000_000;
// The vendor driver divides before multiplying by the sample magnitude.
const UA_PER_COUNT: i32 = (10_000_000_000_u64 / SENSE_NOHM as u64) as i32;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Reading {
    /// Positive into the battery, negative out of it. Zero has no direction.
    pub now_ua: i32,
    /// The average has its own sign and can lag a change of direction.
    pub average_ua: i32,
    /// All 28 supported bits, including the low 16 fractional bits.
    pub counter_raw: u32,
    /// Whole mAh equivalent before any capacity limit or gauge correction.
    pub counter_mah: u16,
}

fn current(bytes: [u8; 2]) -> Option<i32> {
    let word = u16::from_be_bytes(bytes);
    if bytes.contains(&0xff) || word & 0x4000 != 0 {
        return None;
    }
    let magnitude = i32::from(word & 0x3fff) * UA_PER_COUNT;
    Some(if word & 0x8000 == 0 {
        magnitude
    } else {
        -magnitude
    })
}

/// Supply the checked tree value, BAT_STAT, BAT_TEMP and three complete
/// big-endian reads starting at 0xb0, 0xb2 and 0xb5 on slave 0x4b.
/// A failed transaction must never be replaced with zeros. Any 0xff byte
/// could be the DMA fill pattern and makes this sample unavailable.
pub fn sample(
    sense_nohm: u32,
    battery: u8,
    thermistor: u8,
    now: [u8; 2],
    average: [u8; 2],
    counter: [u8; 4],
) -> Option<Reading> {
    if sense_nohm != SENSE_NOHM
        || battery == 0xff
        || battery & 0x30 != 0x30
        || thermistor & 7 == 7
        || counter.contains(&0xff)
        || counter[0] & 0xf0 != 0
    {
        return None;
    }
    let counter_raw = u32::from_be_bytes(counter);
    // Match the 30 mΩ driver conversion. At most 4095 whole counts.
    let counter_mah = ((counter_raw >> 16) * 1000 / 1080) as u16;
    Some(Reading {
        now_ua: current(now)?,
        average_ua: current(average)?,
        counter_raw,
        counter_mah,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const COUNT: [u8; 4] = [0x05, 0x10, 0x00, 0x00];

    #[test]
    fn bellatrix_reset_fixture() {
        let got = sample(30_000_000, 0x30, 0, [0; 2], [0; 2], COUNT);
        assert_eq!(
            got,
            Some(Reading {
                now_ua: 0,
                average_ua: 0,
                counter_raw: 1296 << 16,
                counter_mah: 1200,
            })
        );
    }

    #[test]
    fn only_the_known_scale_and_detected_battery_are_supported() {
        let read = |sense, flags, temp| sample(sense, flags, temp, [0; 2], [0; 2], COUNT);
        for sense in [0, 30, 30_000, SENSE_NOHM - 1, SENSE_NOHM + 1, u32::MAX] {
            assert_eq!(read(sense, 0x30, 0), None);
        }
        for flags in 0..=u8::MAX {
            assert_eq!(
                read(SENSE_NOHM, flags, 0).is_some(),
                flags & 0x30 == 0x30 && flags != 0xff
            );
            assert_eq!(read(SENSE_NOHM, 0x30, flags).is_some(), flags % 8 != 7);
        }
    }

    #[test]
    fn all_current_words_have_independent_sign_magnitude_and_validity() {
        for high in 0..=u8::MAX {
            for low in 0..=u8::MAX {
                let data = [high, low];
                let expected = match (high, low) {
                    (_, 255) | (64..=127 | 192..=255, _) => None,
                    _ => {
                        let counts = i32::from(high % 128) * 256 + i32::from(low);
                        Some(counts * if high < 128 { 333 } else { -333 })
                    }
                };
                assert_eq!(current(data), expected);
            }
        }
        assert_eq!(current([0x80, 0]), Some(0));
        assert_eq!(current([0xbf, 0xfe]), Some(-5_455_206));
    }

    #[test]
    fn sign_does_not_carry_over_from_instantaneous_read() {
        for (instant, avg, expected) in [
            ([0x80, 1], [1, 0], (-333, 85_248)),
            ([0, 1], [0x81, 0], (333, -85_248)),
            ([0x80, 0], [0, 2], (0, 666)),
        ] {
            let reading = sample(SENSE_NOHM, 0x30, 0, instant, avg, COUNT).unwrap();
            assert_eq!((reading.now_ua, reading.average_ua), expected);
        }
    }

    #[test]
    fn counter_keeps_fraction_but_converts_only_whole_counts() {
        for (raw, mah) in [
            (0, 0),
            (0x0001_fefe, 0),
            (0x0510_e154, 1200),
            (0x0ffe_fefe, 3790),
        ] {
            let r = sample(SENSE_NOHM, 0x30, 0, [0; 2], [0; 2], u32::to_be_bytes(raw)).unwrap();
            assert_eq!((r.counter_raw, r.counter_mah), (raw, mah));
        }
    }

    #[test]
    fn ambiguous_bits_and_any_dma_poison_reject_the_whole_sample() {
        for b in [[0x40, 0], [0xc0, 1], [0xff, 0], [0, 0xff]] {
            assert_eq!(sample(SENSE_NOHM, 0x30, 0, b, [0; 2], COUNT), None);
            assert_eq!(sample(SENSE_NOHM, 0x30, 0, [0; 2], b, COUNT), None);
        }
        for i in 0..4 {
            let mut poison = COUNT;
            poison[i] = 0xff;
            for counter in [poison, (1_u32 << (28 + i)).to_be_bytes()] {
                assert_eq!(sample(SENSE_NOHM, 0x30, 0, [0; 2], [0; 2], counter), None);
            }
        }
    }
}
