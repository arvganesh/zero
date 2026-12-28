//! Required AO5 power resources for the Bellatrix simulation. Fail before
//! initializing either I²C controller if telemetry could target another chip.
const BUS: &[u8] = b"/i2c@10019000";
const PRIMARY: &[u8] = b"/i2c@10019000/bd71828@4b";
const SECONDARY: &[u8] = b"/i2c@10019000/bd71828@4d";
const REQUIRED: &[(&[u8], &[u8], &[u8])] = &[
    (b"/aliases", b"i2c1", b"/i2c@10019000\0"),
    (BUS, b"compatible", b"mediatek,mt8512-i2c\0"),
    (BUS, b"status", b"okay\0"),
    (BUS, b"#address-cells", &1u32.to_be_bytes()),
    (BUS, b"#size-cells", &0u32.to_be_bytes()),
    (
        BUS,
        b"reg",
        &[
            0, 0, 0, 0, 0x10, 1, 0x90, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0x11, 0, 1, 0, 0, 0,
            0, 0, 0, 0, 0, 0x80,
        ],
    ),
    (BUS, b"interrupts", &[0, 0, 0, 0, 0, 0, 0, 127, 0, 0, 0, 8]),
    (BUS, b"clock-frequency", &1_000_000u32.to_be_bytes()),
    (BUS, b"clock-names", b"main\0dma\0"),
    (
        BUS,
        b"clocks",
        &[0, 0, 0, 3, 0, 0, 0, 42, 0, 0, 0, 3, 0, 0, 0, 25],
    ),
    (PRIMARY, b"compatible", b"rohm,bd71828\0"),
    (PRIMARY, b"status", b"okay\0"),
    (PRIMARY, b"reg", &0x4bu32.to_be_bytes()),
    (PRIMARY, b"interrupt-parent", &22u32.to_be_bytes()),
    (PRIMARY, b"interrupts", &[0, 0, 0, 62, 0, 0, 0, 8]),
    (PRIMARY, b"#interrupt-cells", &2u32.to_be_bytes()),
    (PRIMARY, b"interrupt-controller", b""),
    (PRIMARY, b"wakeup-source", b""),
    (PRIMARY, b"system-power-controller", b""),
    (SECONDARY, b"compatible", b"rohm,bd71828_h\0"),
    (SECONDARY, b"status", b"okay\0"),
    (SECONDARY, b"reg", &0x4du32.to_be_bytes()),
    (b"/syscon@10001000", b"phandle", &3u32.to_be_bytes()),
    (b"/syscon@10001000", b"#clock-cells", &1u32.to_be_bytes()),
    (
        b"/syscon@10001000",
        b"compatible",
        b"mediatek,mt8512-infrasys\0syscon\0",
    ),
];
const _: () = assert!(REQUIRED.len() < 32);

#[derive(Default)]
pub(super) struct Routes(u32);

impl Routes {
    pub(super) fn property(&mut self, path: &[u8], key: &[u8], value: &[u8]) -> Option<()> {
        if path == BUS && key == b"interrupt-parent" && value != 1u32.to_be_bytes() {
            return None;
        }
        if let Some(child) = path.strip_prefix(b"/i2c@10019000/") {
            if !child.contains(&b'/') && !matches!(path, PRIMARY | SECONDARY) {
                return None;
            }
        } else if key == b"reg" && path != BUS && !path.get(1..)?.contains(&b'/') {
            // Check every top-level pair, including aliases starting just
            // outside the expected windows. The AO5 root uses 2+2 cells.
            if value.is_empty() || !value.len().is_multiple_of(16) {
                return None;
            }
            for region in value.chunks_exact(16) {
                let start = u64::from_be_bytes(region[..8].try_into().ok()?);
                let size = u64::from_be_bytes(region[8..].try_into().ok()?);
                let end = start.checked_add(size)?;
                if size == 0
                    || start < 0x10019100 && end > 0x10019000
                    || start < 0x11000180 && end > 0x11000100
                {
                    return None;
                }
            }
        }
        for (i, &(node, prop, expected)) in REQUIRED.iter().enumerate() {
            if path == node && key == prop {
                let bit = 1 << i;
                if self.0 & bit != 0 || value != expected {
                    return None;
                }
                self.0 |= bit;
                break;
            }
        }
        Some(())
    }

    pub(super) fn complete(&self) -> bool {
        self.0 == (1 << REQUIRED.len()) - 1
    }
}
