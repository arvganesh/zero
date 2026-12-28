"""Offline check of the Bellatrix AO5 I2C1 telemetry route in a saved device tree."""
import argparse
import json
from pathlib import Path
import struct

from .inspect_ao5 import reservations
from .ram_map import _nodes

I2C = "/i2c@10019000"
PMIC = I2C + "/bd71828@4b"
SECONDARY = I2C + "/bd71828@4d"
PINS = "/pinctrl@1000b000"
SYSIRQ = "/interrupt-controller@10200a80"
GIC = "/interrupt-controller@0c000000"
WINDOWS = ((0x10019000, 0x100), (0x11000100, 0x80))


def _cells(*values):
    return struct.pack(f">{len(values)}I", *values)


def _check(nodes, name, expected):
    props = nodes.get(name)
    if props is None or props.get("status", b"okay\0") != b"okay\0":
        raise ValueError(f"Missing or disabled AO5 node {name or '/'}")
    for key, value in expected.items():
        if props.get(key) != value:
            raise ValueError(f"Unexpected AO5 {name or '/'} {key}")
    if {"interrupts-extended", "interrupt-map", "interrupt-map-mask"} & props.keys():
        raise ValueError(f"Ambiguous interrupt route at {name or '/'}")
    if "phandle" in expected:
        handle = expected["phandle"]
        for other, attributes in nodes.items():
            if other != name and handle in (attributes.get("phandle"), attributes.get("linux,phandle")):
                raise ValueError(f"Duplicate phandle for {name}")
        if props.get("linux,phandle", handle) != handle:
            raise ValueError(f"Inconsistent phandle for {name}")


def validate(dtb: bytes, *, current=False) -> dict:
    """Require the observed AO5 route, including both interrupt domains and DMA.

    No bus access. Addresses are taken from the binary tree, in bytes, with
    the 7-bit PMIC slave address kept distinct from the auxiliary interface.
    """
    if not 40 <= len(dtb) <= 0x80000:
        raise ValueError("Expected an AO5 DTB within the 512 KiB capture slot")
    data = bytes(dtb)
    tuple(reservations(data))  # Check the header and walk to its reservation terminator.
    nodes = _nodes(data)
    _check(nodes, "", {"model": b"MT8113 Bellatrix device for AO5\0",
                       "#address-cells": _cells(2), "#size-cells": _cells(2),
                       "interrupt-parent": _cells(1)})
    _check(nodes, "/aliases", {"i2c1": I2C.encode() + b"\0"})
    irq = {"interrupt-controller": b"", "#interrupt-cells": _cells(3),
           "interrupt-parent": _cells(4)}
    _check(nodes, GIC, {**irq, "compatible": b"arm,gic-v3\0", "phandle": _cells(4),
                        "reg": _cells(0, 0x0c000000, 0, 0x40000, 0, 0x0c080000, 0, 0x200000)})
    _check(nodes, SYSIRQ, {**irq, "compatible": b"mediatek,mt8512-sysirq\0mediatek,mt6577-sysirq\0",
                           "phandle": _cells(1), "reg": _cells(0, 0x10200a80, 0, 0x50)})
    _check(nodes, PINS, {"compatible": b"mediatek,mt8512-pinctrl\0mediatek,mt8113-pinctrl\0",
                         "phandle": _cells(0x16), "interrupt-controller": b"",
                         "#interrupt-cells": _cells(2), "interrupts": _cells(0, 86, 4),
                         "reg": _cells(0, 0x1000b000, 0, 0x1000)})
    _check(nodes, "/syscon@10001000", {"compatible": b"mediatek,mt8512-infrasys\0syscon\0",
                                       "#clock-cells": _cells(1), "phandle": _cells(3),
                                       "reg": _cells(0, 0x10001000, 0, 0x1000)})
    _check(nodes, I2C, {"compatible": b"mediatek,mt8512-i2c\0", "status": b"okay\0",
                        "reg": b"".join(struct.pack(">QQ", *pair) for pair in WINDOWS),
                        "#address-cells": _cells(1), "#size-cells": _cells(0),
                        "interrupts": _cells(0, 127, 8), "clock-frequency": _cells(1000000),
                        "clock-names": b"main\0dma\0", "clocks": _cells(3, 42, 3, 25)})
    for path in (I2C, PINS):
        if nodes[path].get("interrupt-parent", _cells(1)) != _cells(1):
            raise ValueError("Unexpected AO5 sysirq parent")
    _check(nodes, PMIC, {"compatible": b"rohm,bd71828\0", "reg": _cells(0x4b),
                         "status": b"okay\0", "interrupt-parent": _cells(0x16),
                         "interrupts": _cells(62, 8), "wakeup-source": b"",
                         "interrupt-controller": b"", "#interrupt-cells": _cells(2),
                         "system-power-controller": b""})
    _check(nodes, SECONDARY, {"compatible": b"rohm,bd71828_h\0", "reg": _cells(0x4d),
                              "status": b"okay\0"})
    for path, props in nodes.items():
        if path.startswith(I2C + "/") and path.count("/") == 2 and path not in (PMIC, SECONDARY):
            raise ValueError("Unexpected additional AO5 I2C1 address")
        if path == I2C or path.count("/") != 1 or "reg" not in props:
            continue
        reg = props["reg"]
        if not reg or len(reg) % 16:
            raise ValueError("Ambiguous top-level AO5 register extent")
        for start, size in struct.iter_unpack(">QQ", reg):
            if not size or start + size >= 1 << 64:
                raise ValueError("Invalid top-level AO5 register extent")
            if any(start < base + span and base < start + size for base, span in WINDOWS):
                raise ValueError("Conflicting mapping of I2C1 or its DMA window")
    base, size, dma, dma_size = struct.unpack(">4Q", nodes[I2C]["reg"])
    _, spi, flags = struct.unpack(">3I", nodes[I2C]["interrupts"])
    pin, pin_flags = struct.unpack(">2I", nodes[PMIC]["interrupts"])
    result = dict(bus=1, i2c_base=base, i2c_size=size, dma_base=dma, dma_size=dma_size,
                  spi=spi, intid=spi+32, irq_flags=flags, irq_pin=pin, irq_pin_flags=pin_flags,
                  address=int.from_bytes(nodes[PMIC]["reg"], "big"),
                  compatible=nodes[PMIC]["compatible"][:-1].decode("ascii"),
                  clock_hz=int.from_bytes(nodes[I2C]["clock-frequency"], "big"),
                  hardware_ready=False)
    if current:
        # Current conversion is optional. Voltage, temperature and supply
        # checks need no assumed shunt value.
        key = "rohm,charger-sense-resistor"
        _check(nodes, PMIC, {key: _cells(30_000_000)})
        result["sense_nohm"] = int.from_bytes(nodes[PMIC][key], "big")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dtb", type=Path, help="Local saved AO5 hardware.dtb")
    parser.add_argument("--current", action="store_true",
                        help="Check the primary device's sense resistor for current conversion")
    args = parser.parse_args()
    try:
        if (args.dtb.is_symlink() or not args.dtb.is_file()
                or not 40 <= args.dtb.stat().st_size <= 0x80000):
            parser.error("Expected a bounded, regular local DTB capture")
        print(json.dumps(validate(args.dtb.read_bytes(), current=args.current), indent=2))
    except (OSError, ValueError) as error:
        parser.error(str(error))
