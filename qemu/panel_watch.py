"""Automatic QEMU return to archived Linux after a rejected startup or wake scan."""
import argparse
import hashlib
import json
from pathlib import Path
import random
import re
import socket
import tempfile
import time

from . import (guest_return as guest, guest_trace, idle_card, high_trial as high, live_return as live, panel_trial,
               stock_geometry as stock, stock_return as cold, warm_return as warm, warm_trace,
               watch_return as watch, watch_trace, wrot_trial as wrot)

FAULT = b"ERROR display unconfirmed\n"
FRAMES = 7


def _serial(before, data, *, startup=False):
    if startup:
        if (not data.startswith(before + FAULT) or data.count(FAULT) != 1
                or before.count(b"PASS AO5 timer=13000000") != 1
                or not before.startswith(b"PASS EL0") or before.count(b"PASS ARM32 SVC") != 1
                or before.count(b"PASS RAM shelf records=") != 1
                or any(s in data for s in (b"ROOM ", b"RETURN ", b"INKSAVE1 ", b"POWER resumed", b"DONE micro"))
                or any(s in before for s in (b"U-Boot", b"Linux version", b"ERROR"))):
            raise RuntimeError("Unexpected output around first-frame failure")
        linux = data[len(before) + len(FAULT):]
        if b"PASS ARM32" in linux or b"PASS EL0" in linux:
            raise RuntimeError("Repeated Zero launch during stock startup")
        return stock._serial(linux, True, boot_mib=4)
    if (not before.endswith(b"POWER standby cover\n") or not data.startswith(before + FAULT)
            or data.count(FAULT) != 1 or any(s in data for s in
                (b"POWER resumed", b"RETURN confirmed", b"DONE micro", b"INKSAVE1 "))):
        raise RuntimeError("Unexpected output around failed wake")
    # Check the same full reader and Linux milestones as the standby freeze
    # control, allowing exactly one intervening display failure.
    return live._serial(before, before + data[len(before) + len(FAULT):], "standby", boot_mib=4)


def _startup_io(setup, zero):
    lines = setup.splitlines(keepends=True)
    if len(lines) != 4:
        raise RuntimeError("Expected two setup and two panel events")
    for row, op in zip(lines[2:], (b"write", b"read"), strict=True):
        m = wrot.ACCESS.fullmatch(row[:-1])
        if (not m or m[1] != op or m[2] != b"-1" or int(m[3], 16) != panel_trial.ACTIVE_HI
                or int(m[4], 16) != 1 or m[5] != b"4"):
            raise RuntimeError("Unexpected initial panel fixture")
    prefix = b"".join(lines[:2])
    io = idle_card.validate(prefix + zero)
    reads = []
    for row in zero.splitlines():
        m = wrot.ACCESS.fullmatch(row)
        if not m or m[2] != b"0":
            raise RuntimeError("Unexpected pre-Home event")
        addr = int(m[3], 16)
        if 0x14000000 <= addr < 0x14010000 or 0x15000000 <= addr < 0x15010000:
            if m[1] != b"read" or m[5] != b"4":
                raise RuntimeError("Guest wrote the panel before admission")
            reads.append((addr, int(m[4], 16)))
    # The virtual LUT timer completes before the first scan. It clears
    # the active bit and latches both frame end and release of LUT 32.
    if reads != [(0x1400a004, 0), (0x14004008, 2), (0x14004d58, 0),
                 (0x14004d5c, 1), (0x14004d04, 0), (0x14004d08, 0)]:
        raise RuntimeError(f"Unexpected startup display status: {reads[:10]}")
    return prefix, io


