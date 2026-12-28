"""Validate the AO5 touch wiring declared in a saved DTB. No device access."""
import struct

from . import pmic_map, ram_map
from .display_map import INFRA, TOP, _Route, _names, _reg
from .inspect_ao5 import reservations
from .pmic_map import GIC, PINS, PMIC, SYSIRQ, _cells

I2C = "/i2c@1001e000"
FTS = I2C + "/focaltech@38"
PARADE = I2C + "/tsc@24"
ILITEK = I2C + "/ilitek@62"
SENSORS = (FTS, PARADE, ILITEK)
PCTL = "/syscfg_pctl_a@10005000"
DEFAULT = PINS + "/unusedpindefault"
SDA_SCL = PINS + "/i2c2"
SLEEP = PINS + "/i2c2_sleep"
RELEASE = PINS + "/ts_release"
LDO2, LDO6 = PMIC + "/regulators/LDO2", PMIC + "/regulators/LDO6"
WINDOWS = ((0x1001e000, 0x100), (0x11000180, 0x80))


def _exact(route, path, **props):
    """Allow handle renumbering, reject extra pin settings and alternate routes."""
    route.check(path, **props)
    if route.nodes[path].keys() - props.keys() - {"phandle", "linux,phandle", "status"}:
        raise ValueError("Unexpected touch resource or wake declaration")


def _providers(route):
    check, ref = route.check, route.refs
    check("", "mediatek,mt8110 mediatek,mt8512", model=b"MT8113 Bellatrix device for AO5\0",
          **{"#address-cells": _cells(2), "#size-cells": _cells(2), "interrupt-parent": ref(SYSIRQ)})
    check("/aliases", i2c2=_names(I2C), i2c1=_names(pmic_map.I2C))
    irq = {"interrupt-controller": b"", "#interrupt-cells": _cells(3), "interrupt-parent": ref(GIC)}
    check(GIC, "arm,gic-v3", reg=_reg((0x0c000000, 0x40000), (0x0c080000, 0x200000)), **irq)
    check(SYSIRQ, "mediatek,mt8512-sysirq mediatek,mt6577-sysirq", 0x50, **irq)
    for path, provider in ((TOP, "topckgen"), (INFRA, "infrasys")):
        check(path, f"mediatek,mt8512-{provider} syscon", 0x1000, **{"#clock-cells": _cells(1)})
    check(PCTL, "mediatek,mt8512-pctl-a-syscfg syscon", 0x1000)
    _exact(route, PINS, compatible="mediatek,mt8512-pinctrl mediatek,mt8113-pinctrl",
          reg=_reg((0x1000b000, 0x1000)),
          interrupts=_cells(0, 86, 4), **{"mediatek,pctl-regmap": ref(PCTL), "pins-are-numbered": b"",
          "gpio-controller": b"", "#gpio-cells": _cells(2), "interrupt-controller": b"",
          "#interrupt-cells": _cells(2), "pinctrl-names": _names("default"), "pinctrl-0": ref(DEFAULT)})
    common = {"#address-cells": _cells(1), "#size-cells": _cells(0), "clock-div": _cells(1),
              "clock-names": _names("main dma"), "assigned-clocks": ref(TOP, 82),
              "assigned-clock-parents": ref(TOP, 46), "pinctrl-names": _names("default sleep")}
    _exact(route, I2C, compatible="mediatek,mt8512-i2c", reg=_reg(*WINDOWS), status=_names("okay"),
           interrupts=_cells(0, 117, 8), clocks=ref(INFRA, 43, INFRA, 25),
           **common, **{"clock-frequency": _cells(400000), "pinctrl-0": ref(SDA_SCL),
                        "pinctrl-1": ref(SLEEP)})
    bus1 = PINS + "/i2c1"
    check(pmic_map.I2C, "mediatek,mt8512-i2c", reg=_reg(*pmic_map.WINDOWS), status=_names("okay"),
          interrupts=_cells(0, 127, 8), clocks=ref(INFRA, 42, INFRA, 25),
          **common, **{"clock-frequency": _cells(1000000), "pinctrl-0": ref(bus1), "pinctrl-1": ref(bus1)})
    check(bus1)
    _exact(route, bus1 + "/pins_bus", pinmux=_cells(0x4201, 0x4301), **{"input-enable": b"", "bias-disable": b""})
    check(PMIC, "rohm,bd71828", reg=_cells(0x4b), status=_names("okay"),
          interrupts=_cells(62, 8), **{"interrupt-parent": ref(PINS), "wakeup-source": b""})
    check(pmic_map.SECONDARY, "rohm,bd71828_h", reg=_cells(0x4d), status=_names("okay"))
    check(PMIC + "/regulators")
    for path, name, low, high in ((LDO2, "ldo_avcc_touch", 800000, 3300000),
                                  (LDO6, "ldo_dvcc_touch", 1800000, 1800000)):
        _exact(route, path, **{"regulator-name": _names(name), "regulator-boot-on": b"",
                               "regulator-min-microvolt": _cells(low), "regulator-max-microvolt": _cells(high)})


