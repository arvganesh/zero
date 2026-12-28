"""Check the saved AO5 display resource graph, without opening any device."""
import struct

from . import ram_map
from .pmic_map import GIC, I2C, PINS, PMIC, SYSIRQ, _cells, _check

HWT = "/hwtcon_v2@14000000"
PANEL = HWT + "/epd"
PIPE = "/reserved-memory/pipeline_region"
M4U = "/iommu@10209000"
GCE = "/gce_mbox@10238000"
SMI = "/smi@14002000"
LARB0, LARB1 = "/larb@14003000", "/larb@15002000"
MMSYS, IMGSYS = "/syscon@14000000", "/syscon@15000000"
TOP, INFRA, SCP = "/syscon@10000000", "/syscon@10001000", "/syscon@10006000"
DVFS = "/dvfsrc@10012000"
BUCK, VCORE = PMIC + "/regulators/BUCK2", DVFS + "/dvfsrc-vcore"
OPP = "/opp_table_hwtcon"
MUTEX, RDMA, WROT = "/imgsys_mutex@15001000", "/rdma@15007000", "/wrot@1500a000"
WINDOWS = ((0x14000000, 0x10000), (0x15000000, 0x10000))
PORTS = (0, 1, 2, 3, 4, 5, 6, 8, 9, 7)
IRQS = dict(wb_frame_done=172, lut_frame_done=184, lut_release=183, dpi_update_done=195,
            tcon_end=197, pixel_lut_collision=179, dpi_sof=180)
SPIS = dict(**IRQS, m4u=75, gce=82, mutex=146, rdma=147, wrot=150)
CLOCKS = ("pipeline0 pipeline1 pipeline2 pipeline3 pipeline4 pipeline5 pipeline7 "
          "dpi_tmp0 dpi_tmp1 mm_sel pll_d2 pll_d3")


def _names(names):
    return names.replace(" ", "\0").encode("ascii") + b"\0"


def _reg(*windows):
    return b"".join(struct.pack(">QQ", start, size) for start, size in windows)


class _Route:
    """Compare edges by provider identity. Numeric phandles can be renumbered."""

    def __init__(self, nodes):
        self.nodes = nodes
        self.handles = {}
        seen = set()
        for path, props in nodes.items():
            handle = props.get("phandle", props.get("linux,phandle"))
            if handle is None:
                continue
            if (len(handle) != 4 or handle in (_cells(0), _cells(0xffffffff))
                    or props.get("linux,phandle", handle) != handle or handle in seen):
                raise ValueError("Invalid or ambiguous AO5 phandle")
            seen.add(handle)
            self.handles[path] = handle

    def refs(self, *items):
        try:
            return b"".join(self.handles[i] if isinstance(i, str) else _cells(i) for i in items)
        except KeyError as exc:
            raise ValueError(f"Missing display provider {exc.args[0]}") from None

    def indexed(self, provider, indices):
        return b"".join(self.refs(provider, i) for i in indices)

    def check(self, path, compatible=None, size=None, **props):
        if compatible:
            props["compatible"] = _names(compatible)
        if size:
            props["reg"] = _reg((int(path.rsplit("@", 1)[1], 16), size))
        _check(self.nodes, path, props)
        node = self.nodes[path]
        if "interrupts" in props and "interrupt-parent" not in props:
            if node.get("interrupt-parent", self.refs(SYSIRQ)) != self.refs(SYSIRQ):
                raise ValueError(f"Unexpected interrupt domain at {path}")
        if {"iommu-map", "iommu-map-mask", "dma-ranges", "dma-coherent", "dma-noncoherent"} & (
                node.keys() - props.keys()):
            raise ValueError(f"Unexpected DMA translation at {path}")