def _trace(data, *, startup=False):
    if startup:
        # QTest marks a high LUT bank busy before the first instruction.
        if (len(data) > warm_trace.TRACE_LIMIT or not data.endswith(warm_trace.STOP)
                or data.count(warm_trace.START) != 1 or data.count(warm_trace.STOP) != 1
                or data.count(watch_trace.EXPIRED) != 1):
            raise RuntimeError("Incomplete first-frame trace")
        setup, run = data.split(warm_trace.START, 1)
        zero, linux = run[:-len(warm_trace.STOP)].split(watch_trace.EXPIRED)
        prefix, io = _startup_io(setup, zero)
        return io, stock._io(prefix + guest_trace._stock(linux), True)
    io, linux = watch_trace.validate(data, FRAMES)
    raw = data.split(warm_trace.START, 1)[1].split(watch_trace.EXPIRED, 1)[0]
    wrot.check_order(raw, FRAMES, replay=True)
    return io, linux


def _observe(vm, uart, memory, folder, inputs, nonce, control, startup):
    layout, image, tree, _, shelf = inputs
    mon = watch.Monitor(vm, seconds=40)
    wire = warm.Wire(uart)
    overlay = mon.checkpoint("prelaunch")
    geometry = stock._boot_model(mon.command, 4)
    start = live._counters(mon)
    watch._initial(start)
    if (start["pulses"] or start["last"]
            or memory[watch.SLOT:live.PULSE+16] != watch._words(nonce) + bytes(16)):
        raise RuntimeError("Bad initial monitoring request")
    warm._firmware(folder, memory)
    warm._select_once(memory)
    protected = high._loaded(memory, high._digest(memory, high.RAM, high.LOW_END),
                             layout, image, tree, shelf)
    reader = guest.Reader(mon, wire, folder, memory, protected)
    control.settimeout(3)
    with control.makefile("rwb", buffering=0) as stream:
        panel = panel_trial.VirtualPanel(stream)
        if startup:
            accepted = 0
            planes = wrot._planes(memory)
            panel.reg(panel_trial.ACTIVE_HI, 1)
            if panel.reg(panel_trial.ACTIVE_HI) != 1:
                raise RuntimeError("Startup fault did not latch")
            mon.command("cont")
            for prefix in (b"PASS EL0 translation", b"PASS ARM32 SVC", b"PASS AO5 timer=13000000",
                           b"PASS RAM shelf records="):
                reader.console.expect(prefix)
            before = bytes(wire.data[:len(wire.data) - len(reader.console.pending)])
        else:
            mon.command("cont")
            reader.begin(shelf)
            live._book(reader)
            reader.line(b"POWER standby cover", b"{")
            reader.show("standby", asleep=True)
            live._wait(mon, mon.field("pulses") + 3)
            accepted = mon.field("pulses")
            if (memory[watch.SLOT:live.PULSE] != watch._words(nonce, True) or reader.frames != FRAMES
                    or panel.reg(wrot.STATUS) != 0 or not live._pulse(memory, nonce)):
                raise RuntimeError("Unconfirmed standby or watchdog")
            planes = wrot._planes(memory)
            if planes[0] != planes[1] or planes[0] == live._pixels(memory):
                raise RuntimeError("Expected standby and distinct pending wake page")
            panel.reg(wrot.TRIGGER, 1)
            panel.reg(wrot.TRIGGER, 0)
            if panel.reg(wrot.STATUS) != 1 or wrot._planes(memory) != planes:
                raise RuntimeError("Missing stale writeback")
            before = wire.drain()
        mon.armed = mon.expect_watchdog = True
        reader.line(FAULT.rstrip(), b"" if startup else b"}")
        if wire.drain() != before + FAULT:
            raise RuntimeError("Unexpected display fault output")
        if startup and memory[watch.SLOT:live.PULSE+16] != watch._words(nonce) + bytes(16):
            raise RuntimeError("Boot acknowledged before first frame")
        pulse = bytes(memory[watch.SLOT:live.PULSE+16])
        fault_ns = mon.field("now-ns")
        for _ in range(3):
            time.sleep(.05)
            if (not mon.command("query-status")["running"] or memory[watch.SLOT:live.PULSE+16] != pulse
                    or wrot._planes(memory) != planes or not mon.field("pending")):
                raise RuntimeError("Reader advanced after the fault")
        high._check(memory, protected)
        mon.deadline = time.monotonic() + 15
        while not mon.resets:
            mon.event(mon.message())
        mon.command("trace-event-set-state", name="memory_region_ops_*", enable=False)
        restarted = live._counters(mon)
        if not mon.command("query-status")["running"]:
            raise RuntimeError("Unexpected host pause during recovery")
        mon.deadline = time.monotonic() + 60
        data = warm._wait_stock(mon, wire, folder, overlay)
        mounted = live._counters(mon)
        serial = _serial(before, data, startup=startup)
        if (any(mounted[k] != restarted[k] for k in mounted if k != "now-ns")
                or mounted["resets"] != 2 or mounted["start-ns"] != start["start-ns"]
                or not mounted["now-ns"] >= restarted["now-ns"] >= restarted["reset-ns"]):
            raise RuntimeError("Unexpected timer activity during Linux startup")
        mon.finished = True
        mon.command("quit")
        if vm.wait(timeout=5) or mon.resets != 1 or mon.watchdogs != 1:
            raise RuntimeError("Wrong restart source or count")
    timer = dict(arms=mounted["arms"], acknowledgments=mounted["acks"], pulses=mounted["pulses"],
                 expirations=mounted["expirations"], pending_after_reset=mounted["pending"],
                 startup_ns=mounted["decision-ns"], last_check_ns=mounted["last"],
                 fault_ns=fault_ns, pulses_before_fault=accepted, reset_ns=mounted["reset-ns"],
                 stock_observed_ns=mounted["now-ns"] - mounted["reset-ns"])
    return dict(timer=timer, boot_model=geometry, linux_boot_areas=serial.pop("linux_boot_areas"),
                phase="startup" if startup else "wake", guest_resets=mon.resets, watchdog_events=mon.watchdogs, stock=serial,
                confirmed_frames=reader.frames, buffers_unchanged=True, wake_confirmed=False)


