"""Compare a saved AO5 DTB with Zero's ARM32 profile. Never probe hardware."""
import argparse
import json
from pathlib import Path
import re
import struct
import subprocess

if not __package__:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qemu import display_map, irq_map, lid_map, panel_power_map, radio_map, touch_map
from qemu.inspect_ao5 import check_region, reservations

ROOT = Path(__file__).resolve().parents[1]
CAPTURE = ROOT.parent / "pw7-diagnostics/live/hardware.dtb"
# Model scope from hw/arm/amaro.c and the guest drivers. Physical validation
# is deliberately independent of every static DTB comparison below.
GAPS = {
    "startup": ("Synthetic reset, ARM32, LPAE, timer, GIC and serial",
                "Physical handoff, memory ownership, diagnostic output and independent recovery remain unverified."),
    "watchdog": ("Host supervisor and autonomous virtual boot timer with a one-attempt selector",
                 "Watchdog ownership and the remaining timeout at handoff are unknown."),
    "display": ("Y4 with direct or fixed translated DMA and separate Bellatrix Y8 with direct DMA",
                "Panel power sequencing, waveforms, temperature compensation and hardware DMA translation remain unverified."),
    "touch": ("Single-contact FocalTech default and v2 reports via I2C and DMA",
              "Sensor rails, reset, interrupt setup and DMA coherency need physical validation."),
    "storage": ("RAM shelf with host-backed journal, virtual book card and isolated read-only GPT inspector",
                "The virtual book card overlaps stock data. Real controller ownership and the physical partition tables remain unverified."),
    "usb": ("USB ECM in simulation, including a one-shot import while reading and recovery from a stalled transfer",
            "Physical MTU3 setup, enumeration, cable events and filesystem ownership are unverified."),
    "wifi": ("Offline TCP over paired Ethernet queues with ARP and IPv4",
             "MediaTek connectivity, radio power, firmware loading and network association are unverified."),
    "charging": ("Mac battery indicator and virtual BD71828 telemetry",
                 "Native charger control, fuel gauge, thermal limits and charging during sleep remain unverified."),
    "sleep": ("Reader standby, simulated GPIO14 cover and shared touch interrupt and low Mac battery warning",
              "SoC suspend, wake sources, power rails and peripheral restoration remain unverified."),
}

PMIC = "/i2c@10019000/bd71828@4b"
PANEL = "/i2c@11007000/fiti@3C"
SCREEN = "/hwtcon_v2@14000000"
SENSOR = "/i2c@1001e000/focaltech@38"
CARD = "/mmc@11230000"
WD = "/toprgu@10007000"


def requirements():
    # Keep the guest's fixed cell table as the single source of truth. Reject
    # any unparsed rows if its Rust representation changes.
    source = (ROOT / "src/bin/ao5_fdt.rs").read_text()
    rows = source.split("const REQUIRED:", 1)[1].split("= &[", 1)[1].split("];", 1)[0]
    pattern = re.compile(r'\s*\(\s*"([^"]+)",\s*"([^"]+)",\s*&\[([^\]]*)\],?\s*\),')
    groups = {name: {} for name in GAPS}
    while rows.strip():
        match = pattern.match(rows)
        if not match:
            raise ValueError("Unsupported guest resource table")
        node, prop, cells = match.groups()
        values = [int(x, 0) for x in cells.split(",") if x.strip()]
        name = ("display" if node.startswith((SCREEN, "/reserved-memory")) else
                "touch" if node.startswith(("/pinctrl", "/i2c")) else
                "storage" if node in (CARD, "/falcon") else "startup")
        groups[name][node, prop] = struct.pack(f">{len(values)}I", *values)
        rows = rows[match.end():]
    if any(not groups[k] for k in ("startup", "display", "touch", "storage")):
        raise ValueError("Incomplete guest resource table")
    # Additional board dependencies outside the emulator driver's contract.
    # None requires a nonempty property. Empty bytes represent a DT boolean.
    groups["startup"].update({
        ("/", "model"): b"MT8113 Bellatrix device for AO5\0",
        ("/cpus/cpu@0", "compatible"): b"arm,cortex-a53\0",
        ("/cpus/cpu@1", "compatible"): b"arm,cortex-a53\0", ("/psci", "method"): b"smc\0"})
    groups["watchdog"][WD, "registered-in-atf"] = struct.pack(">I", 1)
    groups["display"].update({
        (SCREEN, "iommus"): None, (SCREEN, "clocks"): None, (SCREEN, "mboxes"): None,
        (PANEL, "compatible"): b"fiti,pmic-fp9937\0", (PANEL, "epd-supply"): None,
        (PMIC + "/regulators/LDO4", "phandle"): None})
    groups["touch"][SENSOR, "compatible"] = b"focaltech,fts\0"
    groups["touch"].update({(SENSOR, k): None for k in
                            ("vdd-supply", "vcc_i2c-supply", "focaltech,reset-gpio")})
    groups["storage"].update({(CARD, "compatible"): b"falcon_blk\0", (CARD, "clocks"): None,
                              (CARD, "vmmc-supply"): None, (CARD, "vqmmc-supply"): None})
    groups["charging"].update({
        (PMIC, "compatible"): b"rohm,bd71828\0", (PMIC, "rohm,charger-sense-resistor"): None,
        ("/charger", "compatible"): b"mediatek,charger\0", ("/charger", "battery_cv"): None,
        ("/charger", "enable_sw_safety_timer"): b""})
    controller = "/pinctrl@1000b000"
    pins = controller + "/eink_hall_pins_default"
    groups["sleep"].update({
        ("/eink_hall", "compatible"): b"amzn,hall\0",
        ("/eink_hall", "hall_int_n"): struct.pack(">III", 0x16, 14, 0),
        ("/eink_hall", "enable-active-high"): b"",
        (controller, "phandle"): struct.pack(">I", 0x16),
        ("/eink_hall", "pinctrl-0"): struct.pack(">I", 0x61),
        (pins, "phandle"): struct.pack(">I", 0x61),
        (pins + "/pins_int", "pinmux"): struct.pack(">I", 0xe00),
        (pins + "/pins_int", "input-enable"): b"",
        (PMIC, "wakeup-source"): b"", ("/cpus/idle-states", "entry-method"): b"psci\0",
        ("/cpus/idle-states/mcdi-cpu", "arm,psci-suspend-param"): None})
    groups["usb"].update({
        ("/usb@11211000", "compatible"): b"mediatek,mtu3\0",
        ("/usb@11211000", "dr_mode"): b"otg\0",
        ("/usb@11211000", "clocks"): None,
        ("/usb@11211000", "power-domains"): None})
    groups["wifi"].update({
        ("/wifi@18000000", "compatible"): b"mediatek,wifi\0",
        ("/consys@18002000", "compatible"): b"mediatek,mt8512-consys\0"})
    return groups


