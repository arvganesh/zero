"""Exercise missed charger events during key standby, in private Bellatrix4."""
import argparse
import json
from pathlib import Path
import re
import select

from . import (live_return as live, power_return as power, save_return as save,
               standby_return as standby)


PLANS = {"saved": (0, 2, 0), "torn": (0, 2, 5, 0),
         "repair": (0, 2, 4, 0), "reopen": (0, 2, 3, 0)}
FRAMES = {name: len(steps) + 1 for name, steps in PLANS.items()}


class Trial(standby.Trial):
    def __init__(self, case):
        super().__init__(case)
        self.steps = PLANS[case]
        self.frames = FRAMES[case]
        self.noise = 0
        self.gap = 0

    def exercise(self, mon, reader, page):
        device = power.pmic_trial.primary(mon.command)
        self.original = live._pixels(reader.memory)
        reader.line(power._status(0), b"z")
        reader.line(b"POWER standby key")
        self._capture(0, reader, True)
        standby._set(mon.command, device, 2)
        reader.line(power._status(2), standby.NOTICE)
        reader.line(b"POWER refreshed event")
        self._capture(2, reader, True)
        if (not any(power._icon(self.rendered[0])) or
                power._icon(self.rendered[0]) == power._icon(self.rendered[2])):
            raise RuntimeError("Charging icon did not change")
        silent = self.steps[2]
        standby._set(mon.command, device, silent)
        last = begin = mon.field("now-ns")
        checks = mon.field("pulses")
        uart = reader.console.uart
        while not select.select([uart], [], [], .04)[0]:
            now = mon.field("now-ns")
            if now - begin > 18 * standby.SECOND:
                raise RuntimeError(f"Silent change ignored through {self.noise} redundant cover events")
            if now - last >= 300_000_000:
                self.gap = max(self.gap, now - last)
                last = now
                self.noise += 1
                uart.sendall(b"}")
        reader.line(power._status(silent))
        reader.line(b"POWER refreshed timer")
        self.delay = mon.field("now-ns") - begin
        self.checks = mon.field("pulses") - checks
        self.gap = max(self.gap, begin + self.delay - last)
        self._capture(silent, reader, True)
        if power._icon(self.rendered[0]) != power._icon(self.rendered[silent]):
            raise RuntimeError("Charging icon remained visible after the silent change")
        self.refreshes = ["event", "timer"]
        if silent:
            standby._set(mon.command, device, 0)
            reader.line(power._status(0), standby.NOTICE)
            reader.line(b"POWER refreshed event")
            self.refreshes.append("event")
            self._capture(0, reader, True)
        reader.line(b"POWER resumed", b"n")
        reader.show(page)

    def validate(self, raw, frames, **kwargs):
        io, boot = super().validate(raw, frames, **kwargs)
        io.update(ignored_open_events=self.noise, longest_gap_ns=self.gap,
                  silent_change_ns=io.pop("silent_unplug_ns"),
                  silent_change_checks=io.pop("silent_unplug_checks"),
                  key_restores=io.pop("cover_restores"))
        del io["checks_while_charging"]
        return io, boot


def check_result(report, control, previous, closed):
    save.check_result(report, control, power_frames=FRAMES)
    if (report["physical_charging_verified"] is not False or report["physical_suspend_verified"] is not False
            or report["battery_percentage"] is not None or report["fallback_seconds"] != 15
            or report["frames"] != sum(row["frames"] for row in report["cases"].values())
            or report["frames"] != 39):
        raise RuntimeError("Unexpected power scope or redraw count")
    for key in ("reader", "fixture"):
        if report["admission"][key] != dict(reader_sha256=report[key + "_sha256"],
                                             rejected=dict.fromkeys(power.REJECTED, 7),
                                             mmio_events=0, writable_image_unchanged=True):
            raise RuntimeError("Missing power admission evidence")
    images = {}
    for name, steps in PLANS.items():
        row = report["cases"][name]
        io, prior = row["io"], previous["cases"][name]
        delay, checks = io["silent_change_ns"], io["silent_change_checks"]
        noise, gap = io["ignored_open_events"], io["longest_gap_ns"]
        if (not 13 * standby.SECOND <= delay <= 18 * standby.SECOND
                or not 4 <= checks <= row["checks"] or not 20 <= noise <= 60
                or not 300_000_000 <= gap < standby.SECOND
                or not noise * 300_000_000 <= delay <= gap * (noise + 1)):
            raise RuntimeError("Inconsistent silent change timing in " + name)
        if (row["boot_model"] != dict(boot_area_bytes=4 << 20, in_memory=True)
                or row["linux_boot_areas"] != [4 << 20] * 2
                or any(row[k] != prior[k] for k in ("prior_sha256", "after_sha256", "marked_frame"))
                or io["refreshes"] != ["event", "timer"] + (["event"] if steps[2] else [])
                or io["key_restores"] != 1 or io["touch_transfers"] != prior["io"]["touch_transfers"]
                or io["preserved_frame"] != closed["cases"][name]["io"]["preserved_frame"]
                or io["pmic_samples"] != len(steps) or io["pmic_reads"] != len(steps) * 6
                or io["pmic_rx_bytes"] != len(steps) * 8 or io["pmic_writes"] != 0
                or io["pmic_tx"] != power.PAGE or io["pmic_rx"] != power.PAGE + 64):
            raise RuntimeError("Unexpected wake, storage or transfer in " + name)
        for col, key in enumerate(("input_history", "charger_history", "thermistor_history")):
            if io[key] != [power.STATES[i][col] for i in steps]:
                raise RuntimeError("Unexpected power samples in " + name)
        if set(io["standby_sha256"]) != {power.LABELS[i] for i in steps}:
            raise RuntimeError("Unexpected standby modes in " + name)
        for key, digest in io["standby_sha256"].items():
            if not re.fullmatch("[0-9a-f]{64}", digest) or images.setdefault(key, digest) != digest:
                raise RuntimeError("Inconsistent standby frame for " + key)
    if len(set(images.values())) != 5:
        raise RuntimeError("Indistinguishable power states")


def references():
    def read(name):
        return json.loads((save.ROOT / "docs" / (name + ".json")).read_bytes())

    return read("zero-readiness")["stock_geometry"]["ext4"], read("power-return"), read("standby-return")


def run(qemu):
    save.stock.layout.audit(stock_report=None, partition_report=None)
    qemu = Path(qemu).resolve(strict=True)
    normal, fixture, initial, blocks = save._inputs(power=True)
    admission = dict(reader=power._admission(normal), fixture=power._admission(fixture))
    cases = save._run_cases(qemu, normal, fixture, initial, blocks, Trial)
    report = save._report(cases, power_frames=FRAMES)
    report.update(admission=admission, physical_charging_verified=False,
                  physical_suspend_verified=False, battery_percentage=None,
                  fallback_seconds=15, frames=sum(row["frames"] for row in cases.values()))
    check_result(report, *references())
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", required=True)
    print(json.dumps(run(**vars(parser.parse_args())), indent=2))

