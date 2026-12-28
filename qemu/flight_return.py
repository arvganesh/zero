"""Observe watchdog resets during the unmodified ARM32 RAM loader in Bellatrix4.

The observer takes its first memory samples on notification of a guest reset.
A timeout alone provides no evidence about where execution stopped.
"""
import argparse
import hashlib
import json
from pathlib import Path
import random
import tempfile
import time

from . import (dispatch_return as loader, flight_copy, stock_geometry as stock,
               stock_return as cold, warm_return as warm, warm_trace, watch_return as watch,
               watch_trace)

HOST_TIMEOUT = 210

# Nanoseconds on the simulator clock, not hardware timing requirements.
BUDGET = {"before": 80_000_000, "kernel": 480_000_000, "tree": 507_200_000,
          "shelf": 513_600_000, "complete": 640_000_000}


def _timing(initial, restarted, mounted, budget):
    watch._initial(initial)
    start = initial["start-ns"]
    if (any(restarted[k] != mounted[k] for k in watch.COUNTERS if k != "now-ns")
            or restarted["pending"] is not False or mounted["pending"] is not False
            or mounted["arms"] != 1 or mounted["resets"] != 2 or mounted["start-ns"] != start
            or mounted["acks"] != 0 or mounted["expirations"] != 1
            or not start + budget <= mounted["decision-ns"] <= mounted["reset-ns"]
            <= restarted["now-ns"] < mounted["now-ns"]):
        raise RuntimeError("Unexpected watchdog decision or restart")
    return dict(budget_ns=budget, decision_ns=mounted["decision-ns"] - start,
                reset_ns=mounted["reset-ns"] - start, stock_ns=mounted["now-ns"] - mounted["reset-ns"],
                armed_after_reset=mounted["pending"], expirations=mounted["expirations"],
                arms=mounted["arms"], accepted=mounted["acks"])


def _observe(vm, uart, memory, folder, dispatch, nonce, budget, timeout, *, boot_mib=8):
    mon = watch.Monitor(vm, seconds=30)
    wire = warm.Wire(uart)
    overlay = mon.checkpoint("prelaunch")
    geometry = stock._boot_model(mon.command, boot_mib) if boot_mib == 4 else None
    initial = mon.counters()
    watch._initial(initial)
    warm._firmware(folder, memory)
    dispatch.verify(memory, before=True)
    if memory[watch.SLOT:watch.SLOT+32] != watch._words(nonce):
        raise RuntimeError("Missing launch request")
    warm._select_once(memory, dispatch=True)
    mon.armed = mon.expect_watchdog = True
    mon.command("cont")
    while not mon.resets:
        mon.event(mon.message())
    # The CPUs have already reset and may be running stock firmware. Capture
    # the destinations immediately and reject any conflicting evidence.
    samples = tuple(loader._span(memory, base, size) for base, _, size in dispatch.windows)
    untouched = memory[watch.SLOT:watch.SLOT+32] == watch._words(nonce)
    dispatch._guard(memory, b"")
    mon.command("trace-event-set-state", name="memory_region_ops_*", enable=False)
    restarted = mon.counters()
    if (not untouched or not mon.command("query-status")["running"]
            or mon.watchdogs != 1 or mon.resets != 1):
        raise RuntimeError("Unexpected loader completion or reset sequence")
    copied = flight_copy.observe(dispatch.windows, samples)
    start = time.monotonic()
    mon.deadline = start + timeout
    try:
        data = warm._wait_stock(mon, wire, folder, overlay)
    except RuntimeError as exc:
        # Only aggregate milestones, never include raw private serial output.
        exc.add_note(f"Copy evidence {copied}, stock progress {milestones(wire.data)}")
        mon.deadline = time.monotonic() + 2
        try:
            elapsed_ns = mon.field("now-ns") - restarted["reset-ns"]
            exc.add_note(f"Virtual time since reset {elapsed_ns} ns")
        except (OSError, RuntimeError, ValueError):
            exc.add_note("Virtual time unavailable")
        raise
    elapsed = round((time.monotonic() - start) * 1000)
    serial = watch._serial("stalled", b"", data, boot_mib=boot_mib)
    timing = _timing(initial, restarted, mon.counters(), budget)
    mon.finished = True
    mon.command("quit")
    if vm.wait(timeout=5) or mon.resets != 1 or mon.watchdogs != 1:
        raise RuntimeError("Unexpected exit or repeated reset")
    row = dict(timer=timing, copied=copied, host_wait_ms=elapsed, guest_resets=mon.resets,
               watchdog_events=mon.watchdogs, completion_record_empty=True, input_unchanged=True,
               request_unanswered=untouched, stock=serial, mmc_before_init=stock._init_position(data))
    if geometry is not None:
        row["boot_model"] = geometry
    return row