def query(raw, *args):
    # Feed one bounded, immutable snapshot via stdin. No filesystem paths,
    # arbitrary DT strings, boot arguments or tool diagnostics enter output.
    return subprocess.run(["fdtget", *args], input=raw, check=True, timeout=5,
                          capture_output=True).stdout.decode("ascii").splitlines()


def compare(raw):
    header = list(reservations(raw))
    groups = requirements()
    regions = query(raw, "-l", "-", "/reserved-memory")
    if not regions or len(regions) > 128:
        raise ValueError("Invalid reservation list")
    ranges = [("/reserved-memory/" + name, "reg") for name in regions]
    keys = set(ranges).union(*groups.values())
    def ancestors(node):
        while node != "/":
            yield node
            node = node.rsplit("/", 1)[0] or "/"

    keys.update((path, "status") for node, _ in list(keys) for path in ancestors(node))
    keys = sorted(keys)
    lines = query(raw, "-t", "bx", "-d", "?", "-", *(v for key in keys for v in key))
    props = {key: None if line == "?" else bytes(int(v, 16) for v in line.split())
             for key, line in zip(keys, lines, strict=True)}

    def matches(node, key, expected):
        value = props[node, key]
        return (all(props[path, "status"] in (None, b"okay\0", b"ok\0") for path in ancestors(node)) and
                (bool(value) if expected is None else value == expected))

    checks = {k: all(matches(*pair, value) for pair, value in group.items())
              for k, group in groups.items()}
    checks["display"] &= props[PANEL, "epd-supply"] == props[PMIC + "/regulators/LDO4", "phandle"]
    self_size = None
    try:
        for base, size in header:
            if base == 0x44000000 and self_size is None and size <= 0x80000:
                self_size = size
            else:
                check_region(base, size, "header")
        for key in ranges:
            data = props[key]
            if not data or len(data) % 16:
                raise ValueError("Invalid reservation")
            for base, size in struct.iter_unpack(">QQ", data):
                if not size or base + size >= 1 << 64:
                    raise ValueError("Invalid reservation")
                check_region(base, size, "static")
        checks["startup"] &= self_size is not None
    except ValueError:
        checks["startup"] = False
    return checks, None if self_size is None else max(0, len(raw) - self_size)


def report(tree=CAPTURE):
    """Return static profile evidence only. A matched capture cannot clear a physical gap."""
    captured, excess, route, touch, interrupts = {}, None, None, None, None
    panel_power = lid = None
    path = Path(tree)
    try:
        if not path.exists():
            status = "missing"
        elif not path.is_file() or not 40 <= path.stat().st_size <= 0x80000:
            status = "invalid"
        else:
            raw = path.read_bytes()
            captured, excess = compare(raw)
            if captured["startup"]:
                try:
                    interrupts = irq_map.validate(raw)
                except ValueError:
                    captured["startup"] = False
            if captured["display"]:
                try:
                    route = display_map.validate(raw)
                    panel_power = panel_power_map.validate(raw)
                except ValueError:
                    route = None
                    captured["display"] = False
            if captured["sleep"]:
                try:
                    lid = lid_map.validate(raw)
                except ValueError:
                    captured["sleep"] = False
            if captured["touch"]:
                try:
                    touch = touch_map.validate(raw)
                except ValueError:
                    captured["touch"] = False
            status = "matched" if all(captured.values()) else "different"
    except (OSError, IndexError, subprocess.TimeoutExpired):
        status = "unavailable"
    except (ValueError, subprocess.CalledProcessError):
        status = "invalid"
    return dict(ready=False, capture=status, dtb_unreserved_bytes=excess, interrupt_route=interrupts,
                saved_radio_inventory=radio_map.saved_inventory(),
                display_route=route, panel_power_route=panel_power, touch_route=touch, lid_route=lid,
                checks={name: dict(captured=captured.get(name, False), model=model,
                                   gap=gap, verified=False)
                        for name, (model, gap) in GAPS.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dtb", type=Path, default=CAPTURE)
    print(json.dumps(report(parser.parse_args().dtb), indent=2))
