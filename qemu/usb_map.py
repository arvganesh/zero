"""Check the captured AO5 USB resource graph offline, without opening USB."""
import argparse
import json
import os
from pathlib import Path
import stat
import struct

from . import ram_map
from .display_map import INFRA, MMSYS, SCP, TOP, _Route, _names, _reg
from .pmic_map import GIC, PINS, SYSIRQ, _cells, _check


USB = "/usb@11211000"
XHCI = USB + "/xhci@11210000"
TPHY = "/usb-phy@11cc0000"
PORT = TPHY + "/usb-phy@11cc0000"
OTHER = TPHY + "/usb-phy@11c40000"
OSC = "/oscillator@0"
IPSYS = "/syscon@13002000"
EXTCON = "/extcon_iddig"
PINCFG = "/syscfg_pctl_a@10005000"
VBUS = PINS + "/usbvbus_det_pins_default"
CLOCKS = "sys_ck ref_ck mcu_ck xhci_ck"
WINDOWS = ((0x11211000, 0x2dff), (0x11213e00, 0x100), (0x11210000, 0x1000),
           (0x11cc0000, 0x400), (0x11c40000, 0x400))
MAX_SIZE = 512 << 10


def _providers(route):
    check, ref = route.check, route.refs
    check("", "mediatek,mt8110 mediatek,mt8512", model=b"MT8113 Bellatrix device for AO5\0",
          **{"#address-cells": _cells(2), "#size-cells": _cells(2), "interrupt-parent": ref(SYSIRQ)})
    irq = {"interrupt-controller": b"", "#interrupt-cells": _cells(3), "interrupt-parent": ref(GIC)}
    check(GIC, "arm,gic-v3", reg=_reg((0x0c000000, 0x40000), (0x0c080000, 0x200000)),
          interrupts=_cells(1, 9, 0xf04), **irq)
    check(SYSIRQ, "mediatek,mt8512-sysirq mediatek,mt6577-sysirq", 0x50, **irq)
    check(OSC, "fixed-clock", **{"#clock-cells": _cells(0),
          "clock-frequency": _cells(26_000_000), "clock-output-names": _names("clk26m")})
    for path, provider in ((TOP, "topckgen"), (INFRA, "infrasys"), (MMSYS, "mmsys"), (IPSYS, "ipsys")):
        check(path, f"mediatek,mt8512-{provider} syscon", 0x1000, **{"#clock-cells": _cells(1)})
    # The USB domain's clock is the last named input to SCPSYS. Check the
    # entire array because specifier widths depend on each source provider.
    check(SCP, "mediatek,mt8512-scpsys syscon", 0x1000, infracfg=ref(INFRA),
          clocks=(ref(TOP, 96, MMSYS, 12, MMSYS, 13)
                  + route.indexed(IPSYS, (4, 5, 0, 6, 3, 8, 1, 9, 2))
                  + ref(TOP, 84, TOP, 118, TOP, 95, INFRA, 50, TOP, 72, INFRA, 27, INFRA, 31, TOP, 113)),
          **{"#power-domain-cells": _cells(1), "clock-names": _names(
              "mm mm-0 mm-1 ipsys ip0-0 ip0-1 ip0-2 ip0-3 ip1-0 ip1-1 ip2-0 ip2-1 "
              "dsp dsp1 dsp-0 dsp-1 audafe audafe-0 audsrc usb")})
    check(PINCFG, "mediatek,mt8512-pctl-a-syscfg syscon", 0x1000)
    check(PINS, "mediatek,mt8512-pinctrl mediatek,mt8113-pinctrl", 0x1000,
          interrupts=_cells(0, 86, 4), **{"gpio-controller": b"", "#gpio-cells": _cells(2),
          "interrupt-controller": b"", "#interrupt-cells": _cells(2),
          "pins-are-numbered": b"", "mediatek,pctl-regmap": ref(PINCFG)})


