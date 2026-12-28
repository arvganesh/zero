//! Admission for the fixed, read-only GPIO14 simulator profile.
const GPIO: &[u8] = b"/syscfg_pctl_a@10005000";
const PINS: &[u8] = b"/pinctrl@1000b000";
const GROUP: &[u8] = b"/pinctrl@1000b000/eink_hall_pins_default";
const INPUT: &[u8] = b"/pinctrl@1000b000/eink_hall_pins_default/pins_int";
const LID: &[u8] = b"/eink_hall";

const EXPECT: &[(&[u8], &[u8], &[u8])] = &[
    (
        GPIO,
        b"compatible",
        b"mediatek,mt8512-pctl-a-syscfg\0syscon\0",
    ),
    (GPIO, b"phandle", &11u32.to_be_bytes()),
    (
        GPIO,
        b"reg",
        &[0, 0, 0, 0, 0x10, 0, 0x50, 0, 0, 0, 0, 0, 0, 0, 0x10, 0],
    ),
    (PINS, b"mediatek,pctl-regmap", &11u32.to_be_bytes()),
    (PINS, b"gpio-controller", b""),
    (PINS, b"#gpio-cells", &2u32.to_be_bytes()),
    (PINS, b"pins-are-numbered", b""),
    (GROUP, b"phandle", &97u32.to_be_bytes()),
    (INPUT, b"pinmux", &0xe00u32.to_be_bytes()),
    (INPUT, b"input-enable", b""),
    (INPUT, b"bias-disable", b""),
    (LID, b"compatible", b"amzn,hall\0"),
    (LID, b"hall_int_n", &[0, 0, 0, 22, 0, 0, 0, 14, 0, 0, 0, 0]),
    (LID, b"pinctrl-names", b"default\0"),
    (LID, b"pinctrl-0", &97u32.to_be_bytes()),
    (LID, b"enable-active-high", b""),
    (LID, b"phandle", &182u32.to_be_bytes()),
];
const _: () = assert!(EXPECT.len() < 32);

#[derive(Default)]
pub(super) struct Routes(u32);

impl Routes {
    pub(super) fn property(&mut self, path: &[u8], key: &[u8], data: &[u8]) -> Option<()> {
        if matches!(path, GPIO | PINS | GROUP | INPUT | LID) {
            for (n, &(node, name, expected)) in EXPECT.iter().enumerate() {
                if node == path && name == key {
                    if self.0 & (1 << n) != 0 || data != expected {
                        return None;
                    }
                    self.0 |= 1 << n;
                    return Some(());
                }
            }
            // Shared pin-controller properties are checked by ao5_irq.
            return (path == PINS || key == b"status" && matches!(data, b"okay\0" | b"ok\0"))
                .then_some(());
        }
        if path.starts_with(b"/eink_hall/")
            || path.starts_with(b"/pinctrl@1000b000/eink_hall_pins_default/")
            || key == b"hall_int_n"
            || key == b"compatible" && data.split(|v| *v == 0).any(|s| s == b"amzn,hall")
        {
            return None;
        }
        if key == b"reg" && !path.get(1..)?.contains(&b'/') {
            if data.is_empty() || !data.len().is_multiple_of(16) {
                return None;
            }
            for pair in data.chunks_exact(16) {
                let start = u64::from_be_bytes(pair[..8].try_into().ok()?);
                let end = start.checked_add(u64::from_be_bytes(pair[8..].try_into().ok()?))?;
                if start < 0x10006000 && end > 0x10005000 || start < 0x1000c000 && end > 0x1000b000
                {
                    return None;
                }
            }
        }
        Some(())
    }

    pub(super) fn complete(&self) -> bool {
        self.0 == (1 << EXPECT.len()) - 1
    }
}
