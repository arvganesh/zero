"""Cross-check the saved AO5 FP9937 wiring. No hardware access or programming."""
import struct

from . import light_map, pmic_map, ram_map, touch_map
from .display_map import INFRA, TOP, _Route, _names, _reg
from .pmic_map import GIC, I2C, PINS, PMIC, SECONDARY, SYSIRQ, _cells
from .touch_map import _exact

BUS = light_map.BUS
FITI = BUS + "/fiti@3C"
SUPPLY = PMIC + "/regulators/LDO4"
DEFAULT, DISABLED = (PINS + "/fitipins" + state for state in ("default", "disabled"))
DVS = PINS + "/bd71828default"
BUS0, BUS1 = light_map.BUS_PINS, PINS + "/i2c1"
TIMING = dict(xon_len=2510, xon_delay=500, vgh_ext=0, vghnm_ext=1500)
WIRES = {1, 59, 60, 62, 64, 65, 66, 67, 71, 74}


def _providers(r):
    check, ref = r.check, r.refs
    check("", "mediatek,mt8110 mediatek,mt8512", model=b"MT8113 Bellatrix device for AO5\0",
          **{"#address-cells": _cells(2), "#size-cells": _cells(2), "interrupt-parent": ref(SYSIRQ)})
    check("/aliases", i2c0=_names(BUS), i2c1=_names(I2C))
    if any(list(r.nodes["/aliases"].values()).count(_names(bus)) != 1 for bus in (BUS, I2C)):
        raise ValueError
    irq = {"interrupt-controller": b"", "#interrupt-cells": _cells(3), "interrupt-parent": ref(GIC)}
    check(GIC, "arm,gic-v3", reg=_reg((0x0c000000, 0x40000), (0x0c080000, 0x200000)), **irq)
    check(SYSIRQ, "mediatek,mt8512-sysirq mediatek,mt6577-sysirq", 0x50, **irq)
    for path, provider in ((TOP, "topckgen"), (INFRA, "infrasys")):
        check(path, f"mediatek,mt8512-{provider} syscon", 0x1000, **{"#clock-cells": _cells(1)})
    check(touch_map.PCTL, "mediatek,mt8512-pctl-a-syscfg syscon", 0x1000)
    check(touch_map.DEFAULT)
    _exact(r, PINS, compatible="mediatek,mt8512-pinctrl mediatek,mt8113-pinctrl",
           reg=_reg((0x1000b000, 0x1000)), interrupts=_cells(0, 86, 4),
           **{"gpio-controller": b"", "#gpio-cells": _cells(2), "pins-are-numbered": b"",
              "interrupt-controller": b"", "#interrupt-cells": _cells(2),
              "mediatek,pctl-regmap": ref(touch_map.PCTL), "pinctrl-names": _names("default"),
              "pinctrl-0": ref(touch_map.DEFAULT)})
    for bus, pins, windows, spi, rate, clock in (
            (BUS, BUS0, light_map.WINDOWS, 23, 400000, 41),
            (I2C, BUS1, pmic_map.WINDOWS, 127, 1000000, 42)):
        _exact(r, bus, compatible="mediatek,mt8512-i2c", reg=_reg(*windows), status=_names("okay"),
               interrupts=_cells(0, spi, 8), clocks=ref(INFRA, clock, INFRA, 25),
               **{"clock-div": _cells(1), "clock-names": _names("main dma"),
                  "assigned-clocks": ref(TOP, 82), "assigned-clock-parents": ref(TOP, 46),
                  "#address-cells": _cells(1), "#size-cells": _cells(0), "clock-frequency": _cells(rate),
                  "pinctrl-names": _names("default sleep"), "pinctrl-0": ref(pins), "pinctrl-1": ref(pins)})