def _peripheral(route):
    ref = route.refs

    def exact(path, **props):
        _check(route.nodes, path, props)
        # No unobserved role switch, power supply, reset or address overrides.
        if route.nodes[path].keys() - props.keys() - {"status", "phandle"}:
            raise ValueError("Unexpected USB resource property")

    bus = {"#address-cells": _cells(2), "#size-cells": _cells(2), "ranges": b""}
    exact(USB, compatible=_names("mediatek,mtu3"), reg=_reg(*WINDOWS[:2]), status=b"okay\0",
          interrupts=_cells(0, 16, 8), clocks=ref(INFRA, 48, TOP, 111, INFRA, 0, INFRA, 49),
          phys=ref(PORT, 3), extcon=ref(EXTCON), dr_mode=b"otg\0", **bus,
          **{"reg-names": _names("mac ippc"), "clock-names": _names(CLOCKS),
             "power-domains": ref(SCP, 8), "mediatek,force-vbus": b"", "mediatek,clk-mgr": b""})
    exact(XHCI, compatible=_names("mediatek,mt8512-xhci"), reg=_reg(WINDOWS[2]), status=b"okay\0",
          interrupts=_cells(0, 52, 8), clocks=ref(OSC, OSC),
          **{"reg-names": _names("mac"), "clock-names": _names("sys_ck ref_ck")})
    exact(TPHY, compatible=_names("mediatek,generic-tphy-v2"), clocks=ref(TOP, 111),
          status=b"okay\0", **bus, **{"clock-names": _names("u3phya_ref")})
    port = {"#phy-cells": _cells(1), "clocks": ref(OSC), "clock-names": _names("ref"),
            "status": b"okay\0"}
    exact(PORT, reg=_reg(WINDOWS[3]), **port,
          **{"mediatek,discth": _cells(15), "mediatek,eye-term": _cells(7),
             "mediatek,eye-vrt": _cells(7), "mediatek,rev6": _cells(1)})
    exact(OTHER, reg=_reg(WINDOWS[4]), **port)
    exact(EXTCON, compatible=_names("linux,extcon-usb-gpio"),
          **{"vbus-gpios": ref(PINS, 16, 1), "pinctrl-names": _names("default"), "pinctrl-0": ref(VBUS)})
    exact(VBUS)
    exact(VBUS + "/pins_cmd_dat", pinmux=_cells(0x1000), **{"input-enable": b"", "bias-disable": b""})


def _conflicts(route):
    identities = {b"mediatek,mtu3": USB, b"mediatek,mt8512-xhci": XHCI,
                  b"mediatek,generic-tphy-v2": TPHY, b"linux,extcon-usb-gpio": EXTCON}
    domains = (route.refs(SYSIRQ), route.refs(GIC))
    for path, props in route.nodes.items():
        if "linux,phandle" in props:
            raise ValueError("Unexpected phandle alias")
        for item in props.get("compatible", b"").split(b"\0"):
            if item in identities and identities[item] != path:
                raise ValueError("Duplicate USB resource")
        if path != USB and "phys" in props:
            raise ValueError("Ambiguous AO5 PHY consumer")
        if (path.startswith((USB + "/", TPHY + "/", VBUS + "/", EXTCON + "/"))
                and path not in (XHCI, PORT, OTHER, VBUS + "/pins_cmd_dat")):
            raise ValueError("Unexpected USB child")
        if path.count("/") != 1 or path == USB:
            continue
        if "interrupts-extended" in props:
            raise ValueError("Unexpected interrupt route")
        if props.get("interrupt-parent", domains[0]) in domains:
            irqs = props.get("interrupts", b"")
            if len(irqs) % 12 or any(kind == 0 and spi in (16, 52)
                                     for kind, spi, _ in struct.iter_unpack(">3I", irqs)):
                raise ValueError("Conflicting USB interrupt")
        if "reg" not in props:
            continue
        reg = props["reg"]
        if not reg or len(reg) % 16:
            raise ValueError("Invalid top-level AO5 resource")
        for start, size in struct.iter_unpack(">QQ", reg):
            end = start + size
            if not size or end >= 1 << 64 or any(start < a + n and a < end for a, n in WINDOWS):
                raise ValueError("Invalid or overlapping USB resource")


def validate(dtb: bytes) -> dict:
    """Return fixed device-tree facts only. Do not infer negotiated speed or role."""
    if not isinstance(dtb, (bytes, bytearray)) or not 40 <= len(dtb) <= MAX_SIZE:
        raise ValueError("Expected a bounded AO5 USB tree")
    data = bytes(dtb)
    try:
        tuple(ram_map.reservations(data))
        route = _Route(ram_map._nodes(data))
        _providers(route)
        _peripheral(route)
        _conflicts(route)
    except (ValueError, struct.error):
        raise ValueError("Invalid or ambiguous AO5 USB resource graph") from None
    return dict(hardware_ready=False, compatible="mediatek,mtu3", dr_mode="otg",
                mac_base=WINDOWS[0][0], mac_size=WINDOWS[0][1],
                ippc_base=WINDOWS[1][0], ippc_size=WINDOWS[1][1],
                spi=16, intid=48, irq_flags=8, power_domain=8,
                clocks=CLOCKS.split(), oscillator_hz=26_000_000,
                phy=dict(base=WINDOWS[3][0], size=WINDOWS[3][1], type=3, version=2),
                xhci=dict(base=WINDOWS[2][0], size=WINDOWS[2][1], spi=52, intid=84, irq_flags=8),
                vbus=dict(gpio=16, active_low=True, force_vbus=True),
                enumeration_verified=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dtb", type=Path, help="Saved AO5 hardware.dtb")
    path = parser.parse_args().dtb
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or not 40 <= info.st_size <= MAX_SIZE:
            raise ValueError
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            if not os.path.samestat(info, os.fstat(fd)):
                raise ValueError
            raw = source.read(MAX_SIZE + 1)
        if len(raw) != info.st_size:
            raise ValueError
        print(json.dumps(validate(raw), indent=2))
    except (OSError, ValueError):
        parser.error("Expected a bounded regular AO5 tree with the captured USB resources")
