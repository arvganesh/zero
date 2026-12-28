"""Rehearse autonomous startup timeout on a virtual Bellatrix4 board only.

A simulated deadline, independent of the reader, is armed on first reset.
No physical watchdog, user storage, uploaded firmware or USB device.
"""
import argparse
import hashlib
import json
from pathlib import Path
import random
import re
import struct
import tempfile
import time

from . import (guest_return as guest, guest_trace, handoff_trial, high_trial as high,
               stock_geometry as stock, stock_return as cold, warm_return as warm,
               warm_trace, watch_trace)

PATH = "/machine/zero-watch"
SLOT = 0x46400200 - high.RAM
REQUEST, READY, MASK = 0x5152455a, 0x5944525a, 0xffffffff
WFI = struct.pack("<I", 0xe320f003)
BUDGET_MS = dict(stalled=1000, waiting=1000, refused=1000, missing=4000, stale=4000,
                 ready=4000, early=10000)
SILENT = ("stalled", "waiting", "refused")
EXPIRE = (*SILENT, "missing", "stale")
COUNTERS = ("resets", "arms", "acks", "expirations", "start-ns", "reset-ns", "decision-ns", "now-ns")


def _words(nonce, reply=False):
    if not 0 < nonce < MASK:
        raise ValueError("Invalid test sequence number")
    response = (nonce, nonce ^ MASK, READY ^ MASK, READY) if reply else (0, 0, 0, 0)
    return struct.pack("<8I", REQUEST, REQUEST ^ MASK, nonce, nonce ^ MASK, *response)


def _fixture(inputs, case):
    layout, image, tree, iomem, shelf = inputs
    if case not in BUDGET_MS:
        raise ValueError("Unknown watch case")
    if case in ("refused", "stalled"):
        image, tree = cold._variant(case, layout, image, tree, iomem, len(shelf), boot_watch=True)
    elif case == "waiting":
        seg = layout["segments"][0]
        pos = seg["offset"]
        if (seg["start"] != high.ENTRY or seg["file_size"] < 12 or pos < 0 or pos + 12 > len(image)):
            raise ValueError("Invalid WFI fixture")
        # WFI stalls with PC at +4. If it ever returns, execute one NOP
        # and loop at +8 so a busy loop cannot look like a waiting CPU.
        image = image[:pos] + WFI + struct.pack("<I", 0xe320f000) + cold.ENTRY_SPIN + image[pos+12:]
    return layout, image, tree, shelf


class Monitor(guest.Monitor):
    watchdogs = 0
    expect_watchdog = False

    def event(self, answer):
        event = answer.get("event")
        if event == "WATCHDOG":
            if (not self.armed or not self.expect_watchdog or self.watchdogs or self.resets
                    or answer.get("data") != {"action": "reset"}):
                raise RuntimeError("Unexpected watchdog event")
            self.watchdogs += 1
        else:
            if event == "RESET" and self.watchdogs != int(self.expect_watchdog):
                raise RuntimeError("Watchdog and reset out of order")
            super().event(answer)

    def field(self, key):
        return self.command("qom-get", path=PATH, property=key)

    def counters(self):
        state = {key: self.field(key) for key in COUNTERS}
        state["pending"] = self.field("pending")
        if any(type(state[k]) is not int or state[k] < 0 for k in COUNTERS):
            raise RuntimeError("Invalid model timer fields")
        return state


def _initial(state):
    if (state["pending"] is not True or state["arms"] != 1 or state["resets"] != 1
            or state["acks"] or state["expirations"] or state["decision-ns"]
            or state["reset-ns"] != state["start-ns"] or state["now-ns"] != state["start-ns"]):
        raise RuntimeError("Expected one pending deadline at initial reset")


