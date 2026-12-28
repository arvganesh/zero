"""Change virtual power while a monitored reader sleeps under one closed cover.

QMP supplies sensor state only. A notification contains no sensor bytes and
one unplug is deliberately silent to exercise the periodic recheck.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

from . import power_return as power, save_return as save, live_return as live, high_trial as high


NOTICE = b"\x81"
PLANS = {
    "saved": (0, 1, 2, 2, 4, 5, 2, 3, 0),
    "torn": (0, 2, 2, 5, 0),
    "repair": (0, 2, 4, 4, 3, 0),
    "reopen": (0, 1, 2, 2, 4, 5, 2, 3, 2, 0),
}
FRAMES = {name: 2 + sum(a != b for a, b in zip(steps, steps[1:])) for name, steps in PLANS.items()}
SECOND = 1_000_000_000


def _set(qmp, device, value):
    qmp("qom-set", path=device, property="zero-sample", value=value)
    if qmp("qom-get", path=device, property="zero-sample") != value:
        raise RuntimeError("Failed to set virtual state")


class Trial(power.Trial):
    boot_mib = 4

    def __init__(self, case):
        super().__init__(case)
        self.steps = PLANS[case]
        self.frames = FRAMES[case]
        self.refreshes = []
        self.delay = 0
        self.checks = 0
        self.original = None

    def _capture(self, index, reader, changed):
        label = power.LABELS[index]
        if changed:
            reader.show(label, asleep=True)
        else:
            observed = high._screen(reader.qmp, reader.memory, reader.path, asleep=True, mdp=True)
            if observed != reader.seen[label]:
                raise RuntimeError("Duplicate notification changed the display")
        start = high.FRAMES - high.RAM + 1272 * 1696
        image = reader.memory[start:start+1272*1696]
        if self.rendered.setdefault(index, image) != image or live._pixels(reader.memory) != self.original:
            raise RuntimeError("Charge refresh changed a restored frame or the reading buffer")

    def exercise(self, mon, reader, page):
        qmp = mon.command
        device = power.pmic_trial.primary(qmp)
        if qmp("qom-get", path=device, property="zero-sample") != 0:
            raise RuntimeError("Unexpected initial power")
        self.original = live._pixels(reader.memory)
        # The hint while awake must not enter standby or change the book.
        reader.console.uart.sendall(NOTICE)
        reader.console.quiet(.07)
        reader.line(power._status(0), b"{")
        reader.line(b"POWER standby cover")
        self._capture(0, reader, True)
        reader.tap((1050, 850))
        reader.console.quiet(.10)
        for key in (b"n", b"{"):
            reader.console.uart.sendall(key)
            reader.console.quiet(.05)
        for i, index in enumerate(self.steps[1:], 1):
            timer = self.case == "reopen" and i == len(self.steps) - 1
            changed = self.steps[i-1] != index
            _set(qmp, device, index)
            if timer:
                # No notification. Wait on the independent monitor until
                # within the serial reader's ten-second response window.
                begin = mon.field("now-ns")
                checks = mon.field("pulses")
                live._wait(mon, checks + 4)
            if changed:
                reader.line(power._status(index), b"" if timer else NOTICE)
                reason = "timer" if timer else "event"
                reader.line(b"POWER refreshed " + reason.encode())
                if timer:
                    self.delay = mon.field("now-ns") - begin
                    self.checks = mon.field("pulses") - checks
            else:
                reader.line(b"POWER unchanged", NOTICE)
                reason = "unchanged"
            self.refreshes.append(reason)
            self._capture(index, reader, changed)
            if self.case == "saved" and not changed:
                checks = mon.field("pulses")
                live._wait(mon, checks + 2)
                self.quiet_checks = mon.field("pulses") - checks
                reader.console.quiet(.05)
        if len(self.rendered) == 6:
            power._visual(self.rendered)
        reader.line(b"POWER resumed", b"}")
        reader.show(page)
        reader.console.uart.sendall(b"}")
        reader.console.quiet(.05)
        if live._pixels(reader.memory) != self.original:
            raise RuntimeError("Reading page changed on wake")

    def validate(self, raw, frames, **kwargs):
        io, boot = super().validate(raw, frames, **kwargs)
        io.update(cover_restores=1, refreshes=self.refreshes, silent_unplug_ns=self.delay,
                  silent_unplug_checks=self.checks, preserved_frame=hashlib.sha256(self.original).hexdigest())
        return io, boot


def run(qemu):
    save.stock.layout.audit(stock_report=None, partition_report=None)
    qemu = Path(qemu).resolve(strict=True)
    normal, fixture, image, blocks = save._inputs(power=True)
    admission = dict(reader=power._admission(normal), fixture=power._admission(fixture))
    cases = save._run_cases(qemu, normal, fixture, image, blocks, Trial)
    return _report(cases, admission)


def _report(cases, admission):
    report = save._report(cases, power_frames=FRAMES)
    report.update(admission=admission, physical_charging_verified=False,
                  physical_suspend_verified=False, battery_percentage=None,
                  fallback_seconds=15, cover_restores=len(cases),
                  frames=sum(row["frames"] for row in cases.values()))
    for key in ("pmic_samples", "pmic_reads", "pmic_writes"):
        report[key] = sum(row["io"][key] for row in cases.values())
    for mode in ("event", "timer", "unchanged"):
        report[mode] = sum(row["io"]["refreshes"].count(mode) for row in cases.values())
    docs = save.ROOT / "docs"
    control = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
    check_result(report, control, json.loads((docs / "power-return.json").read_bytes()))
    return report


def check_result(report, control, previous):
    save.check_result(report, control, power_frames=FRAMES)
    if (report["physical_charging_verified"] is not False or report["physical_suspend_verified"] is not False
            or report["battery_percentage"] is not None or report["fallback_seconds"] != 15
            or report["cover_restores"] != 4 or report["frames"] != 50
            or report["pmic_samples"] != 30 or report["pmic_reads"] != 180 or report["pmic_writes"] != 0
            or (report["event"], report["timer"], report["unchanged"]) != (21, 1, 4)):
        raise RuntimeError("Unexpected standby scope or power totals")
    for key in ("reader", "fixture"):
        if report["admission"][key] != dict(reader_sha256=report[key + "_sha256"],
                                             rejected=dict.fromkeys(power.REJECTED, 7),
                                             mmio_events=0, writable_image_unchanged=True):
            raise RuntimeError("Missing power admission evidence")
    images = previous["cases"]["saved"]["io"]["standby_sha256"]
    for name, steps in PLANS.items():
        row = report["cases"][name]
        prior = previous["cases"][name]
        io = row["io"]
        actions = ["event" if a != b else "unchanged" for a, b in zip(steps, steps[1:])]
        delay, checks = io["silent_unplug_ns"], io["silent_unplug_checks"]
        if name == "reopen":
            actions[-1] = "timer"
            # Measured from host injection after checking the last frame.
            # The reader's deadline starts slightly earlier, at sample time.
            if not 13 * SECOND <= delay <= 18 * SECOND or not 4 <= checks <= row["checks"]:
                raise RuntimeError("Missing periodic unplug detection")
        elif delay or checks:
            raise RuntimeError("Unexpected silent change")
        if (row["boot_model"] != dict(boot_area_bytes=4194304, in_memory=True)
                or row["linux_boot_areas"] != [4194304, 4194304]
                or any(row[k] != prior[k] for k in ("prior_sha256", "after_sha256", "marked_frame"))
                or io["refreshes"] != actions or io["cover_restores"] != 1
                or io["touch_transfers"] != prior["io"]["touch_transfers"] + 2
                or io["pmic_samples"] != len(steps) or io["pmic_reads"] != len(steps) * 6
                or io["pmic_rx_bytes"] != len(steps) * 8 or io["pmic_writes"] != 0
                or io["pmic_tx"] != power.PAGE or io["pmic_rx"] != power.PAGE + 64
                or (io["checks_while_charging"] < 2 if name == "saved" else io["checks_while_charging"] != 0)
                or io["standby_sha256"] != {power.LABELS[i]: images[power.LABELS[i]] for i in steps}
                or not re.fullmatch("[0-9a-f]{64}", io["preserved_frame"])
                or (io["preserved_frame"] == row["marked_frame"]) != (name != "torn")):
            raise RuntimeError("Unexpected redraw, power, progress or wake evidence in " + name)
        for col, key in enumerate(("input_history", "charger_history", "thermistor_history")):
            if io[key] != [power.STATES[i][col] for i in steps]:
                raise RuntimeError("Unexpected power samples in " + name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", required=True, type=Path)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
