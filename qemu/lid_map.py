"""Check the saved AO5 Hall input, distinct wake declarations and boot probes offline."""
import argparse
import json
from pathlib import Path
import re
import struct

from . import panel_power, pmic_map, ram_map
from .display_map import INFRA, TOP, _Route, _names, _reg
from .pmic_map import GIC, I2C, PINS, PMIC, SECONDARY, SYSIRQ, _cells
from .touch_map import DEFAULT, PCTL, _exact

HALL = "/eink_hall"
HALL_STATE = PINS + "/eink_hall_pins_default"
POGO = "/pogo-dock-v2"
KEYS = POGO + "/gpio-keys"
ADC = "/adc@11001000"
DOCK = PINS + "/pogov2irqpinsdefault"
UP, DOWN = (PINS + "/pogokeypinspull" + suffix for suffix in ("up", "down"))
DVS, BUS = PINS + "/bd71828default", PINS + "/i2c1"
GIC_REG = ((0x0c000000, 0x40000), (0x0c080000, 0x200000))
LINES = {14, 59, 60, 62, 66, 67}


def _providers(r):
    ref = r.refs
    r.check("", "mediatek,mt8110 mediatek,mt8512", model=b"MT8113 Bellatrix device for AO5\0",
            **{"#address-cells": _cells(2), "#size-cells": _cells(2), "interrupt-parent": ref(SYSIRQ)})
    r.check("/aliases", i2c1=_names(I2C))
    if list(r.nodes["/aliases"].values()).count(_names(I2C)) != 1:
        raise ValueError
    irq = {"interrupt-controller": b"", "#interrupt-cells": _cells(3), "interrupt-parent": ref(GIC)}
    r.check(GIC, "arm,gic-v3", reg=_reg(*GIC_REG), **irq)
    r.check(SYSIRQ, "mediatek,mt8512-sysirq mediatek,mt6577-sysirq", 0x50, **irq)
    for path, provider in ((TOP, "topckgen"), (INFRA, "infrasys")):
        r.check(path, f"mediatek,mt8512-{provider} syscon", 0x1000, **{"#clock-cells": _cells(1)})
    _exact(r, PCTL, compatible="mediatek,mt8512-pctl-a-syscfg syscon", reg=_reg((0x10005000, 0x1000)))
    r.check(DEFAULT)
    _exact(r, PINS, compatible="mediatek,mt8512-pinctrl mediatek,mt8113-pinctrl",
           reg=_reg((0x1000b000, 0x1000)), interrupts=_cells(0, 86, 4),
           **{"mediatek,pctl-regmap": ref(PCTL), "pins-are-numbered": b"",
              "gpio-controller": b"", "#gpio-cells": _cells(2), "interrupt-controller": b"",
              "#interrupt-cells": _cells(2), "pinctrl-names": _names("default"), "pinctrl-0": ref(DEFAULT)})
    _exact(r, I2C, compatible="mediatek,mt8512-i2c", reg=_reg(*pmic_map.WINDOWS), status=_names("okay"),
           interrupts=_cells(0, 127, 8), clocks=ref(INFRA, 42, INFRA, 25),
           **{"clock-div": _cells(1), "clock-names": _names("main dma"), "assigned-clocks": ref(TOP, 82),
              "assigned-clock-parents": ref(TOP, 46), "#address-cells": _cells(1), "#size-cells": _cells(0),
              "clock-frequency": _cells(1000000), "pinctrl-names": _names("default sleep"),
              "pinctrl-0": ref(BUS), "pinctrl-1": ref(BUS)})
    _exact(r, ADC, compatible="mediatek,mt8512-auxadc mediatek,mt2701-auxadc", status=_names("okay"),
           reg=_reg((0x11001000, 0x1000)), clocks=ref(INFRA, 23),
           **{"clock-names": _names("main"), "#io-channel-cells": _cells(1)})