def _rails(r):
    ref = r.refs
    r.check(PMIC, "rohm,bd71828", reg=_cells(0x4b), status=_names("okay"), ngpios=_cells(3),
            interrupts=_cells(62, 8), **{"interrupt-parent": ref(PINS), "interrupt-controller": b"",
            "#interrupt-cells": _cells(2), "gpio-controller": b"", "#gpio-cells": _cells(2),
            "gpio-line-names": _names("DVFS0 EPDEN DVFS1"), "pinctrl-names": _names("default"),
            "pinctrl-0": ref(DVS), "rohm,dvs-vsel-gpios": ref(PINS, 59, 0, PINS, 60, 0)})
    if "gpio-reserved-ranges" in r.nodes[PMIC] or "gpio-ranges" in r.nodes[PMIC]:
        raise ValueError
    _exact(r, SECONDARY, compatible="rohm,bd71828_h", reg=_cells(0x4d), status=_names("okay"))
    _exact(r, PMIC + "/regulators")
    _exact(r, SUPPLY, **{"regulator-name": _names("ldo_dvcc_epd"),
                         "regulator-min-microvolt": _cells(800000),
                         "regulator-max-microvolt": _cells(3300000)})
    # Preserve the distinction between BD71828 output 1 and SoC input 1.
    # A calibration cell must exist. Its private value is never interpreted.
    expected = {key: _cells(value) for key, value in TIMING.items()}
    expected.update({"epd-pmic-en": ref(PMIC, 1, 0), "epd-en-ts": ref(PINS, 74, 0),
                     "epd-pmic-uv": ref(PINS, 71, 0), "epd-supply": ref(SUPPLY),
                     "epd-eng-mode": _cells(0), "epd-pwroff-ms": _cells(0),
                     "interrupt-parent": ref(PINS), "pinctrl-names": _names("default disabled"),
                     "pinctrl-0": ref(DEFAULT), "pinctrl-1": ref(DISABLED)})
    r.check(FITI, "fiti,pmic-fp9937", reg=_cells(0x3c), status=_names("okay"), epd_vdd=_cells(3300000),
            interrupts=_cells(1, 4), **expected)
    props = r.nodes[FITI]
    remaining = {"vcom", "vgh", "vgl", "vghnm", "vgl_ext", "vpos1", "vpos2", "vpos3",
                 "vneg1", "vneg2", "vneg3"}
    allowed = {"reg", "status", "compatible", "interrupts", "epd_vdd", "phandle", "linux,phandle"}
    if props.keys() - allowed - expected.keys() != remaining or any(len(props[k]) != 4 for k in remaining):
        raise ValueError


def _pins(r):
    owners = {BUS0: BUS, BUS1: I2C, DVS: PMIC, DEFAULT: FITI, DISABLED: FITI}
    groups = {DVS + "/pins_cmd_dat": dict(pinmux=_cells(0x3b00, 0x3c00), **{"output-high": b""})}
    for state, sda in ((BUS0, 64), (BUS1, 66)):
        groups[state + "/pins_bus"] = {"pinmux": _cells((sda << 8) | 1, ((sda + 1) << 8) | 1),
                                       "bias-disable": b"", "input-enable": b""}
    for state, bias in ((DEFAULT, "bias-pull-up"), (DISABLED, "bias-pull-down")):
        groups[state + "/pin_gd"] = {"pinmux": _cells(0x100), bias: b"", "input-enable": b""}
        groups[state + "/pin_uv"] = {"pinmux": _cells(0x4700), "bias-pull-down": b"", "input-enable": b""}
        groups[state + "/pin_ts"] = {"pinmux": _cells(0x4a00), "output-low": b""}
    for path in owners:
        _exact(r, path)
    for path, props in groups.items():
        _exact(r, path, **props)
    refs = {r.refs(path): owner for path, owner in owners.items()}
    for path, props in r.nodes.items():
        if path.startswith(PINS + "/") and path not in groups:
            if any(path.startswith(s + "/") for s in owners) or any(
                    pin >> 8 in WIRES for pin, in struct.iter_unpack(">I", props.get("pinmux", b""))):
                raise ValueError
        for name, data in props.items():
            if name.startswith("pinctrl-") and name[8:].isdigit():
                if any(ref in refs and refs[ref] != path for ref, in struct.iter_unpack(">4s", data)):
                    raise ValueError


