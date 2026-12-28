//! I²C0 and MAX20342 wiring for the fixed AO5 simulator profile. The
//! keyboard mux also names GPIO 43. Matching the tree does not establish
//! pin ownership. Neither GPIO nor the interrupt controller is programmed here.
const BUS: &[u8] = b"/i2c@11007000";
const DET: &[u8] = b"/i2c@11007000/max20342@35";
const TOP: &[u8] = b"/syscon@10000000";
const PINS: &[u8] = b"/pinctrl@1000b000";
const WIRE: &[u8] = b"/pinctrl@1000b000/i2c0";
const PAIR: &[u8] = b"/pinctrl@1000b000/i2c0/pins_bus";
const PROFILE: &[u8] = b"/pinctrl@1000b000/max20342_chg_det_pins_default";
const IRQ: &[u8] = b"/pinctrl@1000b000/max20342_chg_det_pins_default/pins_usbdet_int";
const SBU: &[u8] = b"/pinctrl@1000b000/max20342_chg_det_pins_default/pins_sbu_pd_en";
const EXTCON: &[u8] = b"/extcon_iddig";
const VBUS: &[u8] = b"/pinctrl@1000b000/usbvbus_det_pins_default";
const DETECT: &[u8] = b"/pinctrl@1000b000/usbvbus_det_pins_default/pins_cmd_dat";
const KEYPAD: &[u8] = b"/keypad@10010000";
const COLUMNS: &[u8] = b"/pinctrl@1000b000/kpddefault/pins_cols";