def _consumers(r):
    ref = r.refs
    default = {"pinctrl-names": _names("default")}
    _exact(r, HALL, compatible="amzn,hall", hall_int_n=ref(PINS, 14, 0), **default,
           **{"enable-active-high": b"", "pinctrl-0": ref(HALL_STATE)})
    # This is the PMIC's parent interrupt. The tree does not assign it to the Hall input.
    r.check(PMIC, "rohm,bd71828", reg=_cells(0x4b), status=_names("okay"), interrupts=_cells(62, 8),
            **default, **{"pinctrl-0": ref(DVS), "wakeup-source": b"", "interrupt-parent": ref(PINS),
                          "interrupt-controller": b"", "#interrupt-cells": _cells(2),
                          "rohm,dvs-vsel-gpios": ref(PINS, 59, 0, PINS, 60, 0)})
    _exact(r, SECONDARY, compatible="rohm,bd71828_h", reg=_cells(0x4d), status=_names("okay"))
    r.check(POGO, "amazon,pogo-dock-v2", status=_names("okay"),
            **{"wakeup-source": b"", "pinctrl-names": _names("default pull_up pull_down"),
               "pinctrl-0": ref(DOCK), "pinctrl-1": ref(UP), "pinctrl-2": ref(DOWN),
               "pogo,cover-keys": ref(KEYS), "pogo,charge-gpios": ref(PINS, 12, 1),
               "pogo,key-gpios": ref(PINS, 36, 1), "pogo,enable-charge-gpios": ref(PINS, 8, 1),
               "pogo,enable-adc-detect-gpios": ref(PINS, 28, 0), "io-channels": ref(ADC, 1),
               "io-channel-names": _names("pogo_adc_channel")})
    r.check(KEYS, "gpio-keys", status=_names("okay"))
    # The saved subnode names are opposite the labels. Match pins to codes directly.
    for key, line, code in (("btn_up", 33, 109), ("btn_down", 34, 104)):
        r.check(KEYS + "/" + key, gpios=ref(PINS, line, 1),
                **{"linux,code": _cells(code), "debounce-interval": _cells(20)})
    if r.nodes.get("/pogo-dock@0", {}).get("status") != _names("disabled"):
        raise ValueError


def _pins(r):
    owners = {HALL_STATE: HALL, BUS: I2C, DVS: PMIC, DOCK: POGO, UP: POGO, DOWN: POGO}
    for state in owners:
        _exact(r, state)
    groups = {DVS + "/pins_cmd_dat": {"pinmux": _cells(0x3b00, 0x3c00), "output-high": b""}}
    for path, pins, bias in (
            (HALL_STATE + "/pins_int", (0xe00,), "disable"),
            (BUS + "/pins_bus", (0x4201, 0x4301), "disable"),
            (DOCK + "/pins_key", (0x2400,), "disable"),
            (DOCK + "/pins_charge", (0xc00,), "disable"),
            (UP + "/pins", (0x2100, 0x2200), "pull-up"),
            (DOWN + "/pins", (0x2100, 0x2200), "pull-down")):
        groups[path] = {"pinmux": _cells(*pins), "input-enable": b"", "bias-" + bias: b""}
    for path, props in groups.items():
        _exact(r, path, **props)
    handles = {r.refs(state): owner for state, owner in owners.items()}
    for path, props in r.nodes.items():
        if path not in groups and (any(path.startswith(s + "/") for s in owners)
                                   or any(cell >> 8 in LINES for cell, in
                                          struct.iter_unpack(">I", props.get("pinmux", b"")))):
            raise ValueError
        for name, data in props.items():
            if name.startswith("pinctrl-") and name[8:].isdigit():
                if any(h in handles and handles[h] != path for h, in struct.iter_unpack(">4s", data)):
                    raise ValueError


def _conflicts(r):
    windows = (*GIC_REG, *pmic_map.WINDOWS, (0x1000b000, 0x1000), (0x10005000, 0x1000),
               (0x11001000, 0x1000))
    soc = r.refs(PINS)
    widths = {r.refs(SYSIRQ): 3, r.refs(GIC): 3, soc: 2}
    devices = {c: n for n in (HALL, PMIC, SECONDARY, POGO, PINS, PCTL, GIC, SYSIRQ, ADC)
               for c in r.nodes[n]["compatible"].split(b"\0") if c and c != b"syscon"}
    if {"ranges", "interrupts", "interrupt-controller", "gpio-map"} & r.nodes[""].keys():
        raise ValueError
    if {n for n, p in r.nodes.items() if "wakeup-source" in p} != {PMIC, POGO}:
        raise ValueError
    for path, props in r.nodes.items():
        parent = path.rsplit("/", 1)[0]
        if (path.startswith(HALL + "/") or ("hall_int_n" in props and path != HALL)
                or (parent == I2C and path not in (PMIC, SECONDARY))
                or (path != PINS and "mediatek,pctl-regmap" in props)
                or any(c in devices and devices[c] != path for c in props.get("compatible", b"").split(b"\0"))
                or {"gpio-hog", "interrupts-extended", "interrupt-map", "interrupt-map-mask"} & props.keys()):
            raise ValueError
        for key, data in props.items():
            if (path, key) in ((HALL, "hall_int_n"), (PMIC, "rohm,dvs-vsel-gpios")):
                continue
            if path == "/keypad@10010000" and key == "mediatek,kpd-pwrkey-eint-gpio" and data == _cells(0):
                continue  # Vendor scalar, not a GPIO specifier.
            # This board also uses unprefixed vendor GPIO property names.
            if key in ("gpio", "gpios") or key.endswith(("-gpio", "-gpios", "_gpio")) or (
                    key != "interrupts" and len(data) >= 12 and len(data) % 12 == 0 and data[:4] == soc):
                if any(h == soc and pin in LINES for h, pin, _ in struct.iter_unpack(">4sII", data)):
                    raise ValueError
        if "interrupts" in props:
            source = path
            while source and "interrupt-parent" not in r.nodes[source]:
                source = source.rsplit("/", 1)[0]
            width = widths[r.nodes[source]["interrupt-parent"]]
            if width == 2 and path != PMIC:
                if any(pin in LINES for pin, _ in struct.iter_unpack(">II", props["interrupts"])):
                    raise ValueError
            if width == 3 and path not in (PINS, I2C):
                if any(kind == 0 and num in (86, 127) for kind, num, _ in
                       struct.iter_unpack(">III", props["interrupts"])):
                    raise ValueError
        if path.count("/") == 1 and path not in (GIC, I2C, PCTL, PINS, ADC) and "reg" in props:
            if not props["reg"]:
                raise ValueError
            for start, size in struct.iter_unpack(">QQ", props["reg"]):
                if not size or start + size >= 1 << 64 or any(
                        start < base + span and base < start + size for base, span in windows):
                    raise ValueError


