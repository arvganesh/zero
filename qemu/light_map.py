"""Cross-check the saved AO5 front light route and boot log without device I/O."""
import re
import struct

from . import ram_map
from .display_map import INFRA, TOP, _Route, _names, _reg
from .pmic_map import GIC, PINS, SYSIRQ, _cells, _check

BUS = "/i2c@11007000"
LIGHT = BUS + "/fp9967@26"
SENSOR = BUS + "/opt3001@44"
BUS_PINS = PINS + "/i2c0"
PINCFG = "/syscfg_pctl_a@10005000"
DEFAULT, SLEEP = (PINS + "/fp9967pins" + name for name in ("default", "sleep"))
WINDOWS = ((0x11007000, 256), (0x11000080, 128))


def _route(r):
    check, ref = r.check, r.refs
    check("", "mediatek,mt8110 mediatek,mt8512", model=b"MT8113 Bellatrix device for AO5\0",
          **{"#address-cells": _cells(2), "#size-cells": _cells(2), "interrupt-parent": ref(SYSIRQ)})
    check("/aliases", i2c0=_names(BUS))
    irq = {"interrupt-controller": b"", "#interrupt-cells": _cells(3), "interrupt-parent": ref(GIC)}
    check(GIC, "arm,gic-v3", reg=_reg((0x0c000000, 0x40000), (0x0c080000, 0x200000)), **irq)
    check(SYSIRQ, "mediatek,mt8512-sysirq mediatek,mt6577-sysirq", 0x50, **irq)
    for path, provider in ((TOP, "topckgen"), (INFRA, "infrasys")):
        check(path, f"mediatek,mt8512-{provider} syscon", 0x1000, **{"#clock-cells": _cells(1)})
    check(PINCFG, "mediatek,mt8512-pctl-a-syscfg syscon", 0x1000)
    check(PINS, "mediatek,mt8512-pinctrl mediatek,mt8113-pinctrl", 0x1000,
          interrupts=_cells(0, 86, 4), **{"gpio-controller": b"", "#gpio-cells": _cells(2),
          "interrupt-controller": b"", "#interrupt-cells": _cells(2),
          "pins-are-numbered": b"", "mediatek,pctl-regmap": ref(PINCFG)})

    def exact(path, **props):
        _check(r.nodes, path, props)
        if r.nodes[path].keys() - props.keys() - {"phandle", "linux,phandle", "status"}:
            raise ValueError

    exact(BUS, compatible=_names("mediatek,mt8512-i2c"), reg=_reg(*WINDOWS),
          status=_names("okay"), interrupts=_cells(0, 23, 8), clocks=ref(INFRA, 41, INFRA, 25),
          **{"clock-div": _cells(1), "clock-names": _names("main dma"),
             "assigned-clocks": ref(TOP, 82), "assigned-clock-parents": ref(TOP, 46),
             "#address-cells": _cells(1), "#size-cells": _cells(0), "clock-frequency": _cells(400000),
             "pinctrl-names": _names("default sleep"), "pinctrl-0": ref(BUS_PINS),
             "pinctrl-1": ref(BUS_PINS)})
    exact(BUS_PINS)
    inputs = {"input-enable": b"", "bias-disable": b""}
    exact(BUS_PINS + "/pins_bus", pinmux=_cells(0x4001, 0x4101), **inputs)
    exact(LIGHT, compatible=_names("fp9967"), reg=_cells(0x26), interrupts=_cells(29, 2),
          **{"pinctrl-names": _names("default sleep"), "pinctrl-0": ref(DEFAULT),
             "pinctrl-1": ref(SLEEP), "enable-gpios": ref(PINS, 0, 0),
             "fault-gpios": ref(PINS, 29, 1), "interrupt-parent": ref(PINS)})
    for state in (DEFAULT, SLEEP):
        exact(state)
        down = {"input-enable": b"", "bias-pull-down": _cells(101)}
        exact(state + "/pins_cmd_dat", pinmux=_cells(0),
              **(down if state == SLEEP else {"bias-disable": b""}))
        exact(state + "/pins_bl_adj", pinmux=_cells(0x2c00, 0x2d00),
              **(down if state == SLEEP else {"output-low": b"", "bias-disable": b""}))
        exact(state + "/pins_fault_int", pinmux=_cells(0x1d00), **inputs)
        if {p for p in r.nodes if p.startswith(state + "/")} != {
                state + suffix for suffix in ("/pins_cmd_dat", "/pins_bl_adj", "/pins_fault_int")}:
            raise ValueError

    # The archived fp996x driver enumerates the child nodes in order.
    channels = [LIGHT + "/bl@0", LIGHT + "/bl@1"]
    if [p for p in r.nodes if p.startswith(LIGHT + "/")] != channels:
        raise ValueError
    for index, path in enumerate(channels):
        exact(path, label=_names(f"fp9967-bl{index}"), enable=_cells(1), mapmode=_cells(1),
              color=_cells(1-index))
    sensor = r.nodes.get(SENSOR, {})
    if (sensor.get("status") != _names("disabled") or sensor.get("reg") != _cells(0x44)
            or sensor.get("compatible") != _names("ti,opt3001")):
        raise ValueError


