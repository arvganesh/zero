//! Fixed display DMA routes for the AO5 simulators. Validate references
//! during the existing FDT walk, before any mutable global state exists.
use super::super::fdt::word;

const HWT: &[u8] = b"/hwtcon_v2@14000000";
const PIPE: &[u8] = b"/reserved-memory/pipeline_region";
const M4U: &[u8] = b"/iommu@10209000";
const SMI: &[u8] = b"/smi@14002000";
const LARB0: &[u8] = b"/larb@14003000";
const LARB1: &[u8] = b"/larb@15002000";
const MDP: &[u8] = b"/mdp_larb1";
const RDMA: &[u8] = b"/rdma@15007000";
const WROT: &[u8] = b"/wrot@1500a000";
const ENGINE: &[u8] = b"/rdma0@15007000";

// A consumer may precede its provider. Bind each reference to the same
// small slot as its provider's mandatory phandle, independent of order.
// ao5_irq rejects duplicate, zero, oversized and aliased phandles globally.
#[derive(Clone, Copy)]
enum Provider {
    Pipeline,
    Iommu,
    Common,
    Display,
    Image,
    Rotate,
    Engine,
}
enum Rule {
    Bytes(&'static [u8]),
    Cells(&'static [u32]),
    Link(Provider),
    Larbs,
    Ports(&'static [u8]),
}
use Provider::*;
use Rule::*;

// HWTCON's reg, interrupts, compatible and the pipeline's fixed bounds
// and no-map flag are already checked by ao5_fdt, ao5_irq and ao5_memory.
const RULES: &[(&[u8], &[u8], Rule)] = &[
    (HWT, b"iommus", Ports(&[0, 1, 2, 3, 4, 5, 6, 8, 9, 7])),
    (HWT, b"memory-region", Link(Pipeline)),
    (HWT, b"mediatek,larb", Link(Display)),
    (PIPE, b"phandle", Link(Pipeline)),
    (
        PIPE,
        b"compatible",
        Bytes(b"mediatek,pipeline-reserved-memory\0"),
    ),
    (M4U, b"phandle", Link(Iommu)),
    (M4U, b"compatible", Bytes(b"mediatek,mt8512-m4u\0")),
    (M4U, b"reg", Cells(&[0, 0x10209000, 0, 0x1000])),
    (M4U, b"interrupts", Cells(&[0, 75, 8])),
    (M4U, b"#iommu-cells", Cells(&[1])),
    (M4U, b"mediatek,larbs", Larbs),
    (SMI, b"phandle", Link(Common)),
    (
        SMI,
        b"compatible",
        Bytes(b"mediatek,mt8512-smi-common\0syscon\0"),
    ),
    (SMI, b"reg", Cells(&[0, 0x14002000, 0, 0x1000])),
    (LARB0, b"phandle", Link(Display)),
    (LARB0, b"compatible", Bytes(b"mediatek,mt8512-smi-larb\0")),
    (LARB0, b"reg", Cells(&[0, 0x14003000, 0, 0x1000])),
    (LARB0, b"mediatek,smi", Link(Common)),
    (LARB1, b"phandle", Link(Image)),
    (LARB1, b"compatible", Bytes(b"mediatek,mt8512-smi-larb\0")),
    (LARB1, b"reg", Cells(&[0, 0x15002000, 0, 0x1000])),
    (LARB1, b"mediatek,smi", Link(Common)),
    (MDP, b"compatible", Bytes(b"mediatek,mdp-larb\0")),
    (MDP, b"mediatek,larb-id", Cells(&[1])),
    (MDP, b"dma_mask_bit", Cells(&[34])),
    (MDP, b"dma-ranges", Cells(&[2, 0, 0, 0x40000000, 1, 0])),
    (MDP, b"iommus", Ports(&[32, 33])),
    (
        RDMA,
        b"compatible",
        Bytes(b"mediatek,mt8512-mdp-rdma\0mediatek,mt8512-mdp\0"),
    ),
    (RDMA, b"reg", Cells(&[0, 0x15007000, 0, 0x1000])),
    (RDMA, b"interrupts", Cells(&[0, 147, 8])),
    (RDMA, b"mediatek,larb", Link(Image)),
    (RDMA, b"iommus", Ports(&[32])),
    (WROT, b"phandle", Link(Rotate)),
    (WROT, b"compatible", Bytes(b"mediatek,mt8512-mdp-wrot\0")),
    (WROT, b"reg", Cells(&[0, 0x1500a000, 0, 0x1000])),
    (WROT, b"interrupts", Cells(&[0, 150, 8])),
    (WROT, b"mediatek,larb", Link(Image)),
    (WROT, b"iommus", Ports(&[33])),
    (ENGINE, b"phandle", Link(Engine)),
    (ENGINE, b"compatible", Bytes(b"mediatek,mdp\0")),
    (ENGINE, b"interrupts", Cells(&[0, 147, 8])),
    (ENGINE, b"mediatek,mdp_larb", Link(Image)),
    (ENGINE, b"iommus", Ports(&[32])),
    (ENGINE, b"mdp_rdma", Link(Engine)),
    (ENGINE, b"mdp_wrot0", Link(Rotate)),
];
const _: () = assert!(RULES.len() < 64);

// HWTCON intentionally spans these independently named subwindows. Never
// admit a different overlapping register page or a second M4U aperture.
const SUBWINDOWS: &[(&[u8], u64)] = &[
    (b"/syscon@14000000", 0x14000000),
    (SMI, 0x14002000),
    (LARB0, 0x14003000),
    (b"/syscon@15000000", 0x15000000),
    (b"/imgsys_mutex@15001000", 0x15001000),
    (LARB1, 0x15002000),
    (b"/jdec@15003000", 0x15003000),
    (b"/imgrz@15004000", 0x15004000),
    (b"/ovl_0@15005000", 0x15005000),
    (b"/wdma@15006000", 0x15006000),
    (RDMA, 0x15007000),
    (b"/rsz@15008000", 0x15008000),
    (b"/tdshp@15009000", 0x15009000),
    (WROT, 0x1500a000),
    (b"/gamma@1500b000", 0x1500b000),
    (b"/dth@1500c000", 0x1500c000),
    (b"/png@1500e000", 0x1500e000),
];

fn registers(path: &[u8], value: &[u8]) -> Option<()> {
    if value.is_empty() || !value.len().is_multiple_of(16) {
        return None;
    }
    for pair in value.chunks_exact(16) {
        let base = u64::from_be_bytes(pair[..8].try_into().ok()?);
        let size = u64::from_be_bytes(pair[8..].try_into().ok()?);
        let end = base.checked_add(size)?;
        if size == 0 || base < 0x1020a000 && end > 0x10209000 {
            return None;
        }
        if (base < 0x14010000 && end > 0x14000000 || base < 0x15010000 && end > 0x15000000)
            && !(size == 4096 && value.len() == 16 && SUBWINDOWS.contains(&(path, base)))
        {
            return None;
        }
    }
    Some(())
}

#[derive(Default)]
pub(super) struct Routes {
    seen: u64,
    handles: [u8; 7],
}

impl Routes {
    fn bind(&mut self, provider: Provider, value: &[u8]) -> Option<()> {
        let id = u8::try_from(u32::from_be_bytes(value.try_into().ok()?)).ok()?;
        let slot = &mut self.handles[provider as usize];
        if id == 0 || (*slot != 0 && *slot != id) {
            return None;
        }
        *slot = id;
        Some(())
    }

    fn ports(&mut self, value: &[u8], ports: &[u8]) -> Option<()> {
        if value.len() != ports.len() * 8 {
            return None;
        }
        for (pair, &port) in value.chunks_exact(8).zip(ports) {
            self.bind(Iommu, &pair[..4])?;
            if word(pair, 4)? != usize::from(port) {
                return None;
            }
        }
        Some(())
    }

    pub(super) fn property(&mut self, path: &[u8], key: &[u8], value: &[u8]) -> Option<()> {
        if key == b"reg" && !matches!(path, HWT | M4U) && !path.get(1..)?.contains(&b'/') {
            registers(path, value)?;
        }
        if key == b"compatible" {
            for item in value.split(|&c| c == 0) {
                let valid = match item {
                    b"mediatek,hwtcon_v2" => path == HWT,
                    b"mediatek,pipeline-reserved-memory" => path == PIPE,
                    b"mediatek,mt8512-m4u" => path == M4U,
                    b"mediatek,mt8512-smi-common" => path == SMI,
                    b"mediatek,mt8512-smi-larb" => matches!(path, LARB0 | LARB1),
                    b"mediatek,mt8512-mdp-rdma" => path == RDMA,
                    b"mediatek,mt8512-mdp-wrot" => path == WROT,
                    b"mediatek,mdp" => path == ENGINE,
                    b"mediatek,mdp-larb" => path == MDP,
                    _ => true,
                };
                if !valid {
                    return None;
                }
            }
        }
        if !matches!(
            path,
            b"" | HWT | PIPE | M4U | SMI | LARB0 | LARB1 | MDP | RDMA | WROT | ENGINE
        ) {
            // Only HWTCON owns reserved pipeline memory on the captured
            // board. Check other observed M4U clients for route aliases.
            if key == b"memory-region" {
                return None;
            }
            if key == b"iommus" {
                let ports: &[u8] = match path {
                    b"/jdec@15003000" => &[36, 37, 38, 39],
                    b"/imgrz@15004000" => &[40, 41, 42],
                    b"/ovl_0@15005000" | b"/ovl_1@15005000" => &[34],
                    b"/wdma@15006000" => &[35],
                    b"/png@1500e000" => &[43, 44, 45, 46, 47, 48],
                    b"/dmaheap_test0" | b"/dmaheap_test1" | b"/iommu_test" => &[8],
                    _ => return None,
                };
                self.ports(value, ports)?;
            }
            return Some(());
        }
        for (i, &(node, name, ref rule)) in RULES.iter().enumerate() {
            if path != node || key != name {
                continue;
            }
            match rule {
                Bytes(expected) if value == *expected => (),
                Cells(expected) if value.len() == expected.len() * 4 => {
                    for (j, &cell) in expected.iter().enumerate() {
                        if word(value, 4 * j)? != cell as usize {
                            return None;
                        }
                    }
                }
                Link(provider) => self.bind(*provider, value)?,
                Larbs if value.len() == 8 => {
                    self.bind(Display, &value[..4])?;
                    self.bind(Image, &value[4..])?;
                }
                Ports(ports) => self.ports(value, ports)?,
                _ => return None,
            }
            self.seen |= 1 << i;
            return Some(());
        }
        if key == b"status" && !matches!(value, b"okay\0" | b"ok\0")
            || key.starts_with(b"iommu")
            || key.starts_with(b"dma-")
            || matches!(
                key,
                b"#iommu-cells"
                    | b"dma_mask_bit"
                    | b"memory-region"
                    | b"mediatek,smi"
                    | b"mediatek,mdp_larb"
            )
            || key.starts_with(b"mediatek,larb")
            || key.starts_with(b"interrupt") && !matches!(path, b"" | HWT)
        {
            return None;
        }
        Some(())
    }

    pub(super) fn complete(&self) -> bool {
        self.seen == (1 << RULES.len()) - 1
    }
}