def milestones(data):
    return [name for name, marker in (("uboot", b"U-Boot 2019.04-"),
            ("announcement", b"Starting kernel ..."), ("linux", b"Linux version "),
            ("partitions", b"mmcblk0: p1 p2 p3 p4 p5 p6 p7 p8 p9 p10"), ("init", b"Run /init"),
            ("user", stock.LOOP), ("system", stock.MOUNT)) if marker in data]


def _case(qemu, inputs, dispatch, budget, *, shift=4, timeout=HOST_TIMEOUT, boot_mib=8):
    nonce = random.randrange(2, watch.MASK)
    options = ("-trace", "enable=arm_psci_call", "-trace", "enable=watchdog_perform_action",
               "-global", f"zero-boot-watch.timeout-ns={budget}",
               "-global", f"zero-boot-watch.nonce={nonce}", "-action", "watchdog=reset")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        with warm._machine(qemu, folder, disk, *inputs[:3], inputs[-1], extra=options,
                           dispatch=dispatch, clock_shift=shift) as vm:
            result = _observe(*vm, folder, dispatch, nonce, budget, timeout, boot_mib=boot_mib)
        trace = folder / "trace"
        if not 0 < trace.stat().st_size <= warm_trace.TRACE_LIMIT:
            raise RuntimeError("Missing or oversized trace")
        io, boot = watch_trace.validate(trace.read_bytes(), 0)
        if identity != cold._identity(disk) or digest != stock._digest(disk):
            raise RuntimeError("Modified stock disk base")
        result["stock"].update(boot, base_unchanged=True)
    return dict(**result, io=io, clock_shift=shift,
                loader_sha256=hashlib.sha256(dispatch.code).hexdigest())


def _inputs():
    stock.layout.audit(stock_report=None, partition_report=None)
    inputs = cold._reader(boot_watch=True)
    raw = loader.image.pack(inputs)
    code = loader._loader(raw[:512])
    return inputs, loader.Dispatch(inputs, raw, code, "ready")


def _stock_control(qemu):
    """Run identical stock geometry under the slow instruction clock with no Zero."""
    stock.layout.audit(stock_report=None, partition_report=None)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        row = stock._start_stock(qemu, folder, disk, True, digest, counted_control=True)
        if cold._identity(disk) != identity:
            raise RuntimeError("Stock control disk replaced")
        return row


def _progress(copied, phase, lengths):
    fields = ("kernel", "tree", "shelf")
    if set(copied) != {*fields, "phase"} or copied["phase"] != phase:
        raise RuntimeError("Timer did not interrupt the intended phase")
    index = {"before": -1, "kernel": 0, "tree": 1, "shelf": 2, "complete": 3}[phase]
    for slot, (name, length) in enumerate(zip(fields, lengths, strict=True)):
        bounds = copied[name]
        if (type(bounds) is not list or len(bounds) != 2
                or any(type(k) is not int or k < 0 or k > length or k % 4 for k in bounds)):
            raise RuntimeError("Invalid aligned copy interval")
        low, high = bounds
        if ((slot < index and bounds != [length, length]) or (slot > index and bounds != [0, 0])
                or (slot == index and not 0 < low <= high < length)):
            raise RuntimeError("Wrong payload order or uncertain boundary")