def _lifecycle(case, initial, restarted, mounted):
    _initial(initial)
    budget = BUDGET_MS[case] * 1_000_000
    start = initial["start-ns"]
    expired, accepted = case in EXPIRE, case == "ready"
    if (any(restarted[k] != mounted[k] for k in COUNTERS if k != "now-ns")
            or mounted["pending"] is not False or restarted["pending"] is not False
            or mounted["arms"] != 1 or mounted["resets"] != 2 or mounted["start-ns"] != start
            or mounted["acks"] != int(accepted) or mounted["expirations"] != int(expired)
            or not start < mounted["reset-ns"] <= restarted["now-ns"] <= mounted["now-ns"]):
        raise RuntimeError("Timer rearmed or inconsistent reset counters")
    decision, reset = mounted["decision-ns"], mounted["reset-ns"]
    if case == "early":
        if decision or reset >= start + budget:
            raise RuntimeError("Manual return missed the pending deadline")
    elif not start + budget <= decision <= reset:
        raise RuntimeError("Early or missing timeout decision")
    return dict(budget_ms=BUDGET_MS[case], arms=mounted["arms"], pending_after_reset=False,
                expirations=mounted["expirations"], accepted=mounted["acks"],
                decision_elapsed_ns=decision - start if decision else None,
                reset_elapsed_ns=reset - start, stock_observed_ns=mounted["now-ns"] - reset)


def _observe_stop(mon, case):
    expected = high.ENTRY + (4 if case == "waiting" else 0)
    pattern = re.compile(rf"\bR15={expected:08x}\b")
    while True:
        regs = mon.regs()
        if case == "refused":
            if f"r12={handoff_trial.ZERR:08x}" in regs.lower():
                break
        elif pattern.search(regs):
            break
        time.sleep(.005)
    for _ in range(3):
        time.sleep(.035)
        regs = mon.regs()
        if not mon.command("query-status")["running"]:
            raise RuntimeError("CPU stopped before expiry")
        if case == "refused":
            handoff_trial.verify_stop(regs, 7, high=True)
        elif not pattern.search(regs):
            raise RuntimeError("Wrong initial PC")
    return dict(samples=3, **(dict(rejection=7) if case == "refused" else dict(pc=expected)))


def _serial(case, before, data, *, boot_mib=8):
    if case == "ready":
        return guest._serial(data, boot_mib=boot_mib)
    if case == "early":
        before += guest.CONFIRMED
    if (not data.startswith(before) or b"U-Boot" in before
            or (case in SILENT and before) or (case not in SILENT and
            (before.count(b"PASS ARM32") != 1 or before.count(b"RETURN confirm\n") != 1))):
        raise RuntimeError("Invalid pre-reset output")
    linux = data[len(before):]
    if (any(key in linux for key in (b"RETURN ", b"PASS ARM32", b"ROOM ", b"DONE micro"))
            or linux.count(stock.LOOP) != 1 or linux.count(stock.MOUNT) != 1):
        raise RuntimeError("Invalid stock output after timeout")
    return stock._serial(linux, True, boot_mib=boot_mib)


def _watch(vm, uart, folder, memory, layout, image, tree, shelf, case, nonce):
    mon = Monitor(vm, seconds=40)
    wire = warm.Wire(uart)
    overlay = mon.checkpoint("prelaunch")
    initial = mon.counters()
    _initial(initial)
    if memory[SLOT:SLOT+32] != _words(nonce):
        raise RuntimeError("Missing first-boot mailbox")
    warm._firmware(folder, memory)
    warm._select_once(memory)
    if case == "stale":
        # A fully consistent but previous request. Only the shared test
        # memory changes, while the CPU is still stopped at its reset PC.
        memory[SLOT:SLOT+32] = _words(nonce - 1)
    seed = high._digest(memory, high.RAM, high.LOW_END)
    protected = high._loaded(memory, seed, layout, image, tree, shelf)
    reader = guest.Reader(mon, wire, folder, memory, protected)
    writable = high._digest(memory, 0x46200000, 0x46300000)
    mon.command("cont")
    if case in SILENT:
        state = _observe_stop(mon, case)
        if high._digest(memory, 0x46200000, 0x46300000) != writable:
            raise RuntimeError("Early stop modified writable data")
        high._check(memory, protected)
    else:
        reader.begin(shelf)
        state = dict(home=True, confirmation_visible=True)
    expected = _words(nonce - int(case == "stale"), case not in (*SILENT, "missing"))
    if memory[SLOT:SLOT+32] != expected or not mon.field("pending"):
        raise RuntimeError("Wrong mailbox or expired budget before observation")
    return _return(vm, mon, wire, folder, overlay, reader, case, initial, state)