def _pins(route):
    route.check(DEFAULT)
    groups = {
        DEFAULT + "/pins_touch_id": ((0x1300, 0x1200), "input-enable", "bias-pull-up"),
        SDA_SCL + "/pins_bus": ((0x4401, 0x4501), "input-enable", "bias-disable"),
        SLEEP + "/pins_bus": ((0x4400, 0x4500), "input-disable", "bias-disable"),
    }
    for stem, leaf, pin in (("int", "pins_int", 15), ("reset", "pins_rst", 20)):
        prefix = PINS + "/ts_" + stem
        for node, bias in ((prefix + "_active", "bias-disable"),
                           (prefix + "_suspend", "bias-pull-down"), (RELEASE, "bias-pull-down")):
            groups[node + "/" + leaf] = ((pin << 8,), "input-enable", bias)
    states = {path.rsplit("/", 1)[0] for path in groups} - {DEFAULT}
    for path in states:
        _exact(route, path)
    for path, (mux, mode, bias) in groups.items():
        _exact(route, path, pinmux=_cells(*mux), **{mode: b"", bias: b""})
    for path, props in route.nodes.items():
        if not path.startswith(PINS + "/") or path in groups:
            continue
        mux = props.get("pinmux", b"")
        if (path.rsplit("/", 1)[0] in states or len(mux) % 4
                or any(pin >> 8 in (15, 18, 19, 20, 68, 69) for pin, in struct.iter_unpack(">I", mux))):
            raise ValueError("Conflicting touch pin configuration")


def _sensors(route):
    ref = route.refs
    shared = {"interrupt-parent": ref(PINS), "interrupts": _cells(15, 2),
              "pinctrl-names": _names("pmx_ts_active pmx_ts_suspend pmx_ts_release"),
              "pinctrl-0": ref(PINS + "/ts_int_active", PINS + "/ts_reset_active"),
              "pinctrl-1": ref(PINS + "/ts_int_suspend", PINS + "/ts_reset_suspend"),
              "pinctrl-2": ref(RELEASE)}
    rails = {"vdd-supply": ref(LDO2), "vcc_i2c-supply": ref(LDO6)}
    _exact(route, FTS, compatible="focaltech,fts", reg=_cells(0x38), status=_names("okay"),
           **shared, **rails, **{"focaltech,irq-gpio": ref(PINS, 15, 0),
           "focaltech,reset-gpio": ref(PINS, 20, 0), "focaltech,max-touch-number": _cells(2),
           "focaltech,display-coords": _cells(0, 0, 1272, 1696)})
    # The tree also declares two alternatives on the same pins and supplies.
    # Accept only this observed sharing. Neither status nor the pinmux proves
    # which part answered the driver's probe on a particular unit.
    _exact(route, ILITEK, compatible="ilitek,ili211x", reg=_cells(0x62), status=_names("okay"),
           **shared, **rails, **{"touch,irq-gpio": ref(PINS, 15, 1), "touch,reset-gpio": ref(PINS, 20, 1)})
    _exact(route, PARADE, compatible="parade,pt_i2c_adapter", reg=_cells(0x24), **shared,
           **{"vcc-supply": ref(LDO2), "vddi-supply": ref(LDO6), "parade,adapter_id": _names("pt_i2c_adapter")})
    route.check(PARADE + "/parade,core", **{"parade,irq_gpio": ref(PINS, 15, 0),
                "parade,rst_gpio": ref(PINS, 20, 0), "parade,easy_wakeup_gesture": _cells(0)})


