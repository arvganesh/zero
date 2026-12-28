//! Read-only, allocation-free AO5 handoff checks before enabling translation.
//! Only the fixed resources used by this board profile are accepted.
const REQUIRED: &[(&str, &str, &[u32])] = &[
    ("/memory@40000000", "reg", &[0, 0x40000000, 0, 0x40000000]),
    ("/serial@11002000", "reg", &[0, 0x11002000, 0, 0x1000]),
    ("/serial@11002000", "interrupts", &[0, 24, 8]),
    ("/pinctrl@1000b000", "reg", &[0, 0x1000b000, 0, 0x1000]),
    ("/pinctrl@1000b000", "interrupts", &[0, 86, 4]),
    ("/pinctrl@1000b000", "phandle", &[0x16]),
    (
        "/i2c@1001e000",
        "reg",
        &[0, 0x1001e000, 0, 0x100, 0, 0x11000180, 0, 0x80],
    ),
    ("/i2c@1001e000", "interrupts", &[0, 117, 8]),
    ("/i2c@1001e000/focaltech@38", "reg", &[0x38]),
    ("/i2c@1001e000/focaltech@38", "interrupt-parent", &[0x16]),
    ("/i2c@1001e000/focaltech@38", "interrupts", &[15, 2]),
    (
        "/i2c@1001e000/focaltech@38",
        "focaltech,display-coords",
        &[0, 0, 1272, 1696],
    ),
    (
        "/i2c@1001e000/focaltech@38",
        "focaltech,max-touch-number",
        &[2],
    ),
    (
        "/mmc@11230000",
        "reg",
        &[0, 0x11230000, 0, 0x1000, 0, 0x11cd0000, 0, 0x1000],
    ),
    ("/mmc@11230000", "interrupts", &[0, 20, 8]),
    ("/mmc@11230000", "bus-width", &[8]),
    ("/mmc@11230000", "non-removable", &[]),
    ("/falcon", "max_blk_size", &[512]),
    ("/cpus", "#address-cells", &[1]),
    ("/cpus", "#size-cells", &[0]),
    ("/i2c@1001e000", "#address-cells", &[1]),
    ("/i2c@1001e000", "#size-cells", &[0]),
    ("/pinctrl@1000b000", "interrupt-controller", &[]),
    ("/pinctrl@1000b000", "#interrupt-cells", &[2]),
    ("/timer", "clock-frequency", &[13_000_000]),
    ("/timer", "interrupt-parent", &[4]),
    (
        "/timer",
        "interrupts",
        &[1, 13, 0xf08, 1, 14, 0xf08, 1, 11, 0xf08, 1, 10, 0xf08],
    ),
    (
        "/interrupt-controller@0c000000",
        "interrupt-controller",
        &[],
    ),
    ("/interrupt-controller@0c000000", "#interrupt-cells", &[3]),
    ("/interrupt-controller@0c000000", "phandle", &[4]),
    ("/interrupt-controller@0c000000", "interrupt-parent", &[4]),
    (
        "/interrupt-controller@0c000000",
        "interrupts",
        &[1, 9, 0xf04],
    ),
    (
        "/interrupt-controller@10200a80",
        "reg",
        &[0, 0x10200a80, 0, 0x50],
    ),
    (
        "/interrupt-controller@10200a80",
        "interrupt-controller",
        &[],
    ),
    ("/interrupt-controller@10200a80", "#interrupt-cells", &[3]),
    ("/interrupt-controller@10200a80", "phandle", &[1]),
    ("/interrupt-controller@10200a80", "interrupt-parent", &[4]),
    (
        "/interrupt-controller@0c000000",
        "reg",
        &[0, 0xc000000, 0, 0x40000, 0, 0xc080000, 0, 0x200000],
    ),
    (
        "/reserved-memory/pipeline_region",
        "reg",
        &[0, 0x44600000, 0, 0x1000000],
    ),
    (
        "/hwtcon_v2@14000000",
        "reg",
        &[0, 0x14000000, 0, 0x10000, 0, 0x15000000, 0, 0x10000],
    ),
    (
        "/hwtcon_v2@14000000",
        "interrupts",
        &[
            0, 172, 8, 0, 184, 8, 0, 183, 8, 0, 195, 8, 0, 197, 8, 0, 179, 8, 0, 180, 8,
        ],
    ),
    ("/hwtcon_v2@14000000/epd", "dual_mode", &[1]),
    ("/hwtcon_v2@14000000/epd", "cfa_panel", &[0]),
    ("/hwtcon_v2@14000000/epd", "display_width", &[1272]),
    ("/hwtcon_v2@14000000/epd", "display_height", &[1696]),
    ("/hwtcon_v2@14000000/epd", "panel_width", &[1272]),
    ("/hwtcon_v2@14000000/epd", "panel_height", &[1696]),
    ("/cpus/cpu@0", "reg", &[0]),
    ("/cpus/cpu@1", "reg", &[1]),
];

use super::fdt::word;

#[cfg(feature = "bellatrix-cable")]
#[path = "ao5_connector.rs"]
mod connector;
#[path = "ao5_dma.rs"]
mod dma;
#[path = "ao5_irq.rs"]
mod irq;
#[cfg(feature = "sim-lid")]
#[path = "ao5_lid.rs"]
mod lid;
#[path = "ao5_memory.rs"]
mod memory;
#[cfg(feature = "bellatrix-power")]
#[path = "ao5_power.rs"]
mod power;