def _conflicts(route):
    if list(route.nodes["/aliases"].values()).count(_names(BUS)) != 1:
        raise ValueError
    sysirq, gic, pins = (route.refs(p) for p in (SYSIRQ, GIC, PINS))
    for path, props in route.nodes.items():
        if "interrupts" in props and path not in (BUS, LIGHT):
            parent = props.get("interrupt-parent", sysirq if path.count("/") == 1 else None)
            if parent in (sysirq, gic) and any(
                    t == 0 and n == 23 for t, n, _ in struct.iter_unpack(">3I", props["interrupts"])):
                raise ValueError
            if parent == pins and any(n == 29 for n, _ in struct.iter_unpack(">2I", props["interrupts"])):
                raise ValueError
        if path.startswith(BUS + "/") and path.count("/") == 2 and path not in (LIGHT, SENSOR):
            if (len(props.get("reg", b"")) != 4 or props["reg"] in (_cells(0x26), _cells(0x44))
                    or props.get("compatible") in (_names("fp9967"), _names("ti,opt3001"))):
                raise ValueError
        if path == BUS or path.count("/") != 1 or "reg" not in props:
            continue
        if not props["reg"]:
            raise ValueError
        for start, size in struct.iter_unpack(">QQ", props["reg"]):
            if (not size or start + size >= 1 << 64
                    or any(start < a + n and a < start + size for a, n in WINDOWS)):
                raise ValueError


def _registered(log):
    prefix = "fp996x 0-0026: "
    expected = ["frontlight dev entries driver.", prefix + "fp9967 model found", prefix + "irq = 63"]
    for gpio in ("fault", "enable"):
        expected.extend([prefix + "GPIO lookup for consumer " + gpio,
                         prefix + "using device tree for GPIO lookup",
                         f"of_get_named_gpiod_flags: parsed '{gpio}-gpios' property of node "
                         f"'{LIGHT}[0]' - status (0)"])
    expected.extend(f"new frontlight device (backlight:fp9967-bl{i}) registered." for i in range(2))
    last = -1
    for line in log.decode("ascii").splitlines():
        if not re.search("fp996|frontlight|opt3001", line, re.I):
            continue
        match = re.fullmatch(r"\[ *([0-9]{1,9})\.([0-9]{6})\] (.+)", line)
        if not match or not expected or match[3] != expected.pop(0):
            raise ValueError
        now = int(match[1]) * 1_000_000 + int(match[2])
        if now <= last:
            raise ValueError
        last = now
    if expected:
        raise ValueError


def validate(tree: bytes, log: bytes) -> dict:
    """Match this captured configuration. Return no log text or arbitrary properties."""
    if (not isinstance(tree, bytes) or not 40 <= len(tree) <= 512 << 10
            or not isinstance(log, bytes) or not 0 < len(log) <= 4 << 20 or b"\0" in log):
        raise ValueError("Expected bounded AO5 front light evidence")
    try:
        tuple(ram_map.reservations(tree))
        nodes = ram_map._nodes(tree, max_tokens=32768)
        route = _Route(nodes)
        _route(route)
        _conflicts(route)
        _registered(log)
    except (ValueError, struct.error):
        raise ValueError("Missing or contradictory AO5 front light evidence") from None
    return dict(capture="matched", hardware_ready=False, compatible="fp9967", bus=0, address=0x26,
                i2c_base=WINDOWS[0][0], dma_base=WINDOWS[1][0], clock_hz=400000,
                spi=23, intid=55, irq_flags=8, linux_fault_irq=63, fault_gpio=29,
                fault_active_low=True, enable_gpio=0, enable_active_low=False,
                adjust_gpios=[44, 45], sleep_input_pull_down=[0, 44, 45],
                channels=[dict(label="fp9967-bl0", color=1, archived_role="amber", registered=True),
                          dict(label="fp9967-bl1", color=0, archived_role="white", registered=True)],
                ambient_sensor=dict(compatible="ti,opt3001", address=0x44, enabled=False),
                calibration_verified=False, suspend_verified=False, physical_output_verified=False)