def _fault(qemu, inputs, startup):
    layout, reader, tree, _, shelf = inputs
    nonce = random.randrange(2, watch.MASK)
    options = ("-trace", "enable=arm_psci_call", "-trace", "enable=watchdog_perform_action",
               "-global", f"zero-boot-watch.timeout-ns={live.FIRST}", "-global",
               f"zero-boot-watch.interval-ns={live.INTERVAL}", "-global", f"zero-boot-watch.nonce={nonce}",
               "-action", "watchdog=reset")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        control, peer = socket.socketpair()
        with control, peer, warm._machine(qemu, folder, disk, layout, reader, tree, shelf,
                                          extra=options, panel_peer=peer) as vm:
            peer.close()
            result = _observe(*vm, folder, inputs, nonce, control, startup)
        trace = folder / "trace"
        if not 0 < trace.stat().st_size <= warm_trace.TRACE_LIMIT:
            raise RuntimeError("Unexpected trace size")
        io, boot = _trace(trace.read_bytes(), startup=startup)
        if identity != cold._identity(disk) or digest != stock._digest(disk):
            raise RuntimeError("Virtual base changed during fault")
        result["stock"].update(boot, base_unchanged=True)
    result["io"] = io
    return result


def run(qemu, *, startup=False, healthy=False):
    if startup and healthy:
        raise ValueError("Conflicting trial modes")
    qemu = Path(qemu).resolve(strict=True)
    stock.layout.audit(stock_report=None, partition_report=None)
    inputs = cold._reader(live_watch=True)
    if healthy:
        result = live._case(qemu, "healthy", inputs, boot_mib=4)
        result.update(phase="healthy", confirmed_frames=result.pop("frames"),
                      wake_confirmed=result["observed"]["wake_same_frame"])
        if result.pop("trial_sha256") != hashlib.sha256(inputs[1]).hexdigest():
            raise RuntimeError("Inconsistent reader identity")
    else:
        result = _fault(qemu, inputs, startup)
    report = dict(result, simulation="passed", profile="sim-live-watch", synthetic=True,
                  hardware_ready=False, recovery="unverified", temporary_boot="unverified",
                  verified_backup_bytes=0, physical_fallback_verified=False, host_resets=0,
                  reader_sha256=hashlib.sha256(inputs[1]).hexdigest(), firmware="5.20.3")
    reference = Path(__file__).resolve().parents[1] / "docs/zero-readiness.json"
    check_result(report, json.loads(reference.read_bytes())["stock_geometry"]["ext4"])
    return report


