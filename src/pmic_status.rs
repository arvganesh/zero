//! Bellatrix4 BD71828 status. Voltage never stands in for a percentage.
//! A detected power input does not by itself establish net battery current.
#[derive(Debug, PartialEq)]
pub struct Status {
    pub external: bool,
    pub voltage_mv: Option<u16>,
    pub mode: &'static str,
}

pub fn decode(battery: u8, input: u8, charger: u8, voltage: u16) -> Option<Status> {
    if [battery, input, charger].contains(&0xff) {
        return None;
    }
    let external = input & 1 != 0;
    let detected = battery & 0x30 == 0x30;
    let mode = match (detected, external, charger & 0x7f) {
        (false, _, _) => "Detection incomplete",
        (true, _, 0) => "Discharging",
        (true, true, 1..=3 | 0x0e) => "Charging",
        (true, true, 0x0f) => "Full",
        (true, _, 0x10..=0x14 | 0x20..=0x24) => "Charger temperature alert",
        _ => "State unknown",
    };
    // The vendor implementation and header disagree on bit 12. Report
    // only values in the shared encoding. No calibration is extrapolated.
    let voltage_mv = (detected && (1..=0x0fff).contains(&voltage)).then_some(voltage);
    Some(Status {
        external,
        voltage_mv,
        mode,
    })
}

/// Interpret the two service replies together. A disconnected thermistor
/// contradicts the battery detection flags, even when DC input is present.
pub fn sample(
    battery: u8,
    input: u8,
    charger: u8,
    voltage: u16,
    thermistor: u8,
    raw: u16,
) -> Option<(Status, Option<u16>)> {
    let mut status = decode(battery, input, charger, voltage)?;
    if thermistor == 0xff {
        return None;
    }
    let temperature = temperature_deci_c(battery, thermistor, raw);
    if thermistor & 7 == 7 {
        // Never hide a simultaneous charger alert behind a sensor fault.
        if status.mode != "Charger temperature alert" {
            status.mode = "Battery sensor open";
        }
        status.voltage_mv = None;
    } else if matches!(status.mode, "Charging" | "Full")
        && (temperature.is_none() || status.voltage_mv.is_none())
    {
        status.mode = "State unknown";
    }
    Some((status, temperature))
}

/// Convert a Bellatrix battery ADC sample using the BD71828 driver scale.
/// A 0xff byte could be the DMA fill pattern, so never display it as data.
/// Counts above 3200 have no validated cold-end interpretation in this model.
pub fn temperature_deci_c(battery: u8, thermistor: u8, raw: u16) -> Option<u16> {
    if battery == 0xff
        || battery & 0x30 != 0x30
        || thermistor & 7 == 7
        || !(1..=3200).contains(&raw)
        || raw.to_be_bytes().contains(&0xff)
    {
        return None;
    }
    Some(((2_000_000 - 625 * u32::from(raw)) / 1000) as u16)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn connected_does_not_mean_charging() {
        for input in [0, 1] {
            let status = decode(0x30, input, 0, 4000).unwrap();
            assert_eq!(status.mode, "Discharging");
            assert_eq!(status.external, input == 1);
            assert_eq!(status.voltage_mv, Some(4000));
        }
        for mode in [1, 2, 3, 0x0e] {
            assert_eq!(decode(0x30, 1, mode, 4000).unwrap().mode, "Charging");
            assert_eq!(decode(0x30, 0, mode, 4000).unwrap().mode, "State unknown");
        }
        assert_eq!(decode(0x30, 1, 0x0f, 4000).unwrap().mode, "Full");
    }

    #[test]
    fn battery_temperature_requires_a_complete_sensor_reading() {
        let sample = |v| temperature_deci_c(0x30, 0, v);
        assert_eq!(sample(0x0af0), Some(250));
        assert_eq!(sample(2801), Some(249));
        assert_eq!(sample(3200), Some(0));
        for invalid in [0, 3201, 0x0aff, 0x1af0, 0xf00a, u16::MAX] {
            assert_eq!(sample(invalid), None);
        }
        for flags in [0, 0x10, 0x20, 0xff] {
            assert_eq!(temperature_deci_c(flags, 0, 2800), None);
        }
        for flags in [7, 15, 0x87, 0xff] {
            assert_eq!(temperature_deci_c(0x30, flags, 2800), None);
        }
    }

    #[test]
    fn open_sensor_cannot_report_charging_or_full() {
        for mode in [1, 2, 3, 0x0e, 0x0f] {
            let (s, temp) = sample(0x30, 1, mode, 4000, 7, 2800).unwrap();
            assert!(s.external);
            assert_eq!(s.mode, "Battery sensor open");
            assert_eq!((s.voltage_mv, temp), (None, None));
        }
        assert_eq!(sample(0x30, 1, 2, 4000, 0xff, 2800), None);
    }

    #[test]
    fn missing_conversions_cannot_confirm_charging_or_full() {
        for mode in [1, 2, 3, 0x0e, 0x0f] {
            for (mv, raw) in [
                (0, 2800),
                (4096, 2800),
                (4000, 0),
                (4000, 3201),
                (4000, 0xaff),
            ] {
                let (s, _) = sample(0x30, 1, mode, mv, 0, raw).unwrap();
                assert_eq!(s.mode, "State unknown");
                assert!(s.external);
            }
        }
        let (s, temp) = sample(0x30, 1, 0x10, 4000, 7, 2800).unwrap();
        assert_eq!(s.mode, "Charger temperature alert");
        assert_eq!((s.voltage_mv, temp), (None, None));
    }

    #[test]
    fn charger_temperature_alert_overrides_input_state() {
        for mode in (0x10..=0x14).chain(0x20..=0x24) {
            for external in [0, 1] {
                for flag in [0, 0x80] {
                    assert_eq!(
                        decode(0x30, external, mode | flag, 4000).unwrap().mode,
                        "Charger temperature alert"
                    );
                }
            }
        }
        for mode in [0x15, 0x1f, 0x25] {
            assert_eq!(decode(0x30, 1, mode, 4000).unwrap().mode, "State unknown");
        }
    }

    #[test]
    fn uncertain_data_stays_unknown() {
        assert_eq!(decode(0xff, 1, 2, 4000), None);
        assert_eq!(decode(0x30, 0xff, 2, 4000), None);
        assert_eq!(decode(0x30, 1, 0xff, 4000), None);
        for raw in [0, 4096, 4300, u16::MAX] {
            assert_eq!(decode(0x30, 0, 0, raw).unwrap().voltage_mv, None);
        }
        for flags in [0, 0x10, 0x20] {
            let status = decode(flags, 1, 2, 4000).unwrap();
            assert_eq!(status.mode, "Detection incomplete");
            assert_eq!(status.voltage_mv, None);
        }
    }

    #[test]
    fn voltage_poison_0xff_low_byte_is_accepted() {
        // Holdout3 pmic-rs finding: decode() accepts an in-range 16-bit
        // voltage whose low byte is 0xff (e.g. 0x0aff = 2815), while
        // pmic_current rejects any 0xff payload byte as DMA poison.
        let st = decode(0x30, 0, 0, 0x0aff).unwrap();
        assert_eq!(st.voltage_mv, Some(0x0aff));
        let now = [0x0a, 0xff];
        assert_eq!(super::temperature_deci_c(0x30, 0x20, 0x0aff), None);
        assert_eq!(crate::pmic_current::sample(
            crate::pmic_current::SENSE_NOHM, 0x30, 0x20, now, now, [0x05, 0x10, 0x00, 0x00]), None);
    }
}