def _conflicts(r):
    windows = (*light_map.WINDOWS, *pmic_map.WINDOWS, (0x1000b000, 0x1000), (0x10005000, 0x1000))
    chips = {BUS: set(), I2C: set()}
    soc, pmic, rail = (r.refs(p) for p in (PINS, PMIC, SUPPLY))
    domains = (r.refs(SYSIRQ), r.refs(GIC))
    devices = {r.nodes[p]["compatible"][:-1]: p for p in (FITI, PMIC, SECONDARY)}
    for path, props in r.nodes.items():
        parent = path.rsplit("/", 1)[0]
        if any(c in devices and devices[c] != path for c in props.get("compatible", b"").split(b"\0")):
            raise ValueError
        if parent in chips:
            address, = struct.unpack(">I", props["reg"])
            if address > 0x7f or address in chips[parent]:
                raise ValueError
            chips[parent].add(address)
        if (path.startswith((SUPPLY + "/", FITI + "/"))
                or {"interrupts-extended", "interrupt-map", "interrupt-map-mask"} & props.keys()
                or ("gpio-hog" in props and parent in (PINS, PMIC))):
            raise ValueError
        if path != FITI:
            for name, data in props.items():
                if name.endswith("-supply") and data == rail:
                    raise ValueError
                if path == PMIC and name == "rohm,dvs-vsel-gpios":
                    continue  # The only other known consumer of these pins.
                if name in ("epd-pmic-en", "epd-en-ts", "epd-pmic-uv"):
                    raise ValueError
                if "gpio" in name and (len(data) % 12 == 0 or (len(data) >= 8 and data[:4] in (soc, pmic))):
                    for provider, pin, _ in struct.iter_unpack(">4sII", data):
                        if (provider == soc and pin in WIRES) or (provider == pmic and pin == 1):
                            raise ValueError
        if "interrupts" in props:
            domain = props.get("interrupt-parent", domains[0])
            if domain == soc and path not in (FITI, PMIC):
                if any(pin in WIRES for pin, _ in struct.iter_unpack(">II", props["interrupts"])):
                    raise ValueError
            if domain in domains and path not in (BUS, I2C, PINS):
                if any(t == 0 and n in (23, 86, 127) for t, n, _ in struct.iter_unpack(">III", props["interrupts"])):
                    raise ValueError
        if path.count("/") != 1 or path in (BUS, I2C, PINS, touch_map.PCTL) or "reg" not in props:
            continue
        if not props["reg"]:
            raise ValueError
        for start, size in struct.iter_unpack(">QQ", props["reg"]):
            if not size or start + size >= 1 << 64 or any(
                    start < base + span and base < start + size for base, span in windows):
                raise ValueError


def validate(tree: bytes) -> dict:
    """Return public static wiring and initial timing only, never physical readiness."""
    if not isinstance(tree, bytes) or not 40 <= len(tree) <= 0x80000:
        raise ValueError("Expected a bounded AO5 device tree")
    try:
        tuple(ram_map.reservations(tree))
        route = _Route(ram_map._nodes(tree, max_tokens=32768))
        _providers(route)
        _rails(route)
        _pins(route)
        _conflicts(route)
    except (KeyError, ValueError, struct.error):
        raise ValueError("Missing or inconsistent AO5 panel power route") from None
    return dict(status="matched", hardware_ready=False, sequencing_verified=False,
                calibration_verified=False, waveform_verified=False, **TIMING,
                i2c=dict(bus=0, address=0x3c, clock_hz=400000, chip="FP9937"),
                supply=dict(bus=1, address=0x4b, chip="BD71828", regulator="LDO4",
                            min_uv=800000, max_uv=3300000, requested_uv=3300000),
                enable=dict(provider="BD71828", line=1, name="EPDEN", flags=0),
                pins=dict(uv=71, ts=74, states=["default", "disabled"]),
                interrupt=dict(provider="SoC", pin=1, flags=4, parent_spi=86, parent_flags=4))