def check_result(result, reference):
    t, io = result["timer"], result["io"]
    healthy = result["phase"] == "healthy"
    if healthy:
        seen = result["observed"]
        if (result["confirmed_frames"] != live.FRAMES["healthy"] or io["touch_transfers"] <= 2
                or t["last_check_ns"] - t["startup_ns"] < live.INTERVAL * (t["pulses"] - 1)
                or t["acknowledgments"] != 1 or t["pulses"] < seen["reading_checks"] + seen["standby_checks"]
                or not 118_000_000_000 <= seen["idle_ns"] <= 124_000_000_000
                or seen["reading_checks"] < 45 or seen["standby_checks"] < 3
                or seen["wake_same_frame"] is not True or (seen["page"], seen["bookmarks"]) != (2, 1)
                or not live.FIRST <= t["startup_ns"] < t["last_check_ns"] <= t["reset_ns"]):
            raise RuntimeError("Missing healthy reading, standby or wake control")
    elif result["phase"] == "startup":
        if (result["confirmed_frames"] or t["pulses_before_fault"] or t["pulses"] or t["acknowledgments"]
                or not 0 < t["fault_ns"] < live.FIRST <= t["startup_ns"] == t["last_check_ns"]):
            raise RuntimeError("Unexpected startup acknowledgment or timing")
    elif (result["phase"] != "wake" or result["confirmed_frames"] != FRAMES or io["touch_transfers"] <= 2
          or t["acknowledgments"] != 1 or not 3 <= t["pulses_before_fault"] <= t["pulses"] <= t["pulses_before_fault"] + 1
          or not live.FIRST <= t["startup_ns"] <= t["fault_ns"]
          or t["last_check_ns"] - t["startup_ns"] < live.INTERVAL * t["pulses"]):
        raise RuntimeError("Unexpected standby acknowledgment or timing")
    if (result["simulation"] != "passed" or result["profile"] != "sim-live-watch"
            or not re.fullmatch(r"[a-f0-9]{64}", result["reader_sha256"])
            or result["synthetic"] is not True or result["hardware_ready"] is not False
            or result["temporary_boot"] != "unverified" or result["recovery"] != "unverified"
            or result["physical_fallback_verified"] is not False or result["host_resets"]
            or result["verified_backup_bytes"] or result["firmware"] != "5.20.3"
            or result["guest_resets"] != 1 or result["watchdog_events"] != int(not healthy)
            or result["boot_model"] != dict(boot_area_bytes=4 << 20, in_memory=True)
            or result["linux_boot_areas"] != [4 << 20] * 2
            or (not healthy and result["buffers_unchanged"] is not True)
            or result["wake_confirmed"] is not healthy or result["stock"] != reference
            or not reference["dm0_mounted"] or reference["user_store"] != "mounted"
            or reference["overlay_write_partitions"] != [10] or not reference["base_unchanged"]
            or io["guest_block_reads"] or io["guest_block_writes"] or io["msdc_mmio"]
            or io["hardware_ready"] is not False or io["snapshot_setup_writes"] != 2
            or t["arms"] != 1 or t["expirations"] != int(not healthy) or t["pending_after_reset"] is not False
            or (not healthy and not t["fault_ns"] < t["last_check_ns"] <= t["reset_ns"])
            or t["stock_observed_ns"] <= live.INTERVAL):
        raise RuntimeError("Incomplete or inconsistent virtual panel recovery")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--healthy", action="store_true", help="Run the matching undisturbed reader")
    modes.add_argument("--startup", action="store_true", help="Reject the first scan before Home")
    print(json.dumps(run(**vars(parser.parse_args())), indent=2))