def _conflicts(route):
    eint, domain = route.refs(PINS), route.refs(SYSIRQ)
    windows = (*WINDOWS, *pmic_map.WINDOWS, (0x1000b000, 0x1000), (0x10005000, 0x1000))
    for path, props in route.nodes.items():
        parent = path.rsplit("/", 1)[0]
        if parent == I2C and path not in SENSORS:
            raise ValueError("Unexpected I2C2 device")
        if parent == pmic_map.I2C and path not in (PMIC, pmic_map.SECONDARY):
            raise ValueError("Unexpected PMIC bus device")
        irqs = props.get("interrupts", b"")
        if props.get("interrupt-parent") == eint and path not in SENSORS:
            if len(irqs) % 8 or any(pin == 15 for pin, _ in struct.iter_unpack(">2I", irqs)):
                raise ValueError("Conflicting EINT15 route")
        if path.count("/") != 1 or path in (PINS, PCTL, I2C, pmic_map.I2C):
            continue
        if props.get("interrupt-parent", domain) == domain:
            if len(irqs) % 12 or any(kind == 0 and num in (86, 117, 127)
                                     for kind, num, _ in struct.iter_unpack(">3I", irqs)):
                raise ValueError("Conflicting touch SPI route")
        reg = props.get("reg")
        if reg is None:
            continue
        if not reg or len(reg) % 16:
            raise ValueError("Ambiguous AO5 top-level register extent")
        for start, size in struct.iter_unpack(">QQ", reg):
            if not size or start + size >= 1 << 64 or any(
                    start < base + span and base < start + size for base, span in windows):
                raise ValueError("Invalid or conflicting touch register extent")


def validate(data: bytes) -> dict:
    """Return only public static facts. No chip ID or wake capability is inferred."""
    if not isinstance(data, (bytes, bytearray)) or not 40 <= len(data) <= 0x80000:
        raise ValueError("Expected a bounded AO5 device tree")
    data = bytes(data)
    tuple(reservations(data))
    route = _Route(ram_map._nodes(data))
    _providers(route)
    _pins(route)
    _sensors(route)
    _conflicts(route)
    return dict(hardware_ready=False,
                sensor=dict(candidate="FocalTech FTS", address=0x38, max_contacts=2,
                            coordinates=[0, 0, 1272, 1696], chip_id_from_tree=None,
                            alternatives={"Parade": 0x24, "Ilitek": 0x62}),
                i2c=dict(bus=2, base=0x1001e000, size=0x100, clock_hz=400000,
                         dma_base=0x11000180, dma_size=0x80, spi=117, intid=149, flags=8,
                         dma_coherency_verified=False),
                eint=dict(pin=15, trigger="falling", flags=2, base=0x1000b000,
                          spi=86, intid=118, parent_flags=4),
                reset_gpio=20, supplies=dict(vdd="LDO2", vcc_i2c="LDO6", sequencing_verified=False),
                pinctrl=dict(bus_pins=[68, 69], bus_states=["default", "sleep"],
                             sensor_states=["active", "suspend", "release"]),
                wake=dict(sensor_wakeup_source=False, bus_wakeup_source=False,
                          pmic_wakeup_source=True, system_wake_verified=False))
