"""Match the saved AO5 charger detector route and stock Linux connector trace."""
import re
import struct

from . import ram_map, usb_map
from .display_map import INFRA, TOP, _Route, _names, _reg
from .light_map import BUS, BUS_PINS, WINDOWS
from .pmic_map import GIC, PINS, SYSIRQ, _cells, _check

DET = BUS + "/max20342@35"
PROFILE = PINS + "/max20342_chg_det_pins_default"
KEYPAD = PINS + "/kpddefault"
CYCLES = 7
CHECKS = 6


def _route(route):
    nodes, ref = route.nodes, route.refs

    def exact(path, **props):
        _check(nodes, path, props)
        if nodes[path].keys() - props.keys() - {"status", "phandle"}:
            raise ValueError

    route.check("/aliases", i2c0=_names(BUS))
    if list(nodes["/aliases"].values()).count(_names(BUS)) != 1:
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
    exact(DET, compatible=_names("maxim,max20342"), reg=_cells(0x35), status=_names("okay"),
          chg_det_int=ref(PINS, 43, 1), chg_det_ceb=nodes[usb_map.EXTCON]["vbus-gpios"],
          sbu_mos_en=ref(PINS, 17, 0), **{"interrupt-parent": ref(PINS), "interrupt-controller": b"",
          "pinctrl-names": _names("default"), "pinctrl-0": ref(PROFILE)})
    exact(PROFILE)
    exact(PROFILE + "/pins_usbdet_int", pinmux=_cells(0x2b00), **inputs)
    exact(PROFILE + "/pins_sbu_pd_en", pinmux=_cells(0x1100), **{"bias-disable": b""})
    # Both profiles exist on the saved board. The tree cannot settle ownership.
    route.check("/keypad@10010000", "mediatek,mt8512-kp mediatek,kp", 0x1000,
                **{"pinctrl-names": _names("default"), "pinctrl-0": ref(KEYPAD)})
    route.check(KEYPAD)
    route.check(KEYPAD + "/pins_cols", pinmux=_cells(0x2a01, 0x2b01),
                **{"input-enable": b"", "bias-pull-up": _cells(101)})


def _conflicts(route):
    domains = (route.refs(SYSIRQ), route.refs(GIC))
    pins = route.refs(PINS)
    lines = (16, 17, 43)
    gpio_refs = tuple(route.refs(PINS, n) for n in lines)
    signals = ("chg_det_int", "chg_det_ceb", "sbu_mos_en")
    groups = (PROFILE + "/pins_usbdet_int", PROFILE + "/pins_sbu_pd_en",
              usb_map.VBUS + "/pins_cmd_dat", KEYPAD + "/pins_cols")
    for path, props in route.nodes.items():
        if path != DET and b"maxim,max20342" in props.get("compatible", b"").split(b"\0"):
            raise ValueError
        if path.startswith(BUS + "/") and path.count("/") == 2 and path != DET:
            if len(props.get("reg", b"")) != 4 or props["reg"] == _cells(0x35):
                raise ValueError
        if (path.startswith((DET + "/", PROFILE + "/", BUS_PINS + "/"))
                and path not in (PROFILE + "/pins_usbdet_int", PROFILE + "/pins_sbu_pd_en",
                                 BUS_PINS + "/pins_bus")):
            raise ValueError
        if path.startswith(PINS + "/") and path not in groups and any(
                mux >> 8 in lines for mux, in struct.iter_unpack(">I", props.get("pinmux", b""))):
            raise ValueError
        if path not in (DET, usb_map.EXTCON) and any(
                data.startswith(gpio_refs) for key, data in props.items() if "gpio" in key or key in signals):
            raise ValueError
        if props.get("interrupt-parent") == pins and any(
                n in lines for n, _ in struct.iter_unpack(">2I", props.get("interrupts", b""))):
            raise ValueError
        if path.count("/") != 1 or path == BUS:
            continue
        if props.get("interrupt-parent", domains[0]) in domains and any(
                t == 0 and n == 23 for t, n, _ in struct.iter_unpack(">3I", props.get("interrupts", b""))):
            raise ValueError
        for start, size in struct.iter_unpack(">QQ", props.get("reg", b"")):
            if any(start < a + n and a < start + size for a, n in WINDOWS):
                raise ValueError


# Retain only connector records. Contradictory or unknown detector records fail closed.
RELEVANT = re.compile(r"max20342|chg_det_|sbu_mos|extcon_iddig|charger_hal_charger_update_status|"
                      r"moist|water|wetusb|\b(?:un)?wet\b|liquid|over voltage|"
                      r"(?:CDP|DCP|SDP) detected|gadget (?:RESET|\(high-speed\) pullup)", re.I)