def _resources(route):
    check, ref = route.check, route.refs
    check("", "mediatek,mt8110 mediatek,mt8512", model=b"MT8113 Bellatrix device for AO5\0",
          **{"interrupt-parent": ref(SYSIRQ)})
    irq = {"interrupt-controller": b"", "#interrupt-cells": _cells(3), "interrupt-parent": ref(GIC)}
    check(GIC, "arm,gic-v3", reg=_reg((0x0c000000, 0x40000), (0x0c080000, 0x200000)), **irq)
    check(SYSIRQ, "mediatek,mt8512-sysirq mediatek,mt6577-sysirq", 0x50, **irq)
    for path, provider in ((TOP, "topckgen"), (INFRA, "infrasys"), (MMSYS, "mmsys"),
                           (IMGSYS, "imgsys"), ("/syscon@13002000", "ipsys")):
        check(path, f"mediatek,mt8512-{provider} syscon", 0x1000, **{"#clock-cells": _cells(1)})
    check("/oscillator@0", "fixed-clock", **{"#clock-cells": _cells(0),
          "clock-frequency": _cells(26000000), "clock-output-names": _names("clk26m")})
    check(SCP, "mediatek,mt8512-scpsys syscon", 0x1000, infracfg=ref(INFRA), smi_comm=ref(SMI),
          clocks=(ref(TOP, 96, MMSYS, 12, MMSYS, 13)
                  + route.indexed("/syscon@13002000", (4, 5, 0, 6, 3, 8, 1, 9, 2))
                  + ref(TOP, 84, TOP, 118, TOP, 95, INFRA, 50, TOP, 72, INFRA, 27, INFRA, 31, TOP, 113)),
          **{"#power-domain-cells": _cells(1), "clock-names": _names(
              "mm mm-0 mm-1 ipsys ip0-0 ip0-1 ip0-2 ip0-3 ip1-0 ip1-1 ip2-0 ip2-1 "
              "dsp dsp1 dsp-0 dsp-1 audafe audafe-0 audsrc usb")})
    check(SMI, "mediatek,mt8512-smi-common syscon", 0x1000,
          clocks=route.indexed(MMSYS, (10, 10, 12, 13)),
          **{"clock-names": _names("apb smi gals0 gals1"), "power-domains": ref(SCP, 0)})
    for index, (path, clock, gate) in enumerate(((LARB0, MMSYS, 11), (LARB1, IMGSYS, 9))):
        check(path, "mediatek,mt8512-smi-larb", 0x1000, clocks=ref(clock, gate, clock, gate),
              **{"clock-names": _names("apb smi"), "power-domains": ref(SCP, index),
                 "mediatek,smi": ref(SMI)})
    check(M4U, "mediatek,mt8512-m4u", 0x1000, interrupts=_cells(0, 75, 8),
          clocks=ref("/oscillator@0"), **{"#iommu-cells": _cells(1), "clock-names": _names("bclk"),
                                        "mediatek,larbs": ref(LARB0, LARB1)})
    check(GCE, "mediatek,mt8512-gce", 0x4000, interrupts=_cells(0, 82, 8),
          clocks=ref(INFRA, 1, INFRA, 14), **{"clock-names": _names("gce gce-timer"),
          "#mbox-cells": _cells(3), "#gce-event-cells": _cells(1), "#gce-subsys-cells": _cells(2)})


def _supplies(route):
    check, ref = route.check, route.refs
    check(I2C, "mediatek,mt8512-i2c", reg=_reg((0x10019000, 0x100), (0x11000100, 0x80)),
          interrupts=_cells(0, 127, 8), clocks=ref(INFRA, 42, INFRA, 25),
          **{"#address-cells": _cells(1), "#size-cells": _cells(0), "clock-names": _names("main dma")})
    check(PMIC, "rohm,bd71828", reg=_cells(0x4b), interrupts=_cells(62, 8),
          **{"interrupt-parent": ref(PINS)})
    check(PMIC + "/regulators")
    check(BUCK, **{"regulator-name": _names("buck_vcore"), "regulator-always-on": b"",
                   "regulator-min-microvolt": _cells(500000), "regulator-max-microvolt": _cells(2000000)})
    check(DVFS, "mediatek,mt8512-dvfsrc", 0x1000, clocks=ref(INFRA, 20),
          **{"clock-names": _names("dvfsrc"), "#interconnect-cells": _cells(1)})
    check(VCORE, **{"regulator-name": _names("dvfsrc-vcore"), "regulator-always-on": b"",
                    "regulator-min-microvolt": _cells(650000), "regulator-max-microvolt": _cells(800000)})
    check(OPP, "operating-points-v2")
    for i, (hz, uv) in enumerate(((120000000, 650000), (240000000, 700000), (320000000, 800000))):
        check(f"{OPP}/opp-{i}", **{"opp-hz": _cells(0, hz), "opp-microvolt": _cells(uv)})
    check(PINS, "mediatek,mt8512-pinctrl mediatek,mt8113-pinctrl", 0x1000, interrupts=_cells(0, 86, 4),
          **{"#interrupt-cells": _cells(2), "interrupt-controller": b""})
    active, inactive = PINS + "/hwtconactive", PINS + "/hwtconinactive"
    check(active)
    check(inactive)
    pins = (4, 109, 5, 108, 6, 105, 98, 106, 97, 87, 96, 2, 95, 3, 101, 92, 7, 94, 99, 110, 111, 93)
    check(active + "/pins_cmd_dat", pinmux=_cells(*(p << 8 | (1 if p < 8 else 3) for p in pins)),
          **{"output-low": b"", "drive-strength": _cells(10)})
    check(active + "/pins_cmd_dat_107", pinmux=_cells(0x6b03),
          **{"output-low": b"", "drive-strength": _cells(6)})
    off = (*pins[:19], 107, *pins[19:], 102, 103, 104)
    check(inactive + "/pins_cmd_dat", pinmux=_cells(*(p << 8 for p in off)), **{"input-enable": b""})