enum Expected {
    Bytes(&'static [u8]),
    Cells(&'static [u32]),
}
use Expected::{Bytes, Cells};

// Match handles to their provider nodes. The IRQ and PMIC checks already
// validate root interrupt-parent 1, GPIO provider 22 and clock provider 3.
const REQUIRED: &[(&[u8], &[u8], Expected)] = &[
    (b"/aliases", b"i2c0", Bytes(b"/i2c@11007000\0")),
    (BUS, b"compatible", Bytes(b"mediatek,mt8512-i2c\0")),
    (
        BUS,
        b"reg",
        Cells(&[0, 0x11007000, 0, 0x100, 0, 0x11000080, 0, 0x80]),
    ),
    (BUS, b"interrupts", Cells(&[0, 23, 8])),
    (BUS, b"clock-div", Cells(&[1])),
    (BUS, b"clocks", Cells(&[3, 41, 3, 25])),
    (BUS, b"clock-names", Bytes(b"main\0dma\0")),
    (BUS, b"assigned-clocks", Cells(&[6, 82])),
    (BUS, b"assigned-clock-parents", Cells(&[6, 46])),
    (BUS, b"#address-cells", Cells(&[1])),
    (BUS, b"#size-cells", Cells(&[0])),
    (BUS, b"status", Bytes(b"okay\0")),
    (BUS, b"clock-frequency", Cells(&[400000])),
    (BUS, b"pinctrl-names", Bytes(b"default\0sleep\0")),
    (BUS, b"pinctrl-0", Cells(&[20])),
    (BUS, b"pinctrl-1", Cells(&[20])),
    (TOP, b"phandle", Cells(&[6])),
    (
        TOP,
        b"compatible",
        Bytes(b"mediatek,mt8512-topckgen\0syscon\0"),
    ),
    (TOP, b"#clock-cells", Cells(&[1])),
    (PINS, b"#gpio-cells", Cells(&[2])),
    (WIRE, b"phandle", Cells(&[20])),
    (PAIR, b"pinmux", Cells(&[0x4001, 0x4101])),
    (PAIR, b"input-enable", Bytes(b"")),
    (PAIR, b"bias-disable", Bytes(b"")),
    (DET, b"compatible", Bytes(b"maxim,max20342\0")),
    (DET, b"reg", Cells(&[0x35])),
    (DET, b"status", Bytes(b"okay\0")),
    (DET, b"interrupt-parent", Cells(&[22])),
    (DET, b"interrupt-controller", Bytes(b"")),
    (DET, b"pinctrl-names", Bytes(b"default\0")),
    (DET, b"pinctrl-0", Cells(&[29])),
    (DET, b"chg_det_int", Cells(&[22, 43, 1])),
    (DET, b"chg_det_ceb", Cells(&[22, 16, 1])),
    (DET, b"sbu_mos_en", Cells(&[22, 17, 0])),
    (PROFILE, b"phandle", Cells(&[29])),
    (IRQ, b"pinmux", Cells(&[0x2b00])),
    (IRQ, b"input-enable", Bytes(b"")),
    (IRQ, b"bias-disable", Bytes(b"")),
    (SBU, b"pinmux", Cells(&[0x1100])),
    (SBU, b"bias-disable", Bytes(b"")),
    (EXTCON, b"compatible", Bytes(b"linux,extcon-usb-gpio\0")),
    (EXTCON, b"vbus-gpios", Cells(&[22, 16, 1])),
    (EXTCON, b"pinctrl-0", Cells(&[94])),
    (VBUS, b"phandle", Cells(&[94])),
    (DETECT, b"pinmux", Cells(&[0x1000])),
    (DETECT, b"input-enable", Bytes(b"")),
    (DETECT, b"bias-disable", Bytes(b"")),
    (KEYPAD, b"pinctrl-0", Cells(&[13])),
    (KEYPAD, b"status", Bytes(b"okay\0")),
    (b"/pinctrl@1000b000/kpddefault", b"phandle", Cells(&[13])),
    (COLUMNS, b"pinmux", Cells(&[0x2a01, 0x2b01])),
];
const _: () = assert!(REQUIRED.len() < 64);

#[derive(Default)]
pub(super) struct Routes(u64);

impl Routes {
    pub(super) fn property(&mut self, path: &[u8], key: &[u8], value: &[u8]) -> Option<()> {
        if (path == b"/aliases" && key != b"i2c0" && value == b"/i2c@11007000\0")
            || (path != DET
                && key == b"compatible"
                && value.split(|&b| b == 0).any(|s| s == b"maxim,max20342"))
            || path.starts_with(b"/i2c@11007000/max20342@35/")
        {
            return None;
        }
        if let Some(child) = path.strip_prefix(b"/i2c@11007000/") {
            // Other slaves on the shared controller must not answer at 0x35.
            if path != DET
                && !child.contains(&b'/')
                && key == b"reg"
                && (value.len() != 4 || value == 0x35u32.to_be_bytes())
            {
                return None;
            }
        } else if path != BUS && path.len() > 1 && !path[1..].contains(&b'/') {
            if key == b"reg" {
                // The PMIC check already requires every top-level reg to
                // consist of complete 2+2 cell tuples.
                for region in value.chunks_exact(16) {
                    let start = u64::from_be_bytes(region[..8].try_into().ok()?);
                    let size = u64::from_be_bytes(region[8..].try_into().ok()?);
                    let end = start.checked_add(size)?;
                    if start < 0x11007100 && end > 0x11007000
                        || start < 0x11000100 && end > 0x11000080
                    {
                        return None;
                    }
                }
            }
            if key == b"interrupts"
                && value
                    .chunks_exact(12)
                    .any(|row| row[..8] == 23u64.to_be_bytes())
            {
                return None;
            }
        }
        let strict = matches!(
            path,
            BUS | DET | PAIR | WIRE | PROFILE | IRQ | SBU | VBUS | DETECT
        );
        if key == b"status"
            && value != b"okay\0"
            && (strict || matches!(path, EXTCON | TOP | KEYPAD | COLUMNS | b"/syscon@10001000"))
        {
            return None;
        }
        if !strict
            && !matches!(
                path,
                b"/aliases"
                    | TOP
                    | PINS
                    | EXTCON
                    | KEYPAD
                    | COLUMNS
                    | b"/pinctrl@1000b000/kpddefault"
            )
        {
            return Some(());
        }
        for (index, (node, name, expected)) in REQUIRED.iter().enumerate() {
            if path != *node || key != *name {
                continue;
            }
            let valid = match expected {
                Bytes(bytes) => value == *bytes,
                Cells(cells) => {
                    value.len() == cells.len() * 4
                        && value
                            .chunks_exact(4)
                            .zip(*cells)
                            .all(|(actual, expected)| actual == expected.to_be_bytes())
                }
            };
            if !valid || self.0 & (1 << index) != 0 {
                return None;
            }
            self.0 |= 1 << index;
            return Some(());
        }
        (!strict || matches!(key, b"phandle" | b"status")).then_some(())
    }

    pub(super) fn complete(&self) -> bool {
        self.0 == (1 << REQUIRED.len()) - 1
    }
}