# The synthetic device suffixes in the kernel log need not be stable across boots.
PROBES = (
    r"hall_probe probed",
    r"of_get_named_gpiod_flags: parsed 'hall_int_n' property of node '/eink_hall\[0\]' - status \(0\)",
    r"hall_probe - done",
    r"bd71828-lid-eink_hall bd71828-lid-eink_hall\.[0-9]{1,4}\.auto: bd71828_probe",
    r"pogo_dock pogo-dock-v2: pogo not available",
    r"input: bd71828-pwrkey as /devices/platform/10019000\.i2c/i2c-1/1-004b/"
    r"gpio-keys\.[0-9]{1,4}\.auto/input/input[0-9]{1,4}",
)


def validate_log(log: bytes) -> dict:
    """Match probe milestones only. No conclusion about any actual wake event."""
    if not isinstance(log, bytes) or not 0 < len(log) <= 4 << 20 or not log.isascii() or b"\0" in log:
        raise ValueError("Expected a bounded AO5 boot log")
    i, last = 0, -1
    for line in log.decode("ascii").splitlines():
        if not re.search(r"hall|pogo|pwrkey|bd71828-lid", line, re.I):
            continue
        m = panel_power.STAMP.fullmatch(line)
        if not m or i >= len(PROBES) or not re.fullmatch(PROBES[i], m[3]):
            raise ValueError("Unexpected AO5 lid probe evidence")
        now = int(m[1]) * 1_000_000 + int(m[2])
        if now <= last:
            raise ValueError("Inconsistent AO5 lid probe order")
        i, last = i + 1, now
    if i != len(PROBES):
        raise ValueError("Incomplete AO5 lid probe evidence")
    return dict(hall_probe_completed=True, hall_gpio_parsed=True, pmic_lid_probe_seen=True,
                pogo_reported_unavailable=True, power_key_registered=True, wake_verified=False)


def validate(tree: bytes, log: bytes | None = None) -> dict:
    """Return public route facts only. A GPIO declaration does not supply an IRQ number."""
    if not isinstance(tree, bytes) or not 40 <= len(tree) <= 0x80000:
        raise ValueError("Expected a bounded AO5 device tree")
    try:
        tuple(ram_map.reservations(tree))
        route = _Route(ram_map._nodes(tree, max_tokens=32768))
        _providers(route)
        _consumers(route)
        _pins(route)
        _conflicts(route)
    except (KeyError, ValueError, struct.error):
        raise ValueError("Missing or inconsistent AO5 lid route") from None
    return dict(status="matched", hardware_ready=False, wake_verified=False, suspend_verified=False,
                hall=dict(provider="SoC", pin=14, flags=0, mux=0, input_enabled=True, bias_disabled=True,
                          enable_active_high=True, wakeup_source=False, interrupt_declared=False,
                          closed_level_verified=False),
                pin_controller=dict(base=0x1000b000, size=0x1000, regmap_base=0x10005000, regmap_size=0x1000,
                                    parent_spi=86, parent_flags=4, parent_intid=118),
                pmic=dict(chip="BD71828", bus=1, address=0x4b, irq_pin=62, irq_flags=8, wakeup_source=True),
                pogo=dict(version=2, wakeup_source=True, key_pin=36, charge_pin=12, adc_channel=1,
                          keys=[dict(pin=33, code=109), dict(pin=34, code=104)]),
                probes=validate_log(log) if log is not None else None)


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    folder = Path(__file__).resolve().parents[2] / "pw7-diagnostics"
    try:
        report = validate(panel_power._saved(folder / "live/hardware.dtb", 512 << 10),
                          panel_power._saved(folder / "dmesg.txt", 4 << 20))
    except (OSError, ValueError):
        print(json.dumps(dict(status="unverified", hardware_ready=False, wake_verified=False)))
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
