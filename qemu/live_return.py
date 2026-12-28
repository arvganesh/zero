"""Exercise runtime recovery from a frozen EL0 reader in a private simulator.

A temporary build deliberately stalls inside the task after a test UART
event. The normal reader has no such event. Both use generated virtual disks.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import re
import select
import shutil
import struct
import subprocess
import tempfile
import time

from . import (guest_return as guest, guest_trace, high_trial as high, ram_map,
               stock_geometry as stock, stock_return as cold, warm_return as warm,
               warm_trace, watch_return as watch, watch_trace)

FIRST = 4_000_000_000
INTERVAL = 2_500_000_000
PULSE = watch.SLOT + 32
FRAMES = {"prompt": 2, "reading": 6, "standby": 7, "healthy": 11}
ROOT = Path(__file__).resolve().parents[1]
TRIGGER = b"\x1e"
WAIT = '    timed_wait(ticks.min(crate::irq32::SECOND))'
FAULT = '''    let event = timed_wait(ticks.min(crate::irq32::SECOND));
    if event == 0x1e {
        // Test-only freeze in the foreground task. No watchdog or reset call.
        unsafe {
            asm!("movw r12, #0x4956", "movt r12, #0x4c49", "2: b 2b",
                 options(noreturn, nostack));
        }
    }
    event'''


def _freeze_reader(normal, *, live_journal=False, live_power=False, toprgu=False):
    live_journal = live_journal or live_power
    import amaro
    _, image, tree, iomem, shelf = normal
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in ("Cargo.toml", "Cargo.lock", "kernel.ld", "runtime/chapter.rs", ".cargo/config.toml", "reader/Cargo.toml"):
            (work / name).parent.mkdir(exist_ok=True)
            shutil.copyfile(ROOT / name, work / name)
        for name in ("src", "reader/src"):
            shutil.copytree(ROOT / name, work / name)
        power = work / "src/bin/power.rs"
        source = power.read_text()
        if source.count(WAIT) != 1 or FAULT in source:
            raise RuntimeError("Unexpected input wait fixture")
        power.write_text(source.replace(WAIT, FAULT))
        target = "armv7a-none-eabi"
        feature = ("sim-toprgu" if toprgu else "sim-live-power" if live_power else
                   "sim-live-journal" if live_journal else "sim-live-watch")
        atlas, _ = amaro.room.fonts(amaro.OUT)
        subprocess.run(["cargo", "build", "--locked", "--offline", "--release", "--bin", "micro",
                        "--target", target, "--features", feature], cwd=work, check=True,
                       env=dict(os.environ, CARGO_TARGET_DIR=str(work / "target"),
                                INKLAB_ATLAS=str(atlas.absolute())))
        frozen = (work / "target" / target / "release/micro").read_bytes()
    if image == frozen:
        raise RuntimeError("Fault fixture must be a separate build")
    layout = ram_map.validate(tree, frozen, len(shelf), iomem=iomem, high=True,
                              bellatrix=True, stock_return=True, boot_watch=not toprgu, live_watch=not toprgu,
                              toprgu=toprgu, live_journal=live_journal, store=live_journal,
                              power=live_power, live_power=live_power)
    if layout["segments"][0]["start"] != high.ENTRY or layout["stock_linux"]["kernel_overlaps"]:
        raise RuntimeError("Unexpected test reader layout")
    return layout, frozen, tree, iomem, shelf


def _pulse(memory, nonce):
    counter, inverse, token, check = struct.unpack_from("<4I", memory, PULSE)
    if not counter or inverse != counter ^ watch.MASK or token != nonce or check != nonce ^ watch.MASK:
        raise RuntimeError("Invalid pulse observed outside publication")
    return counter


def _wait(mon, count):
    while mon.field("pulses") < count:
        time.sleep(.05)
    if not mon.field("pending") or mon.field("acks") != 1 or mon.field("expirations"):
        raise RuntimeError("Failed to continue monitoring after Home")


def _freeze(mon, wire, memory, nonce, layout):
    wire.sendall(TRIGGER)
    deadline = time.monotonic() + 1
    while True:
        regs = mon.regs().lower()
        match = re.search(r"\br15=([0-9a-f]{8})\b", regs)
        if match and "r12=4c494956" in regs:
            break
        if time.monotonic() > deadline:
            raise RuntimeError("Did not reach foreground stall")
        time.sleep(.005)
    pc = int(match[1], 16)
    code = layout["segments"][0]
    if (not code["start"] <= pc <= code["end"] - 4 or pc % 4 or
            memory[pc-high.RAM:pc-high.RAM+4] != cold.ENTRY_SPIN):
        raise RuntimeError("Expected the loop instruction in the reader code")
    counter = _pulse(memory, nonce) if nonce is not None else None
    started = mon.field("now-ns")
    for _ in range(3):
        time.sleep(.04)
        regs = mon.regs().lower()
        if (f"r15={pc:08x}" not in regs or "r12=4c494956" not in regs
                or not mon.command("query-status")["running"] or (nonce is not None and _pulse(memory, nonce) != counter)):
            raise RuntimeError("Reader did not stay at the test loop")
    return dict(samples=3, pc=pc, counter=counter, frozen_ns=started, accepted=mon.field("pulses"))


def _book(reader):
    reader.tap(guest.CANCEL)
    reader.line(b"RETURN cancelled")
    reader.console.screen(1, name="Home")
    reader.show("home")
    for point, page, marks, name in (((229, 504), 1, 0, "open"), ((1050, 850), 2, 0, "page"),
                                     ((1174, 76), 2, 1, "marked")):
        reader.tap(point)
        reader.console.screen(page, marks)
        reader.show(name)


def _pixels(memory):
    base = high.FRAMES - high.RAM
    return memory[base:base + 1272 * 1696]


def _check_dialog(first, home, second):
    # The sheet stays the same. Outside it the newly bookmarked Home is dimmed.
    expected = bytearray(home.translate(bytes(128 + (c >> 2) for c in range(256))))
    for y in range(558, 1138):
        pos = y * 1272 + 140
        expected[pos:pos+992] = first[pos:pos+992]
    if len(first) != 1272 * 1696 or len(home) != len(first) or second != expected:
        raise RuntimeError("Wrong restart sheet or background after wake")


def _idle(reader, mon, wire, first_dialog):
    # Keep the normal 120-second idle policy. No input while waiting.
    start, checks = mon.field("now-ns"), mon.field("pulses")
    while not select.select([wire.uart], [], [], .5)[0]:
        if mon.field("now-ns") > start + 124_000_000_000:
            raise RuntimeError("Idle timer failed to enter standby")
    reader.line(b"POWER standby idle")
    end = mon.field("now-ns")
    reader.show("sleep", asleep=True)
    sleeping = mon.field("pulses")
    _wait(mon, sleeping + 3)
    reader.console.quiet(.05)
    asleep = mon.field("pulses") - sleeping
    reader.line(b"POWER resumed", b"a")
    reader.show("marked")
    reader.tap((90, 73))
    reader.console.screen(2, 1, name="Home")
    reader.show("home-marked")
    home = _pixels(reader.memory)
    reader.tap(guest.BUTTON)
    reader.line(b"RETURN confirm")
    reader.show("confirm-marked")
    _check_dialog(first_dialog, home, _pixels(reader.memory))
    return dict(idle_ns=end-start, reading_checks=sleeping-checks, standby_checks=asleep,
                wake_same_frame=True, page=2, bookmarks=1)


def _serial(before, data, case, *, boot_mib=8):
    healthy = case == "healthy"
    tail = before + (guest.CONFIRMED if healthy else b"")
    if (not data.startswith(tail) or before.count(b"PASS ARM32 SVC") != 1
            or before.count(b"RETURN confirm\n") != 1 + int(healthy)
            or before.count(b"RETURN cancelled\n") != int(case != "prompt")
            or before.count(b"POWER standby ") != int(case in ("standby", "healthy"))
            or before.count(b"POWER resumed") != int(healthy)
            or before.count(b"ROOM Read page=2 size=1 dark=false marks=1 ") != int(case != "prompt")
            or any(key in before for key in (b"U-Boot", b"Linux version", b"ERROR", b"DONE", guest.CONFIRMED))):
        raise RuntimeError("Wrong reader sequence before restart")
    linux = data[len(tail):]
    if (any(k in linux for k in (b"RETURN ", b"ROOM ", b"PASS ARM32", b"POWER resumed", b"DONE micro"))
            or linux.count(stock.LOOP) != 1 or linux.count(stock.MOUNT) != 1):
        raise RuntimeError("Mixed stock and reader output")
    return stock._serial(linux, True, boot_mib=boot_mib)


def _counters(mon):
    return dict(mon.counters(), pulses=mon.field("pulses"), last=mon.field("last-check-ns"))


def _observe(vm, uart, folder, memory, inputs, case, nonce, *, boot_mib=8):
    layout, image, tree, _, shelf = inputs
    mon = watch.Monitor(vm, seconds=185 if case == "healthy" else 35)
    wire = warm.Wire(uart)
    overlay = mon.checkpoint("prelaunch")
    geometry = stock._boot_model(mon.command, 4) if boot_mib == 4 else None
    start = _counters(mon)
    watch._initial(start)
    if start["pulses"] or start["last"] or memory[watch.SLOT:PULSE+16] != watch._words(nonce) + bytes(16):
        raise RuntimeError("Unexpected initial runtime mailbox")
    warm._firmware(folder, memory)
    warm._select_once(memory)
    seed = high._digest(memory, high.RAM, high.LOW_END)
    protected = high._loaded(memory, seed, layout, image, tree, shelf)
    reader = guest.Reader(mon, wire, folder, memory, protected)
    mon.command("cont")
    reader.begin(shelf)
    if memory[watch.SLOT:PULSE] != watch._words(nonce, True) or not _pulse(memory, nonce):
        raise RuntimeError("Reader did not publish startup")
    first_dialog = _pixels(memory) if case == "healthy" else None
    if case != "prompt":
        _book(reader)
        if case == "standby":
            reader.line(b"POWER standby key", b"z")
            reader.show("sleep", asleep=True)
        if case != "healthy":
            _wait(mon, mon.field("pulses") + 3)
    expired = case != "healthy"
    observed = (_freeze(mon, wire, memory, nonce, layout) if expired else _idle(reader, mon, wire, first_dialog))
    before = wire.drain()
    mon.armed = True
    mon.expect_watchdog = expired
    if not expired:
        reader.tap(guest.RESTART)
    mon.deadline = time.monotonic() + 15
    while not mon.resets:
        mon.event(mon.message())
    mon.command("trace-event-set-state", name="memory_region_ops_*", enable=False)
    restarted = _counters(mon)
    if not mon.command("query-status")["running"]:
        raise RuntimeError("Unexpected pause during automatic restart")
    mon.deadline = time.monotonic() + 60
    data = warm._wait_stock(mon, wire, folder, overlay)
    mounted = _counters(mon)
    serial = _serial(before, data, case, boot_mib=boot_mib)
    areas = (dict(boot_model=geometry, linux_boot_areas=serial.pop("linux_boot_areas"))
             if geometry else {})
    if (any(mounted[k] != restarted[k] for k in mounted if k != "now-ns")
            or mounted["pending"] or mounted["resets"] != 2 or mounted["start-ns"] != start["start-ns"]
            or mounted["now-ns"] < restarted["now-ns"] or restarted["now-ns"] < restarted["reset-ns"]):
        raise RuntimeError("Timer changed during the stock startup")
    mon.finished = True
    mon.command("quit")
    if vm.wait(timeout=5) or mon.resets != 1 or mon.watchdogs != int(expired):
        raise RuntimeError("Wrong number of resets")
    timer = dict(arms=mounted["arms"], acknowledgments=mounted["acks"], pulses=mounted["pulses"],
                 expirations=mounted["expirations"], pending_after_reset=mounted["pending"],
                 startup_ns=mounted["decision-ns"], last_check_ns=mounted["last"],
                 reset_ns=mounted["reset-ns"], stock_observed_ns=mounted["now-ns"] - mounted["reset-ns"])
    return dict(timer=timer, guest_resets=mon.resets, watchdog_events=mon.watchdogs,
                frames=reader.frames + int(not expired), observed=observed, stock=serial, **areas)


def _trial(qemu, folder, disk, case, inputs, *, boot_mib=8):
    nonce = random.randrange(2, watch.MASK)
    layout, image, tree, _, shelf = inputs
    options = ("-trace", "enable=arm_psci_call", "-trace", "enable=watchdog_perform_action",
               "-global", f"zero-boot-watch.timeout-ns={FIRST}", "-global",
               f"zero-boot-watch.interval-ns={INTERVAL}", "-global", f"zero-boot-watch.nonce={nonce}",
               "-action", "watchdog=reset")
    with warm._machine(qemu, folder, disk, layout, image, tree, shelf, extra=options) as vm:
        result = _observe(*vm[:2], folder, vm[2], inputs, case, nonce, boot_mib=boot_mib)
    trace = folder / "trace"
    if not 0 < trace.stat().st_size <= warm_trace.TRACE_LIMIT:
        raise RuntimeError("Missing or oversized timer trace")
    validate = guest_trace.validate if case == "healthy" else watch_trace.validate
    io, boot = validate(trace.read_bytes(), result["frames"])
    result["stock"].update(boot)
    return dict(**result, io=io, trial_sha256=hashlib.sha256(image).hexdigest())


def _case(qemu, case, inputs, *, boot_mib=8):
    if case not in FRAMES:
        raise ValueError("Unknown runtime case")
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        result = _trial(qemu, folder, disk, case, inputs, boot_mib=boot_mib)
        if identity != cold._identity(disk) or digest != stock._digest(disk):
            raise RuntimeError("Base disk changed during runtime trial")
        result["stock"]["base_unchanged"] = True
        return result


def check_result(report, reference):
    cases = report["cases"]
    regular, fixture = report["reader_sha256"], report["fixture_sha256"]
    if (report["profile"] != "sim-live-watch" or report["simulation"] != "passed"
            or report["synthetic"] is not True or report["hardware_ready"] is not False
            or report["recovery"] != "unverified" or report["temporary_boot"] != "unverified"
            or report["automatic_hardware_fallback_verified"] is not False
            or report["verified_backup_bytes"] or report["host_resets"]
            or report["firmware"] != "5.20.3" or report["user_area_bytes"] != stock.SIZE
            or report["startup_budget_ns"] != FIRST or report["interval_ns"] != INTERVAL
            or regular == fixture or set(cases) != set(FRAMES)
            or any(not re.fullmatch("[a-f0-9]{64}", x) for x in (regular, fixture))):
        raise RuntimeError("Wrong runtime trial identity or scope")
    if (not reference["base_unchanged"] or not reference["dm0_mounted"] or not reference["init_started"]
            or reference["user_store"] != "mounted" or reference["partitions"] != 10
            or reference["overlay_write_partitions"] != [10] or not reference["stock_arm32_entry"]
            or reference["kernel_read_bytes"] != stock.INPUTS["boot.img"][0]
            or not reference["p8_read_after_entry"] or not reference["p10_header_read"]):
        raise RuntimeError("Incomplete stock control")
    for name, item in cases.items():
        t, seen, io = item["timer"], item["observed"], item["io"]
        expired = int(name != "healthy")
        pulses = t["pulses"]
        start, end, reset = t["startup_ns"], t["last_check_ns"], t["reset_ns"]
        if (item["stock"] != reference or item["frames"] != FRAMES[name]
                or item["trial_sha256"] != (fixture if expired else regular)
                or item["guest_resets"] != 1 or item["watchdog_events"] != expired
                or t["acknowledgments"] != 1 or t["arms"] != 1 or t["pending_after_reset"] is not False
                or t["expirations"] != expired or t["stock_observed_ns"] <= INTERVAL
                or type(pulses) is not int or pulses < 1 or not FIRST <= start <= end <= reset
                or end - start < INTERVAL * (pulses + expired - 1)
                or io["snapshot_setup_writes"] != 2 or io["touch_transfers"] <= 2
                or io["msdc_mmio"] or io["guest_block_reads"] or io["guest_block_writes"]
                or io["hardware_ready"] is not False):
            raise RuntimeError(f"Invalid runtime evidence for {name}")
        if expired:
            when = seen["frozen_ns"]
            if (seen["samples"] != 3 or not high.ENTRY <= seen["pc"] < 0x46200000 or seen["pc"] % 4
                    or not 0 < seen["counter"] <= watch.MASK or not 0 < when < end
                    or not seen["accepted"] <= pulses <= seen["accepted"] + 1):
                raise RuntimeError("Missing reader freeze evidence")
            if name == "prompt":
                if not when < FIRST or seen["accepted"] != 0 or pulses != 1:
                    raise RuntimeError("Expected a freeze before the startup deadline")
            elif seen["accepted"] < 3 or when < start + 2 * INTERVAL:
                raise RuntimeError("Too few successful checks before freeze")
        elif (not 118_000_000_000 <= seen["idle_ns"] <= 124_000_000_000
              or seen["reading_checks"] < 45 or seen["standby_checks"] < 3
              or pulses < seen["reading_checks"] + seen["standby_checks"]
              or seen["wake_same_frame"] is not True or (seen["page"], seen["bookmarks"]) != (2, 1)):
            raise RuntimeError("Missing quiet reading, standby or resume evidence")


def _report(cases):
    result = dict(simulation="passed", synthetic=True, hardware_ready=False,
                  temporary_boot="unverified", recovery="unverified", verified_backup_bytes=0,
                  automatic_hardware_fallback_verified=False, firmware="5.20.3",
                  user_area_bytes=stock.SIZE, profile="sim-live-watch", host_resets=0,
                  startup_budget_ns=FIRST, interval_ns=INTERVAL,
                  reader_sha256=cases["healthy"]["trial_sha256"],
                  fixture_sha256=cases["prompt"]["trial_sha256"], cases=cases)
    control = json.loads((ROOT / "docs/zero-readiness.json").read_bytes())
    check_result(result, control["stock_geometry"]["ext4"])
    return result


def run(qemu):
    stock.layout.audit(stock_report=None, partition_report=None)
    qemu = Path(qemu).resolve(strict=True)
    regular = cold._reader(live_watch=True)
    fixture = _freeze_reader(regular)
    cases = {name: _case(qemu, name, regular if name == "healthy" else fixture) for name in FRAMES}
    return _report(cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