def _mdp(route):
    check, ref = route.check, route.refs
    check("/mdp_larb1", "mediatek,mdp-larb", iommus=ref(M4U, 32, M4U, 33), dma_mask_bit=_cells(34),
          **{"mediatek,larb-id": _cells(1), "dma-ranges": _cells(2, 0, 0, 0x40000000, 1, 0)})
    check(MUTEX, "mediatek,mt8512-imgsys-mutex syscon", 0x1000, interrupts=_cells(0, 146, 8))
    check(RDMA, "mediatek,mt8512-mdp-rdma mediatek,mt8512-mdp", 0x1000, interrupts=_cells(0, 147, 8),
          iommus=ref(M4U, 32), clocks=ref(IMGSYS, 0), mboxes=ref(GCE, 3, 0, 1),
          **{"mediatek,larb": ref(LARB1), "mediatek,gce": ref(GCE),
             "mt8512-mdp-dvfsrc-vcore-supply": ref(VCORE)})
    check(WROT, "mediatek,mt8512-mdp-wrot", 0x1000, interrupts=_cells(0, 150, 8),
          iommus=ref(M4U, 33), clocks=ref(IMGSYS, 3),
          **{"clock-names": _names("MDP_WROT0"), "mediatek,larb": ref(LARB1)})
    mdp = "/rdma0@15007000"
    check(mdp, "mediatek,mdp", interrupts=_cells(0, 147, 8), mboxes=ref(GCE, 4, 0, 1),
          iommus=ref(M4U, 32), clocks=ref(IMGSYS, 0), imgsys_config=ref(IMGSYS),
          img_mutex=ref(MUTEX), mdp_rdma=ref(mdp), mdp_wrot0=ref(WROT),
          **{"mediatek,mdp_larb": ref(LARB1), "mediatek,mdp_gce": ref(GCE),
             "mdp-dvfsrc-vcore-supply": ref(VCORE), "clock-names": _names("MDP_RDMA0")})


def _display(route):
    check, ref = route.check, route.refs
    check(PIPE, "mediatek,pipeline-reserved-memory", **{"no-map": b""})
    check(HWT, "mediatek,hwtcon_v2", reg=_reg(*WINDOWS), status=_names("okay"),
          interrupts=b"".join(_cells(0, spi, 8) for spi in IRQS.values()),
          clocks=route.indexed(MMSYS, range(9)) + route.indexed(TOP, (96, 15, 18)),
          mboxes=ref(GCE, 0, 0xffffffff, 4, GCE, 1, 0, 4, GCE, 2, 0, 4),
          iommus=route.indexed(M4U, PORTS), interconnects=ref(DVFS, 8, DVFS, 0),
          color_format=_cells(1), specified_mmsysclk=_cells(416000000), specified_vcore=_cells(800000),
          **{"clock-names": _names(CLOCKS), "mediatek,larb": ref(LARB0), "memory-region": ref(PIPE),
             "vcore-supply": ref(BUCK), "hwtcon-dvfsrc-vcore-supply": ref(VCORE),
             "interconnect-names": _names("icc-bw"), "operating-points-v2": ref(OPP),
             "hwtcon-opp": ref(OPP), "pinctrl-names": _names("active inactive"),
             "pinctrl-0": ref(PINS + "/hwtconactive"), "pinctrl-1": ref(PINS + "/hwtconinactive")})
    check(PANEL, status=_names("okay"), dual_mode=_cells(1), cfa_panel=_cells(0),
          panel_width=_cells(1272), panel_height=_cells(1696), panel_rotate=_cells(0),
          display_width=_cells(1272), display_height=_cells(1696), panel_dpi_clk=_cells(120000000),
          panel_output_8bit=_cells(0), panel_waveform_type=_cells(4), ddr_select=_cells(0),
          wb_buffer_start_x=_cells(0), wb_buffer_start_y=_cells(0))