fn overlaps_guest(base: u64, limit: u64) -> bool {
    #[cfg(feature = "ram-shelf")]
    if base < (super::book::BASE + super::book::CAPACITY) as u64 && limit > super::book::BASE as u64
    {
        return true;
    }
    #[cfg(feature = "bellatrix-usb")]
    if base < (super::book::APPEND_BASE + super::book::CAPACITY) as u64
        && limit > super::book::APPEND_BASE as u64
    {
        return true;
    }
    // High placement guards every gap up to the end of the driver area.
    // This module is also compiled standalone by the entry diagnostics.
    #[cfg(feature = "high-ram")]
    {
        let start = inklab::RAM_BASE as u64;
        (base < start + 0x01e0_0000 && limit > start)
            || (base < 0x44080000 && limit > 0x44000000)
            || (base < 0x4980_8000 && limit > 0x4980_0000)
    }
    #[cfg(not(feature = "high-ram"))]
    {
        // Bellatrix QEMU has one additional DMA-only output surface.
        let end = if cfg!(feature = "bellatrix-mdp") {
            0x41800000
        } else {
            0x41400000
        };
        (base < end && limit > 0x40000000)
            || (base < 0x41e00000 && limit > 0x41800000)
            || (cfg!(feature = "bellatrix-cable") && base < 0x42012000 && limit > 0x42011000)
            || (cfg!(feature = "bellatrix-usb") && base < 0x42010000 && limit > 0x42000000)
            || (base < 0x44080000 && limit > 0x44000000)
    }
}

pub fn validate(data: &[u8]) -> Option<()> {
    // The saved AO5 header and simulator both start on CPU0.
    if word(data, 28)? != 0 {
        return None;
    }
    let mut seen = 0u64;
    #[cfg(feature = "bellatrix-usb")]
    let mut usb = 0u8;
    #[cfg(feature = "bellatrix-power")]
    let mut power_route = power::Routes::default();
    #[cfg(feature = "bellatrix-cable")]
    let mut connector_route = connector::Routes::default();
    #[cfg(feature = "sim-lid")]
    let mut lid_route = lid::Routes::default();
    let mut routes = irq::Routes::default();
    let mut display = dma::Routes::default();
    memory::validate(data, irq::enter, |path, key, value| {
        #[cfg(feature = "bellatrix-usb")]
        if path == b"/usb@11211000" {
            let bit = match key {
                b"compatible" if value == b"mediatek,mtu3\0" => 1,
                b"reg"
                    if value.len() == 32
                        && [0, 0x11211000, 0, 0x2dff, 0, 0x11213e00, 0, 0x100]
                            .into_iter()
                            .enumerate()
                            .all(|(n, v)| word(value, 4 * n) == Some(v)) =>
                {
                    2
                }
                b"interrupts"
                    if value.len() == 12
                        && word(value, 0)? == 0
                        && word(value, 4)? == 16
                        && word(value, 8)? == 8 =>
                {
                    4
                }
                b"dr_mode" if value == b"otg\0" => 8,
                b"status" if matches!(value, b"ok\0" | b"okay\0") => 16,
                b"compatible" | b"reg" | b"interrupts" | b"dr_mode" | b"status" => return None,
                _ => 0,
            };
            if usb & bit != 0 {
                return None;
            }
            usb |= bit;
        }
        #[cfg(feature = "bellatrix-power")]
        power_route.property(path, key, value)?;
        #[cfg(feature = "bellatrix-cable")]
        connector_route.property(path, key, value)?;
        #[cfg(feature = "sim-lid")]
        lid_route.property(path, key, value)?;
        routes.property(path, key, value)?;
        display.property(path, key, value)?;
        // Missing status means enabled. Include ancestors (root and /cpus)
        // and the optional Bellatrix power route outside the fixed cell table.
        if key == b"status" && !matches!(value, b"okay\0" | b"ok\0") {
            let power = cfg!(feature = "bellatrix-power")
                && matches!(path, b"/i2c@10019000" | b"/i2c@10019000/bd71828@4b");
            if power
                || REQUIRED.iter().any(|&(node, _, _)| {
                    node.as_bytes()
                        .strip_prefix(path)
                        .is_some_and(|suffix| suffix.is_empty() || suffix.starts_with(b"/"))
                })
            {
                return None;
            }
        }
        for (i, &(node, prop, expected)) in REQUIRED.iter().enumerate() {
            if node.as_bytes() != path || prop.as_bytes() != key {
                continue;
            }
            if seen & (1 << i) != 0 || value.len() != expected.len() * 4 {
                return None;
            }
            for (j, &cell) in expected.iter().enumerate() {
                if word(value, j * 4)? != cell as usize {
                    return None;
                }
            }
            seen |= 1 << i;
        }
        Some(())
    })?;
    #[cfg(feature = "bellatrix-usb")]
    if usb != 31 {
        return None;
    }
    #[cfg(feature = "bellatrix-power")]
    if !power_route.complete() {
        return None;
    }
    #[cfg(feature = "bellatrix-cable")]
    if !connector_route.complete() {
        return None;
    }
    #[cfg(feature = "sim-lid")]
    if !lid_route.complete() {
        return None;
    }
    (routes.complete() && display.complete() && seen == (1 << REQUIRED.len()) - 1).then_some(())
}
