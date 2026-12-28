//! AO5 interrupt providers and CPU identities. The static cell table in
//! ao5_fdt checks register ranges, widths and IRQ tuples. Here we also
//! bind each tuple to the exact controller used by the saved profile.
const GIC: &[u8] = b"/interrupt-controller@0c000000";
const SYSIRQ: &[u8] = b"/interrupt-controller@10200a80";
const PINS: &[u8] = b"/pinctrl@1000b000";
const I2C: &[u8] = b"/i2c@1001e000";
const TOUCH: &[u8] = b"/i2c@1001e000/focaltech@38";
const SERIAL: &[u8] = b"/serial@11002000";
const PANEL: &[u8] = b"/hwtcon_v2@14000000";
const CARD: &[u8] = b"/mmc@11230000";
const CPU0: &[u8] = b"/cpus/cpu@0";
const CPU1: &[u8] = b"/cpus/cpu@1";

const PROPS: &[(&[u8], &[u8], &[u8])] = &[
    (b"", b"compatible", b"mediatek,mt8110\0mediatek,mt8512\0"),
    (b"", b"interrupt-parent", &1u32.to_be_bytes()),
    (b"/psci", b"compatible", b"arm,psci-0.2\0"),
    (b"/psci", b"method", b"smc\0"),
    (CPU0, b"compatible", b"arm,cortex-a53\0"),
    (CPU0, b"device_type", b"cpu\0"),
    (CPU0, b"enable-method", b"psci\0"),
    (CPU1, b"compatible", b"arm,cortex-a53\0"),
    (CPU1, b"device_type", b"cpu\0"),
    (CPU1, b"enable-method", b"psci\0"),
    (GIC, b"compatible", b"arm,gic-v3\0"),
    (
        SYSIRQ,
        b"compatible",
        b"mediatek,mt8512-sysirq\0mediatek,mt6577-sysirq\0",
    ),
    (b"/timer", b"compatible", b"arm,armv8-timer\0"),
    (
        PINS,
        b"compatible",
        b"mediatek,mt8512-pinctrl\0mediatek,mt8113-pinctrl\0",
    ),
    (I2C, b"compatible", b"mediatek,mt8512-i2c\0"),
    (TOUCH, b"compatible", b"focaltech,fts\0"),
    (
        SERIAL,
        b"compatible",
        b"mediatek,mt8512-uart\0mediatek,mt6577-uart\0",
    ),
    (PANEL, b"compatible", b"mediatek,hwtcon_v2\0"),
    (CARD, b"compatible", b"falcon_blk\0"),
];

pub(super) fn enter(path: &[u8]) -> Option<()> {
    // Include empty nodes, which have no property callback.
    if (path == b"/cpus/cpu" || path.starts_with(b"/cpus/cpu@")) && !matches!(path, CPU0 | CPU1)
        || path.starts_with(b"/cpus@")
        || path.starts_with(b"/psci@")
        || path.starts_with(b"/timer@")
    {
        return None;
    }
    Some(())
}

#[derive(Default)]
pub(super) struct Routes {
    props: u32,
    // The two captured trees use handles 1 through 193. Keep an exact
    // bitmap for the fixed profile, with no allocation before startup.
    handles: [u32; 8],
}

impl Routes {
    pub(super) fn property(&mut self, path: &[u8], key: &[u8], value: &[u8]) -> Option<()> {
        if key == b"device_type" && value == b"cpu\0" && !matches!(path, CPU0 | CPU1) {
            return None;
        }
        if key == b"linux,phandle" {
            return None;
        }
        if key == b"phandle" {
            let id = u32::from_be_bytes(value.try_into().ok()?);
            let group = self.handles.get_mut((id >> 5) as usize)?;
            let bit = 1 << (id & 31);
            if id == 0 || *group & bit != 0 {
                return None;
            }
            *group |= bit;
        }
        if !matches!(
            path,
            b"" | b"/psci"
                | b"/cpus"
                | CPU0
                | CPU1
                | GIC
                | SYSIRQ
                | b"/timer"
                | SERIAL
                | PINS
                | I2C
                | TOUCH
                | PANEL
                | CARD
        ) {
            return Some(());
        }
        // Only the observed inherited and explicit routes are supported.
        if key == b"status" && !matches!(value, b"ok\0" | b"okay\0") {
            return None;
        }
        if key.starts_with(b"interrupt")
            || key.starts_with(b"#interrupt")
            || key.starts_with(b"msi-")
        {
            let allowed = match key {
                b"interrupt-parent" => matches!(path, b"" | GIC | SYSIRQ | b"/timer" | TOUCH),
                b"interrupt-controller" | b"#interrupt-cells" => {
                    matches!(path, GIC | SYSIRQ | PINS)
                }
                b"interrupts" => matches!(
                    path,
                    GIC | b"/timer" | PINS | I2C | TOUCH | SERIAL | PANEL | CARD
                ),
                _ => false,
            };
            if !allowed {
                return None;
            }
        }
        for (i, &(node, name, expected)) in PROPS.iter().enumerate() {
            if path == node && key == name {
                // Stock U-Boot in Bellatrix4 describes this same IRQ as an
                // MMC host. This permits only that exact second description.
                // Neither binding authorizes physical block controller I/O.
                let simulated_mmc = path == CARD
                    && key == b"compatible"
                    && value == b"mediatek,mt8518-mmc\0mediatek,mt8516-mmc\0";
                if value != expected && !simulated_mmc {
                    return None;
                }
                self.props |= 1 << i;
            }
        }
        Some(())
    }

    pub(super) fn complete(self) -> bool {
        self.props == (1 << PROPS.len()) - 1
    }
}