def _conflicts(route):
    # HWTCON intentionally spans smaller top-level MMIO nodes. Only the saved
    # 4 KiB subwindows are expected. M4U and GCE have no such aliases.
    pages = ("syscon - smi larb", "syscon imgsys_mutex larb jdec imgrz ovl_0 wdma rdma "
             "rsz tdshp wrot gamma dth - png")
    allowed = {}
    for (base, _), names in zip(WINDOWS, pages):
        for i, name in enumerate(names.split()):
            address = base + i * 4096
            if name != "-":
                allowed[f"/{name}@{address:x}"] = _reg((address, 4096))
    watched = (*WINDOWS, (0x10209000, 0x1000), (0x10238000, 0x4000))
    pipeline, domain = route.refs(PIPE), route.refs(SYSIRQ)
    owners = {HWT, M4U, GCE, MUTEX, RDMA, WROT, "/rdma0@15007000"}
    for path, props in route.nodes.items():
        if path != HWT and (b"mediatek,hwtcon_v2" in props.get("compatible", b"").split(b"\0")
                            or pipeline in props.get("memory-region", b"")):
            raise ValueError("Ambiguous display controller or pipeline owner")
        if path not in owners and path.count("/") == 1 and props.get("interrupt-parent", domain) == domain:
            interrupts = props.get("interrupts", b"")
            if len(interrupts) % 12 or any(kind == 0 and spi in SPIS.values()
                                           for kind, spi, _ in struct.iter_unpack(">3I", interrupts)):
                raise ValueError("Unexpected display interrupt alias")
        if path in (HWT, M4U, GCE) or path.count("/") != 1 or "reg" not in props:
            continue
        reg = props["reg"]
        if not reg or len(reg) % 16:
            raise ValueError("Invalid top-level AO5 register extent")
        for start, size in struct.iter_unpack(">QQ", reg):
            if not size or start + size >= 1 << 64:
                raise ValueError("Invalid top-level AO5 register range")
            if any(start < base + span and base < start + size for base, span in watched):
                if allowed.get(path) != reg:
                    raise ValueError("Unexpected overlap with display MMIO")


def validate(dtb: bytes) -> dict:
    """Resolve the captured resource graph and bound the vendor dual-mode working area."""
    if not isinstance(dtb, (bytes, bytearray)) or len(dtb) > ram_map.DTB_LIMIT - ram_map.DTB:
        raise ValueError("Expected a saved AO5 DTB")
    dtb = bytes(dtb)
    reserved, end = ram_map._tree(dtb)
    ram_map._disjoint([*reserved, (ram_map.DTB, end, "DTB")])
    nodes = ram_map._nodes(dtb)
    route = _Route(nodes)
    _resources(route)
    _supplies(route)
    _mdp(route)
    _display(route)
    _conflicts(route)
    start, size = struct.unpack(">QQ", nodes[PIPE]["reg"])
    width, height = (int.from_bytes(nodes[PANEL]["display_" + axis], "big") for axis in ("width", "height"))
    work = start + (7 << 20)
    limit = work + 4 * width * height
    if not start < work < limit <= start + size:
        raise ValueError("Dual-mode display working area exceeds reserved memory")
    return dict(hardware_ready=False, panel=dict(width=width, height=height, monochrome=True, dual_mode=True),
                windows=[dict(base=a, size=s) for a, s in WINDOWS],
                pipeline=dict(start=start, end=start + size, work_start=work, work_end=limit),
                interrupts={name: dict(spi=spi, intid=spi + 32, flags=8)
                            for name, spi in SPIS.items()},
                dma=dict(iommu=0x10209000, smi=0x14002000, larb0=0x14003000, larb1=0x15002000,
                         hwtcon_ports=list(PORTS), mdp_ports=[32, 33]),
                mailbox=dict(base=0x10238000, hwtcon_channels=[0, 1, 2], mdp_channels=[3, 4]),
                clocks=dict(names=CLOCKS.split(), panel_dpi_hz=120000000, specified_mmsys_hz=416000000),
                supplies=["buck_vcore", "dvfsrc-vcore"])