def _return(vm, mon, wire, folder, overlay, reader, case, initial, state, *, boot_mib=8):
    """Require one reset and observe the original stock disk in the same VM."""
    before = wire.drain()
    if case == "ready":
        while not mon.field("acks"):
            time.sleep(.025)
        if mon.field("pending") or mon.field("expirations"):
            raise RuntimeError("Healthy boot did not retire the timer")
        reader.exercise()
    mon.expect_watchdog = case in EXPIRE
    mon.armed = True
    if not mon.expect_watchdog:
        reader.tap(guest.RESTART)
    mon.deadline = time.monotonic() + 15
    while not mon.resets:
        mon.event(mon.message())
    mon.command("trace-event-set-state", name="memory_region_ops_*", enable=False)
    if not mon.command("query-status")["running"]:
        raise RuntimeError("Unexpected stop after simulated reset")
    restarted = mon.counters()
    mon.deadline = time.monotonic() + 60
    data = warm._wait_stock(mon, wire, folder, overlay)
    serial = _serial(case, before, data, boot_mib=boot_mib)
    counters = _lifecycle(case, initial, restarted, mon.counters())
    mon.finished = True
    mon.command("quit")
    if vm.wait(timeout=5) or mon.resets != 1 or mon.watchdogs != int(mon.expect_watchdog):
        raise RuntimeError("Unexpected exit or reset event count")
    return dict(timer=counters, guest_resets=mon.resets, watchdog_events=mon.watchdogs,
                frames=reader.frames + int(not mon.expect_watchdog), observed=state, stock=serial)


def _trial(qemu, folder, disk, case, inputs):
    nonce = random.randrange(2, MASK)
    layout, image, tree, shelf = _fixture(inputs, case)
    options = ("-trace", "enable=arm_psci_call", "-trace", "enable=watchdog_perform_action",
               "-global", f"zero-boot-watch.timeout-ns={BUDGET_MS[case] * 1_000_000}",
               "-global", f"zero-boot-watch.nonce={nonce}", "-action", "watchdog=reset")
    with warm._machine(qemu, folder, disk, layout, image, tree, shelf, extra=options) as vm:
        result = _watch(*vm[:2], folder, vm[2], layout, image, tree, shelf, case, nonce)
    trace = folder / "trace"
    if not 0 < trace.stat().st_size <= warm_trace.TRACE_LIMIT:
        raise RuntimeError("Missing or oversized timer trace")
    validate = watch_trace.validate if case in EXPIRE else guest_trace.validate
    io, boot = validate(trace.read_bytes(), result["frames"])
    result["stock"].update(boot)
    return dict(**result, io=io, trial_sha256=hashlib.sha256(image).hexdigest())


def _case(qemu, case, inputs):
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        result = _trial(qemu, folder, disk, case, inputs)
        if identity != cold._identity(disk) or digest != stock._digest(disk):
            raise RuntimeError("Base disk changed during watchdog rehearsal")
        result["stock"]["base_unchanged"] = True
        return result


def run(qemu):
    stock.layout.audit(stock_report=None, partition_report=None)
    qemu = Path(qemu).resolve(strict=True)
    normal = cold._reader(guest_return=True)
    watched = cold._reader(boot_watch=True)
    if normal[2:] != watched[2:] or normal[1] == watched[1]:
        raise RuntimeError("Watchdog controls require the same books, tree and distinct builds")
    cases = {}
    for case in BUDGET_MS:
        cases[case] = _case(qemu, case, normal if case == "missing" else watched)
    result = dict(simulation="passed", synthetic=True, hardware_ready=False,
                  temporary_boot="unverified", recovery="unverified", verified_backup_bytes=0,
                  automatic_hardware_fallback_verified=False, firmware="5.20.3",
                  user_area_bytes=stock.SIZE, profile="sim-boot-watch", host_resets=0,
                  reader_sha256=hashlib.sha256(watched[1]).hexdigest(),
                  control_sha256=hashlib.sha256(normal[1]).hexdigest(),
                  timer="one-shot QEMU virtual clock", cases=cases)
    check_result(result)
    return result


