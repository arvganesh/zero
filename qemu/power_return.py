"""Exercise read-only PMIC telemetry, cover wake, recovery and a durable bookmark.

Only a private simulator can supply these test states. The six input choices
change the model through QMP. No USB connection or physical bus is used.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile

from . import (handoff_trial, high_trial as high, live_return as live, pmic_admission,
               pmic_trial, power_trace, ram_map, ram_shelf, save_return as save)

# External power, charger state, temperature status, displayed operating mode.
STATES = (
    (0, 0, 0, "Discharging"),
    (1, 0, 0, "Discharging"),
    (1, 1, 0, "Charging"),
    (1, 15, 0, "Full"),
    (1, 16, 0, "Charger temperature alert"),
    (1, 1, 7, "Battery sensor open"),
)
LABELS = ("unplugged", "connected", "charging", "full", "alert", "sensor")
FULL = (0, 1, 2, 3, 4, 5, 0)
PLANS = {"saved": FULL, "torn": (0, 5, 0), "repair": (0, 4, 0), "reopen": FULL}
FRAMES = {case: 2 * len(steps) for case, steps in PLANS.items()}
EVENTS = ("i2c_event", "i2c_send", "i2c_send_async", "i2c_recv")
PAGE = 0x47a02000


def _status(index):
    external, _, fault, mode = STATES[index]
    voltage, temp = ("unknown", "unknown") if fault else ("4000", "250")
    return f"PMIC external={str(bool(external)).lower()} mv={voltage} temp_deci_c={temp} mode={mode}".encode()


def _icon(frame):
    return b"".join(frame[y*1272+1044:y*1272+1108] for y in range(64, 108))


def _visual(frames):
    if set(frames) != set(range(6)) or any(len(v) != 1272*1696 for v in frames.values()):
        raise RuntimeError("Missing standby display")
    # Only the input label changes between attached and unplugged.
    pmic_trial.check_frames([frames[0], frames[1], frames[0]])
    base = frames[0]
    for number, image in frames.items():
        if (_icon(image) != _icon(base)) != (number == 2):
            raise RuntimeError("Wrong charging bolt")
        outside = bytearray(image)
        for y in range(64, 108):
            pos = y*1272 + 1044
            outside[pos:pos+64] = base[pos:pos+64]
        if outside[:1240*1272] != base[:1240*1272] or outside[1370*1272:] != base[1370*1272:]:
            raise RuntimeError("Charge status changed unrelated content")
        if number > 0 and image[1300*1272:1370*1272] != frames[1][1300*1272:1370*1272]:
            raise RuntimeError("Connected label missing")
    modes = {image[1240*1272:1300*1272] for image in frames.values()}
    if len(modes) != 5 or frames[0][1240*1272:1300*1272] != frames[1][1240*1272:1300*1272]:
        raise RuntimeError("Missing or incorrect operating mode")


class Trial:
    def __init__(self, case, images=None, *, steps=None):
        self.case = case
        self.steps = PLANS[case] if steps is None else steps
        self.frames = 2 * len(self.steps)
        self.images = images
        self.rendered = {}
        self.quiet_checks = 0

    @staticmethod
    def trace_args():
        return [arg for event in EVENTS for arg in ("-trace", "enable=" + event)]

    def exercise(self, mon, reader, page):
        qmp = mon.command
        device = pmic_trial.primary(qmp)
        if qmp("qom-get", path=device, property="zero-sample") != 0:
            raise RuntimeError("Unexpected power on initial boot")
        for index in self.steps:
            qmp("qom-set", path=device, property="zero-sample", value=index)
            if qmp("qom-get", path=device, property="zero-sample") != index:
                raise RuntimeError("Virtual power input failed")
            reader.line(_status(index), b"{")
            reader.line(b"POWER standby cover")
            reader.show(LABELS[index], asleep=True)
            start = high.FRAMES-high.RAM + 1272*1696
            frame = reader.memory[start:start+1272*1696]
            first = index not in self.rendered
            if self.rendered.setdefault(index, frame) != frame:
                raise RuntimeError("Unplugged frame changed after a power transition")
            if first and self.images and self.case == "saved":
                capture = reader.path.with_name("capture.png")
                qmp("screendump", filename=str(capture), format="png")
                path = self.images / ("power-" + LABELS[index] + ".png")
                with path.open("xb") as output:
                    output.write(capture.read_bytes())
            # A navigation key cannot turn a page or wake a closed cover.
            reader.console.uart.sendall(b"n")
            if index == 2:
                checks = mon.field("pulses")
                live._wait(mon, checks + 2)
                self.quiet_checks += mon.field("pulses") - checks
            reader.console.quiet(.05)
            reader.line(b"POWER resumed", b"}")
            reader.show(page)
        if self.steps == FULL:
            _visual(self.rendered)

    def validate(self, raw, frames, **kwargs):
        io, boot = power_trace.validate(raw, frames, **kwargs,
                                        external=tuple(STATES[i][0] for i in self.steps),
                                        samples=tuple(STATES[i][1:3] for i in self.steps))
        io.update(cover_restores=len(self.steps), checks_while_charging=self.quiet_checks,
                  standby_sha256={LABELS[i]: hashlib.sha256(v).hexdigest()
                                  for i, v in self.rendered.items()})
        return io, boot


def _admission(inputs):
    """Challenge both the Python map check and the compiled entry code."""
    import amaro
    layout, image, tree, iomem, shelf = inputs
    rejected = {}
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        high._stub(folder)
        dtb = folder / "input.dtb"
        (folder / "reader.elf").write_bytes(image)
        (folder / "shelf.bin").write_bytes(shelf)
        args = [amaro.QEMU, "-machine", "amaro32", "-accel", "tcg", "-nodefaults", "-no-reboot",
                "-kernel", folder / "stub", *ram_shelf._loader(folder / "reader.elf"),
                *ram_shelf._loader(dtb, ram_map.DTB),
                *ram_shelf._loader(folder / "shelf.bin", ram_map.SHELF_START)]
        for label, altered in (*pmic_admission.cases(tree), ("reserved_buffer", high._reserved(tree, PAGE))):
            try:
                ram_map.validate(altered, image, len(shelf), iomem=iomem, high=True, bellatrix=True,
                                 store=True, stock_return=True, boot_watch=True, live_watch=True,
                                 live_journal=True, power=True, live_power=True)
            except ValueError as exc:
                if label == "reserved_buffer" and "overlaps" not in str(exc):
                    raise
            else:
                raise RuntimeError("Host accepted invalid telemetry metadata")
            dtb.write_bytes(altered)
            handoff_trial.observe(args, 7, layout["segments"][-1], high=True)
            rejected[label] = 7
    return dict(rejected=rejected, reader_sha256=hashlib.sha256(image).hexdigest(),
                mmio_events=0, writable_image_unchanged=True)


REJECTED = ("bus_alias", "controller", "dma", "frequency", "clock", "bus_irq",
            "primary_address", "primary_model", "pmic_irq", "irq_parent",
            "secondary_address", "secondary_disabled", "reserved_buffer")


def check_result(report, control):
    save.check_result(report, control, power_frames=FRAMES)
    if (report["physical_charging_verified"] is not False or report["physical_suspend_verified"] is not False
            or report["battery_percentage"] is not None or report["cover_restores"] != 20
            or report["pmic_reads"] != 120 or report["pmic_writes"] != 0 or report["frames"] != 60):
        raise RuntimeError("Unexpected power trial scope")
    for name in ("reader", "fixture"):
        if report["admission"][name] != dict(reader_sha256=report[name + "_sha256"],
                                             rejected=dict.fromkeys(REJECTED, 7),
                                             mmio_events=0, writable_image_unchanged=True):
            raise RuntimeError("Invalid power admission result for " + name)
    cases = report["cases"]
    images = cases["saved"]["io"]["standby_sha256"]
    if (set(images) != set(LABELS) or len(set(images.values())) != len(STATES)
            or any(not re.fullmatch("[0-9a-f]{64}", value) for value in images.values())):
        raise RuntimeError("Incomplete standby frame history")
    for case, steps in PLANS.items():
        io = cases[case]["io"]
        count = len(steps)
        for field, column in zip(("input_history", "charger_history", "thermistor_history"), range(3)):
            if io[field] != [STATES[i][column] for i in steps]:
                raise RuntimeError("Incorrect " + field + " in " + case)
        if (io["pmic_samples"] != count or io["cover_restores"] != count or io["pmic_reads"] != count * 6
                or io["pmic_rx_bytes"] != count * 8 or io["pmic_writes"] != 0
                or io["pmic_tx"] != PAGE or io["pmic_rx"] != PAGE + 64
                or (io["checks_while_charging"] < 2 if 2 in steps else io["checks_while_charging"] != 0)
                or io["standby_sha256"] != {LABELS[i]: images[LABELS[i]] for i in steps}):
            raise RuntimeError("Incomplete sensor or cover evidence in " + case)


def _report(cases, admission):
    result = save._report(cases, power_frames=FRAMES)
    result.update(admission=admission, physical_charging_verified=False, physical_suspend_verified=False,
                  battery_percentage=None, frames=sum(row["frames"] for row in cases.values()))
    for field in ("pmic_reads", "pmic_writes", "cover_restores"):
        result[field] = sum(row["io"][field] for row in cases.values())
    data = json.loads((save.ROOT / "docs/zero-readiness.json").read_bytes())
    check_result(result, data["stock_geometry"]["ext4"])
    return result


def run(qemu, images=None):
    save.stock.layout.audit(stock_report=None, partition_report=None)
    qemu = Path(qemu).resolve(strict=True)
    if images is not None:
        images = Path(images)
        images.mkdir(mode=0o700, exist_ok=False)
    normal, fixture, initial, blocks = save._inputs(power=True)
    admission = {"reader": _admission(normal), "fixture": _admission(fixture)}
    cases = save._run_cases(qemu, normal, fixture, initial, blocks, lambda case: Trial(case, images))
    return _report(cases, admission)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    parser.add_argument("--screens", type=Path, help="New directory for the six standby PNGs")
    args = parser.parse_args()
    print(json.dumps(run(args.qemu, args.screens), indent=2))