def _events(log):
    last = -1
    for line in log.decode("ascii").splitlines():
        if not RELEVANT.search(line):
            continue
        match = re.fullmatch(r"\[ *([0-9]{1,9})\.([0-9]{6})\] (.+)", line)
        if not match:
            raise ValueError
        now = int(match[1]) * 1_000_000 + int(match[2])
        if now <= last:
            raise ValueError
        last = now
        yield match[3], now


def _trace(log):
    events = _events(log)

    def expect(text):
        event, time = next(events, (None, None))
        if event != text:
            raise ValueError
        return time

    def lookup(name, path):
        expect(f"of_get_named_gpiod_flags: parsed '{name}' property of node '{path}[0]' - status (0)")

    expect("max20342 is in low power state")
    expect("max20342 0-0035: max20342 revision ID 1")
    for name in ("chg_det_int", "chg_det_ceb", "sbu_mos_en"):
        lookup(name, DET)
    ext = "extcon-usb-gpio extcon_iddig: "
    expect(ext + "GPIO lookup for consumer id")
    expect(ext + "using device tree for GPIO lookup")
    for name in ("id-gpios", "id-gpio"):
        expect(f"of_get_named_gpiod_flags: can't parse '{name}' property of node '/extcon_iddig[0]'")
    expect(ext + "using lookup tables for GPIO lookup")
    expect(ext + "No GPIO consumer id found")
    expect(ext + "GPIO lookup for consumer vbus")
    expect(ext + "using device tree for GPIO lookup")
    lookup("vbus-gpios", usb_map.EXTCON)

    def status(online, flags):
        cc, limit, kind, hal, line = (("11", 3000, "10", "1, type: 6, current_limit: 3000", 888)
                                      if online else ("00", 0, "00", "0, type: 0, current_limit: 500", 928))
        expect(f"max20342_inquiry_charging_current:692 cci_stat=0b{cc}")
        expect(f"max20342 allowable current: {limit}")
        expect(f"max20342_inquiry_charger_type:714 chg_type=0b{kind} pr_chg_type=0b000")
        expect(f"charger_hal_charger_update_status: Charger online: {hal}.")
        expect(f"max20342_update_chg_state:{line} bitflags: 0x{flags:02x}")

    irq = "max20342 ISR is triggered"
    trigger = "Trigger detect_moist_worker"
    status(False, 0)
    scheduled = expect(trigger)
    for _ in range(CHECKS):
        if expect("detect_moist_worker") - scheduled < 20_000_000:
            raise ValueError
        expect("moist_det_man is set")
        expect(irq)
        scheduled = expect("Finite/Open: " + trigger)

    # One captured boot, including both pull-up intervals per CDP connection.
    gadget = "mtu3 11211000.usb: gadget "
    for cycle in range(CYCLES):
        for _ in range(3):
            expect(irq)
        status(True, 2)
        expect("max20342 cable in")
        expect("CDP detected, force switch to USB")
        expect(irq)
        for interval in range(2):
            expect(gadget + "(high-speed) pullup D+")
            expect(gadget + "RESET")
            if cycle and interval:
                expect(gadget + "RESET")
            expect(gadget + "(high-speed) pullup D-")
        expect(irq)
        status(False, 3)
        expect("max20342 cable out")
        expect(irq)
        expect(trigger)
    if next(events, None) is not None:
        raise ValueError


def validate(tree: bytes, log: bytes) -> dict:
    """Check the saved AO5 trace only. Return no free text, timestamps or device identifiers."""
    if (not isinstance(tree, bytes) or not isinstance(log, bytes)
            or not 0 < len(log) <= 4 << 20 or b"\0" in log):
        raise ValueError("Expected bounded AO5 connector evidence")
    try:
        usb_map.validate(tree)
        route = _Route(ram_map._nodes(tree))
        _route(route)
        _conflicts(route)
        _trace(log)
    except (ValueError, struct.error):
        raise ValueError("Missing or contradictory AO5 connector evidence") from None
    return dict(capture="matched", hardware_ready=False, compatible="maxim,max20342",
                bus=0, address=0x35, revision=1, clock_hz=400000,
                interrupt_gpio=43, interrupt_active_low=True, keypad_pin_overlap=True,
                ceb_gpio=16, shared_extcon_vbus=True, ceb_active_low=True, sbu_mos_gpio=17,
                archived_debounce_ms=20, debounce_verified=False, pin_ownership_verified=False,
                cdp_cycles=CYCLES, moisture_checks=CHECKS, wet_response_verified=False,
                power_only_verified=False, enumeration_verified=False, physical_current_verified=False)