def check_result(report, reference=None):
    if (report["simulation"] != "passed" or report["synthetic"] is not True
            or report["hardware_ready"] is not False or report["verified_backup_bytes"] != 0
            or report["automatic_hardware_fallback_verified"] is not False
            or report["temporary_boot"] != "unverified" or report["recovery"] != "unverified"
            or report["host_resets"] != 0 or report["user_area_bytes"] != stock.SIZE
            or report["firmware"] != "5.20.3" or report["profile"] != "sim-boot-watch"
            or set(report["cases"]) != set(BUDGET_MS)):
        raise RuntimeError("Invalid simulation scope")
    cases = report["cases"]
    reference = cases["ready"]["stock"] if reference is None else reference
    if (not reference["dm0_mounted"] or not reference["init_started"] or reference["partitions"] != 10
            or reference["user_store"] != "mounted" or reference["overlay_write_partitions"] != [10]
            or not reference["base_unchanged"] or not reference["stock_arm32_entry"]
            or reference["kernel_read_bytes"] != stock.INPUTS["boot.img"][0]
            or not reference["p8_read_after_entry"] or not reference["p10_header_read"]):
        raise RuntimeError("Incomplete recovery in the simulator")
    normal, watch = report["control_sha256"], report["reader_sha256"]
    builds = {normal, watch, cases["stalled"]["trial_sha256"], cases["waiting"]["trial_sha256"]}
    if len(builds) != 4 or any(not re.fullmatch("[a-f0-9]{64}", digest) for digest in builds):
        raise RuntimeError("Unexpected build identities")
    for case, item in cases.items():
        io, timer, observed = item["io"], item["timer"], item["observed"]
        elapsed, reset = timer["decision_elapsed_ns"], timer["reset_elapsed_ns"]
        budget = BUDGET_MS[case] * 1_000_000
        expires = int(case in EXPIRE)
        frames = 0 if case in SILENT else {"early": 3, "ready": 14}.get(case, 2)
        if (item["stock"] != reference or item["guest_resets"] != 1
                or item["watchdog_events"] != expires or item["frames"] != frames
                or io["snapshot_setup_writes"] != 2 or io["guest_block_reads"] or io["guest_block_writes"]
                or io["msdc_mmio"] or io["hardware_ready"] is not False
                or timer["arms"] != 1 or timer["pending_after_reset"] is not False
                or timer["expirations"] != expires or timer["accepted"] != int(case == "ready")
                or timer["budget_ms"] != BUDGET_MS[case] or timer["stock_observed_ns"] <= 0):
            raise RuntimeError("Unexpected timer, storage or boot state")
        if case == "early":
            if elapsed is not None or not 0 < reset < budget:
                raise RuntimeError("Missing manual reset before expiry")
        elif type(elapsed) is not int or not budget <= elapsed <= reset:
            raise RuntimeError("Invalid decision time")
        if case not in ("stalled", "waiting") and item["trial_sha256"] != (normal if case == "missing" else watch):
            raise RuntimeError("Unexpected reader build")
        if case in SILENT:
            expected = ({"rejection": 7} if case == "refused" else
                        {"pc": high.ENTRY + (4 if case == "waiting" else 0)})
            if observed != dict(samples=3, **expected) or "touch_transfers" in io:
                raise RuntimeError("Missing positive stall evidence")
        elif io["touch_transfers"] <= 2 or not observed["home"] or not observed["confirmation_visible"]:
            raise RuntimeError("No live reader before reset")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
