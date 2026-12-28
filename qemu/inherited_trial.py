"""Run a diskless ARM32 reader with the corrected Bellatrix4 inherited timer model."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import socket
import struct
import tempfile
import time

from . import (guest_return as guest, high_trial as high, inherited_check as check, live_return as live,
               msdc_trial, native_image as image, panel_trial, panel_watch, stock_geometry as stock,
               stock_return as cold, toprgu_return as timer, toprgu_trace as trace, warm_return as warm,
               wrot_trial as wrot)

SECOND = trace.SECOND
BUDGET = check.BUDGET
PERMIT = struct.pack("<8I", *(word for value in (int.from_bytes(b"ZRG1", "little"), image.RGU_BASE, 31, 13000000)
                              for word in (value, value ^ 0xffffffff)))


def _stage(memory, layout, name):
    slot = image.RGU_SLOT - high.RAM
    if (layout["toprgu"] != dict(start=image.RGU_SLOT, end=image.RGU_SLOT+32, privileged_page=image.RGU_BASE)
            or slot < high.BASE-high.RAM+20 or slot+32 > high.ENTRY-high.RAM or any(memory[slot:slot+32])):
        raise RuntimeError("Unexpected watchdog grant slot")
    if name != "missing":
        memory[slot:slot+32] = PERMIT
        if name == "damaged":
            memory[slot+7] ^= 1


def _quiet(mon, reader, seconds, frame):
    start = mon.sample()
    while mon.field("now-ns") < start["now"] + seconds*SECOND:
        if mon.resets or not mon.command("query-status")["running"]:
            raise RuntimeError("Lost the foreground while waiting")
        reader.console.quiet(.10)
    end = mon.sample()
    current = high._screen(mon.command, reader.memory, reader.path, asleep=frame == "sleep", mdp=True)
    if current != reader.seen[frame]:
        raise RuntimeError("Quiet screen changed")
    high._check(reader.memory, reader.protected)
    return [start, end]


def _first_frame(mon, wire, reader, control):
    control.settimeout(3)
    planes = wrot._planes(reader.memory)
    with control.makefile("rwb", buffering=0) as stream:
        panel = panel_trial.VirtualPanel(stream)
        panel.reg(panel_trial.ACTIVE_HI, 1)
        if panel.reg(panel_trial.ACTIVE_HI) != 1:
            raise RuntimeError("Startup fault did not latch")
        mon.command("cont")
        for prefix in (b"PASS EL0 translation", b"PASS ARM32 SVC", b"PASS AO5 timer=13000000",
                       b"PASS RAM shelf records="):
            reader.console.expect(prefix)
        reader.line(panel_watch.FAULT.rstrip())
        if not wire.drain().endswith(panel_watch.FAULT):
            raise RuntimeError("Missing display failure")
        fault = mon.sample()
        for _ in range(3):
            time.sleep(.05)
            if not mon.command("query-status")["running"] or wrot._planes(reader.memory) != planes:
                raise RuntimeError("Reader changed display after failure")
        high._check(reader.memory, reader.protected)
        return dict(fault=fault, parked=mon.sample(), buffers_unchanged=True, frames=0)


def _observe(vm, uart, memory, folder, inputs, name, control):
    mon, wire = timer.Monitor(vm, seconds=120), warm.Wire(uart)
    overlay = mon.checkpoint("prelaunch")
    warm._firmware(folder, memory)
    initial = mon.sample()
    if initial["due"] != BUDGET[name] * 10**6 or initial["now"] or initial["expired"]:
        raise RuntimeError("Incorrect inherited budget")
    model = stock._boot_model(mon.command, 4)
    warm._select_once(memory)
    _stage(memory, inputs[0], name)
    seed = high._digest(memory, high.RAM, high.LOW_END)
    protected = high._loaded(memory, seed, *inputs)
    reader = guest.Reader(mon, wire, folder, memory, protected)
    row = dict(initial=initial, model=model)
    if name == "display":
        row.update(_first_frame(mon, wire, reader, control))
    else:
        mon.command("cont")
        reader.begin(inputs[-1])
        row["home"] = mon.sample()
    boot = None
    if name == "healthy":
        row["awake"] = _quiet(mon, reader, 17, "confirm")

        def standby(session):
            row["sleep"] = _quiet(mon, session, 35, "sleep")

        guest._confirm(mon, reader, folder, standby=standby)
        row["frames"] = reader.frames + 1
    elif name != "display":
        reader.tap(guest.CANCEL)
        reader.line(b"RETURN cancelled")
        reader.console.screen(1, name="Home")
        reader.show("home")
        reader.line(b"POWER standby key", b"z")
        reader.show("sleep", asleep=True)
        row["frames"] = reader.frames
        if name == "frozen":
            row["sleep"] = _quiet(mon, reader, 17, "sleep")
            row["stall"] = live._freeze(mon, wire, memory, None, inputs[0])
            row["parked"] = mon.sample()
        else:
            row["sleep"] = _quiet(mon, reader, 1, "sleep")
            mon.command("stop")
            if mon.checkpoint("paused") != overlay:
                raise RuntimeError("Negative control changed disk")
            row["stopped"] = mon.sample()
            warm._panel(mon.command, folder, reader.frames, "idle")
    expired = name in check.EXPIRES
    if expired:
        mon.armed = mon.expect_watchdog = True
        while not mon.resets:
            mon.event(mon.message())
        mon.command("trace-event-set-state", name="memory_region_ops_*", enable=False)
        if not mon.command("query-status")["running"]:
            raise RuntimeError("Expiry needed host resume")
    if expired or name == "healthy":
        boot = timer._boot(mon, wire, folder, overlay, memory, extended=name == "display")
    mon.finished = True
    mon.command("quit")
    if vm.wait(timeout=5) or mon.resets != int(boot is not None) or mon.watchdogs != int(expired):
        raise RuntimeError("Unexpected shutdown or reset")
    row.update(host_resets=0, guest_resets=mon.resets, watchdogs=mon.watchdogs)
    return row, boot


def _case(binary, folder, disk, inputs, name):
    extra = ("-global", f"mt8113.zero-inherited-ms={BUDGET[name]}", "-trace", "enable=arm_psci_call",
             "-trace", "enable=watchdog_perform_action")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        work = Path(tmp)
        child = msdc_trial._link(work, disk)
        control, peer = socket.socketpair()
        with control, peer, warm._machine(binary, work, child, *inputs, extra=extra, invalid_mem=True,
                                          panel_peer=peer if name == "display" else None) as vm:
            peer.close()
            row, boot = _observe(*vm, work, inputs, name, control)
        path = work / "trace"
        if not 0 < path.stat().st_size <= warm.TRACE_LIMIT:
            raise RuntimeError("Invalid trace size")
        return row, boot, path.read_bytes()


def _timeline(name, case):
    due = BUDGET[name] * 10**6
    reloads = case["reload_ns"]
    # This QEMU's gt_cntfrq_period_ns truncates at 76 ns per guest tick.
    # The preceding counter sample and the traced store can differ by 1 ms.
    minimum = 15 * 13_000_000 * (SECOND // 13_000_000) - 10**6
    expected = {"healthy": 4, "frozen": 2}.get(name, 0)
    if (len(reloads) != expected or case["register_reads"] != (2 if name == "off" else 2*expected)
            or (reloads and not 0 < reloads[0] < due)
            or any(not minimum <= b-a < 17*SECOND for a, b in zip(reloads, reloads[1:]))):
        raise RuntimeError("Missing or mistimed foreground reload")

    samples = [case["initial"]]
    if name == "display":
        if case["buffers_unchanged"] is not True or "home" in case or "sleep" in case:
            raise RuntimeError("Unexpected progress after failed first frame")
        samples.extend((case["fault"], case["parked"]))
    else:
        samples.append(case["home"])
        if reloads and case["home"]["now"] < reloads[0]:
            raise RuntimeError("First reload missing at confirmation")
        for phase in (["awake", "sleep"] if name == "healthy" else ["sleep"]):
            first, last = case[phase]
            duration = 17 if phase == "awake" else {"healthy": 35, "frozen": 17}.get(name, 1)
            count = sum(first["now"] < t <= last["now"] for t in reloads)
            if (not duration*SECOND <= last["now"]-first["now"] < (duration+2)*SECOND
                    or count != duration//15):
                raise RuntimeError("Missing quiet interval or wrong service count")
            samples.extend((first, last))
        if name == "frozen":
            stall = case["stall"]
            if (stall["samples"] != 3 or stall["counter"] is not None or stall["accepted"]
                    or not high.ENTRY <= stall["pc"] < high.BASE + (2 << 20) or stall["pc"] % 4
                    or not samples[-1]["now"] <= stall["frozen_ns"] < case["parked"]["now"]
                    or reloads[-1] >= stall["frozen_ns"]):
                raise RuntimeError("Unverified frozen reader")
            samples.append(case["parked"])
        elif name != "healthy":
            samples.append(case["stopped"])
    previous = -1
    for sample in samples:
        now = sample["now"]
        prior = [t for t in reloads if t <= now]
        deadline = prior[-1] + trace.PERIOD if prior else due
        if (not previous < now or (deadline and now >= deadline)
                or sample != dict(now=now, due=deadline, expired=0, trim_commands=0, trim_bytes=0)):
            raise RuntimeError("Sample disagrees with timer or storage trace")
        previous = now
    if name in check.BOOTS:
        reset = case["stock"]["reset_ns"]
        if name in check.EXPIRES:
            if not previous < deadline <= case["expiry_ns"] <= reset < deadline + SECOND:
                raise RuntimeError("Expected automatic reset at the last deadline")
        elif not previous < reset < deadline:
            raise RuntimeError("Expected explicit reset before expiry")


def check_result(report):
    reference = json.loads((timer.ROOT / "docs/zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
    if (report["simulation"] != "passed" or report["synthetic"] is not True
            or report["profile"] != "sim-toprgu" or report["firmware"] != "5.20.3"
            or report["hardware_ready"] is not False or report["hardware_expiry_verified"] is not False
            or report["temporary_boot"] != "unverified" or report["recovery"] != "unverified"
            or report["home_verified"] is not False or report["verified_backup_bytes"] != 0
            or report["user_area_bytes"] != stock.SIZE or report["base_unchanged"] is not True
            or set(report["cases"]) != set(BUDGET) or report["reader_sha256"] == report["fixture_sha256"]
            or any(not re.fullmatch("[0-9a-f]{64}", report[k]) for k in ("reader_sha256", "fixture_sha256"))):
        raise RuntimeError("Unexpected simulation scope")
    for name, case in report["cases"].items():
        expired = name in check.EXPIRES
        boot = name in check.BOOTS
        expected_io = dict(snapshot_setup_writes=2, guest_block_reads=0, guest_block_writes=0,
                           msdc_mmio=0, hardware_ready=False)
        if name != "display":
            expected_io["touch_transfers"] = 22 if name == "healthy" else 6
        if (case["reader_io"] != expected_io or case["initial"]["now"] != 0
                or case["model"] != dict(boot_area_bytes=4 << 20, in_memory=True)
                or case["host_resets"] != 0 or case["guest_resets"] != int(boot)
                or case["watchdogs"] != int(expired) or ("expiry_ns" in case) != expired
                or ("stock" in case) != boot or ("reads" in case) != boot
                or case["frames"] != {"healthy": 14, "display": 0}.get(name, 4)):
            raise RuntimeError("Unexpected reset, reader frames or disk activity")
        _timeline(name, case)
        if boot:
            msdc_trial._check_reads(case["reads"], False)
            if any(case["stock"]["mounted"][k] for k in ("trim_commands", "trim_bytes")):
                raise RuntimeError("Unexpected discard before mount")
            timer._check_boot(case["stock"], reference, expired, False, extended=name == "display")


def _report(cases, reader, fixture):
    report = dict(simulation="passed", synthetic=True, hardware_ready=False, hardware_expiry_verified=False,
                  temporary_boot="unverified", recovery="unverified", home_verified=False, verified_backup_bytes=0,
                  profile="sim-toprgu", firmware="5.20.3", user_area_bytes=stock.SIZE, base_unchanged=True,
                  reader_sha256=hashlib.sha256(reader).hexdigest(), fixture_sha256=hashlib.sha256(fixture).hexdigest(),
                  cases=cases)
    check_result(report)
    return report


def run(qemu):
    stock.layout.audit(stock_report=None, partition_report=None)
    binary = Path(qemu).resolve(strict=True)
    normal = cold._reader(toprgu=True)
    frozen = live._freeze_reader(normal, toprgu=True)
    cases = {}
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        disk = stock._base(folder, True)
        before = stock._digest(disk)
        for name in BUDGET:
            layout, elf, tree, _, shelf = frozen if name == "frozen" else normal
            inputs = layout, elf, tree, shelf
            cases[name] = check.validate(name, *_case(binary, folder, disk, inputs, name), tree)
        if stock._digest(disk) != before:
            raise RuntimeError("Original generated card changed")
    return _report(cases, normal[1], frozen[1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", required=True, type=Path)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