def check_result(report, reference, previous):
    controls = report["control"]
    if (report["simulation"] != "passed" or report["hardware_ready"] is not False
            or report["synthetic"] is not True or report["host_selected"] is not True
            or report["host_resets"] != 0 or report["verified_backup_bytes"] != 0
            or report["recovery"] != "unverified" or report["temporary_boot"] != "unverified"
            or report["physical_watchdog_verified"] is not False or report["physical_power_loss_verified"] is not False
            or report["user_area_bytes"] != stock.SIZE or report["firmware"] != "5.20.3"
            or report["reader_sha256"] != previous["reader_sha256"] or report["profile"] != "sim-boot-watch"
            or report["host_timeout_ms"] != HOST_TIMEOUT * 1000 or set(report["cases"]) != {"slow", *BUDGET}):
        raise RuntimeError("Unexpected interruption trial scope")
    if (type(controls["mmc_before_init"]) is not int or controls["mmc_before_init"] not in range(5)
            or controls["stock"] != reference or controls["clock_shift"] != 0
            or not 0 < controls["host_wait_ms"] <= report["host_timeout_ms"]
            or reference["partitions"] != 10 or reference["user_store"] != "mounted"
            or not reference["base_unchanged"] or not reference["dm0_mounted"]
            or not reference["stock_arm32_entry"] or reference["overlay_write_partitions"] != [10]):
        raise RuntimeError("Incomplete stock-only control")
    for case, row in report["cases"].items():
        _check_case(case, row, reference, previous)


def _check_case(case, row, reference, previous):
    lengths = tuple(previous[k + "_bytes"] for k in ("kernel", "tree", "shelf"))
    slow = case == "slow"
    _progress(row["copied"], "kernel" if slow else case, lengths)
    timer, io = row["timer"], row["io"]
    expected = 30_000_000 if slow else BUDGET[case]
    if (row["clock_shift"] != (0 if slow else 4) or row["stock"] != reference
            or type(row["mmc_before_init"]) is not int or row["mmc_before_init"] not in range(5)
            or row["loader_sha256"] != previous["cases"]["ready"]["loader_sha256"]
            or row["guest_resets"] != 1 or row["watchdog_events"] != 1
            or row["completion_record_empty"] is not True or row["input_unchanged"] is not True
            or row["request_unanswered"] is not True or not 0 < row["host_wait_ms"] <= HOST_TIMEOUT * 1000
            or timer["budget_ns"] != expected or timer["armed_after_reset"] is not False
            or timer["accepted"] or timer["expirations"] != 1 or timer["arms"] != 1
            or not expected <= timer["decision_ns"] <= timer["reset_ns"] or timer["stock_ns"] <= 0
            or io["hardware_ready"] is not False or io["snapshot_setup_writes"] != 2
            or io["guest_block_reads"] or io["guest_block_writes"] or io["msdc_mmio"]):
        raise RuntimeError("Wrong loader, I/O, return or reset evidence in " + case)


def _report(inputs, control, cases):
    result = dict(simulation="passed", hardware_ready=False, synthetic=True, host_selected=True,
                  host_resets=0, verified_backup_bytes=0, recovery="unverified", temporary_boot="unverified",
                  physical_watchdog_verified=False, physical_power_loss_verified=False,
                  user_area_bytes=stock.SIZE, firmware="5.20.3", profile="sim-boot-watch",
                  reader_sha256=hashlib.sha256(inputs[1]).hexdigest(), host_timeout_ms=HOST_TIMEOUT * 1000,
                  control=control, cases=cases)
    docs = Path(__file__).resolve().parents[1] / "docs"
    reference = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
    previous = json.loads((docs / "dispatch-return.json").read_bytes())
    check_result(result, reference, previous)
    return result


def run(qemu):
    qemu = Path(qemu).resolve(strict=True)
    inputs, dispatch = _inputs()
    control = _stock_control(qemu)
    cases = {}
    for name, budget in {"slow": 30_000_000, **BUDGET}.items():
        try:
            row = _case(qemu, inputs, dispatch, budget, shift=0 if name == "slow" else 4, timeout=HOST_TIMEOUT)
            if row["copied"]["phase"] != ("kernel" if name == "slow" else name):
                raise RuntimeError(f"Measured copy progress {row['copied']}")
            cases[name] = row
        except Exception as error:
            error.add_note("Timer interruption trial " + name)
            raise
    return _report(inputs, control, cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
