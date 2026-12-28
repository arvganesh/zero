"""Keep the last confirmed reading position across simulated recovery to Linux.

The Mac creates one disposable 65-sector progress file, then starts fresh
Bellatrix4 processes, RAM and SD snapshots. The ARM reader owns all writes.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import re
import tempfile
import time

from . import (cold_store, cold_trial, guest_return as guest, high_trial as high,
               live_return as live, ram_shelf, retained_trial, save_trace,
               stock_geometry as stock, stock_return as cold, warm_return as warm,
               warm_trace, watch_return as watch)

# Prior generation, attempted generations, resulting generation, frame count.
CASES = {"saved": (0, (1, 2, 3), 3, 4), "torn": (3, (4,), 3, 4),
         "repair": (3, (4, 5), 5, 7), "reopen": (5, (), 5, 5)}
EXPIRE = ("saved", "torn")
ROOT = Path(__file__).resolve().parents[1]
BOOK_COUNT = ram_shelf.HEADER + 8


class Monitor(watch.Monitor):
    def _media(self, devices):
        journal = [d for d in devices if d.get("qdev") == "/machine/journal"]
        sd = [d for d in devices if d.get("qdev") != "/machine/journal"]
        cold_trial.check_media(journal)
        disk = super()._media(sd)
        node = journal[0]["inserted"]
        if (node["node-name"] == disk[0] or not node["active"]
                or node["backing_file_depth"] or "backing-image" in node["image"]):
            raise RuntimeError("Unexpected shared or layered storage")
        return disk, node["node-name"]

    def journal(self, *, retired, ops, denied=False):
        keys = ("reads", "writes", "flushes", "resets", "available")
        result = {name: cold_trial._counter(self.command, name) for name in keys}
        writes = sum(cmd == 2 for _, cmd in ops)
        if denied and (writes != 1 or ops[-1][1] != 2):
            raise RuntimeError("Expected exactly one failed write at the end")
        if (result["available"] is not (not retired) or result["resets"] != 1 + int(retired)
                or result["reads"] != len(ops) - writes or result["writes"] != writes
                or result["flushes"] != writes - int(denied)):
            raise RuntimeError(f"Unexpected journal availability or totals {result}")
        return result


def _inputs(*, power=False):
    layout, image, tree, iomem, plain = cold._reader(live_journal=True, live_power=power)
    shelf, initial = cold_store.prepare(plain)
    if len(shelf) != len(plain):
        raise RuntimeError("Journal transport changed the audited shelf extent")
    normal = layout, image, tree, iomem, shelf
    frozen = live._freeze_reader(normal, live_journal=True, live_power=power)
    return normal, frozen, initial, retained_trial._blocks(cold_store.as_retained(shelf))


def _image(store, shelf, expected, generation):
    if cold_trial._image(store, shelf, expected) != generation:
        raise RuntimeError("Unexpected last durable checkpoint")


def _replace(image, generation, block, count):
    if len(image) != cold_store.SIZE or len(block) != 512 or count not in (64, 512):
        raise ValueError("Invalid progress update extent")
    offset = 512 + ((generation - 1) % 2) * 512
    return image[:offset] + block[:count] + image[offset+count:]


def _read(reader, mon, store, shelf, case, image, blocks, seen, power=None):
    first, attempts, last, _ = CASES[case]
    count = (len(shelf) - ram_shelf.HEADER) // ram_shelf.PAGE
    for prefix in (b"PASS EL0 translation", b"PASS ARM32 SVC", b"PASS AO5 timer=13000000",
                   f"PASS RAM shelf records={count}\n".encode()):
        reader.console.expect(prefix)
    if first:
        reader.line(f"JOURNAL recovered book=1 generation={first}".encode())
    reader.console.screen(2 if first else 1, int(bool(first)), name="Home")
    reader.show("home" if first else "empty")
    if first:
        reader.tap((229, 504))
        reader.console.screen(2, 1)
        reader.show("marked")
        if reader.seen["marked"] != seen["marked"]:
            raise RuntimeError("The reopened bookmark and page differ from the saved frame")
    current = first
    for gen in attempts:
        x, y, page, marks, name = {
            1: (229, 504, 1, 0, "first"), 2: (1050, 850, 2, 0, "second"),
            3: (1174, 76, 2, 1, "marked"), 4: (1050, 850, 3, 1, "third"),
            5: (140, 850, 2, 1, "marked")}[gen]
        reader.tap((x, y))
        if case == "torn":
            reader.line(b"JOURNAL unconfirmed book=1 reason=storage")
            reader.frames += 1  # completed page transfer before the warning redraw
            name = "warning"
        else:
            reader.line(f"JOURNAL durable book=1 generation={gen}".encode())
            current = gen
        reader.console.screen(page, marks)
        reader.show(name)
        image = _replace(image, gen, blocks[gen-1], 64 if case == "torn" else 512)
        _image(store, shelf, image, current)
    if current != last:
        raise RuntimeError("Unexpected generation after reader interaction")
    for key in ("marked", "warning", "third"):
        if key in reader.seen and reader.seen[key] != seen.setdefault(key, reader.seen[key]):
            raise RuntimeError("Changed page image between launches")
    if power is not None:
        power.exercise(mon, reader, "warning" if case == "torn" else "marked")
    if case not in EXPIRE:
        reader.tap((90, 73))
        reader.console.screen(2, 1, name="Home")
        reader.show("home")
        reader.tap(guest.BUTTON)
        reader.line(b"RETURN confirm")
        reader.show("confirm")
    _image(store, shelf, image, last)
    live._wait(mon, 2)
    reader.console.quiet(.05)
    return image


def _split(case, before, data, *, boot_mib=8):
    prior, attempts, _, _ = CASES[case]
    expected = [f"JOURNAL recovered book=1 generation={prior}".encode()] if prior else []
    expected.extend(b"JOURNAL unconfirmed book=1 reason=storage" if case == "torn" else
                    f"JOURNAL durable book=1 generation={n}".encode() for n in attempts)
    return _serial(before, data, expected, case in EXPIRE, boot_mib)


def _serial(before, data, expected, expired, boot_mib):
    events = [line for line in before.splitlines() if line.startswith(b"JOURNAL ")]
    prefix = before + (b"" if expired else guest.CONFIRMED)
    linux = data[len(prefix):]
    if (events != expected or before.count(b"PASS ARM32 SVC") != 1
            or before.count(b"RETURN confirm\n") != int(not expired)
            or any(k in before for k in (b"ERROR", b"DONE", guest.CONFIRMED, b"U-Boot", b"Linux version",
                                         b"ZEROJNL", b"INKSAVE1", b"INKVIEW1"))
            or not data.startswith(prefix) or linux.count(stock.MOUNT) != 1 or linux.count(stock.LOOP) != 1
            or any(k in linux for k in (b"PASS ARM32", b"JOURNAL ", b"ROOM ", b"RETURN ", b"DONE micro"))):
        raise RuntimeError("Missing or unexpected guest output during progress recovery")
    return stock._serial(linux, True, boot_mib=boot_mib)


def _observe(vm, uart, folder, memory, inputs, case, nonce, store, initial, blocks, seen, ops,
             power=None):
    layout, image, tree, _, shelf = inputs
    first, _, last, frames = CASES[case]
    if power is not None:
        frames += power.frames
    mon = Monitor(vm, seconds=50 if power is not None else 35)
    wire = warm.Wire(uart)
    overlay = mon.checkpoint("prelaunch")
    boot_mib = getattr(power, "boot_mib", 8)
    geometry = stock._boot_model(mon.command, boot_mib) if boot_mib == 4 else None
    watch._initial(mon.counters())
    mon.journal(retired=False, ops=[])
    _image(store, shelf, initial, first)
    if memory[watch.SLOT:live.PULSE+16] != watch._words(nonce) + bytes(16):
        raise RuntimeError("Missing clean start")
    warm._firmware(folder, memory)
    warm._select_once(memory)
    seed = high._digest(memory, high.RAM, high.LOW_END)
    protected = high._loaded(memory, seed, layout, image, tree, shelf)
    reader = guest.Reader(mon, wire, folder, memory, protected)
    mon.command("cont")
    result = _read(reader, mon, store, shelf, case, initial, blocks, seen, power)
    mon.journal(retired=False, ops=ops)
    high._check(memory, protected)
    retained = live.ram_map.RETAINED_START - high.RAM
    if any(memory[retained:retained+live.ram_map.RETAINED_SIZE]):
        raise RuntimeError("Unexpected progress in the warm-reset bank")
    expired = case in EXPIRE
    observed = live._freeze(mon, wire, memory, nonce, layout) if expired else None
    def verify_retired():
        state = mon.journal(retired=True, ops=ops)
        _image(store, shelf, result, last)
        return state

    row = _return(vm, mon, reader, wire, folder, overlay, frames, expired, power is not None,
                  geometry, verify_retired, lambda before, data: _split(case, before, data, boot_mib=boot_mib))
    return dict(**row, freeze=observed, initial_generation=first, final_generation=last,
                marked_frame=reader.seen["marked"]["y8"]), result


def _return(vm, mon, reader, wire, folder, overlay, frames, expired, powered,
            geometry, verify_retired, split):
    """Observe guest return, check journal isolation before and after stock mounts."""
    before = wire.drain()
    mon.armed = True
    mon.expect_watchdog = expired
    if not expired:
        reader.tap(guest.RESTART)
        reader.frames += 1
    mon.deadline = time.monotonic() + 15
    while not mon.resets:
        mon.event(mon.message())
    if powered:
        mon.command("trace-event-set-state", name="i2c_*", enable=False)
    mon.command("trace-event-set-state", name="memory_region_ops_*", enable=False)
    if not mon.command("query-status")["running"] or reader.frames != frames:
        raise RuntimeError("Wrong reader frames or reset state")
    retired = verify_retired()
    reset = live._counters(mon)
    mon.deadline = time.monotonic() + 60
    data = warm._wait_stock(mon, wire, folder, overlay)
    serial = split(before, data)
    model = {}
    if geometry is not None:
        model = dict(boot_model=geometry, linux_boot_areas=serial.pop("linux_boot_areas"))
    if verify_retired() != retired:
        raise RuntimeError("Progress controller changed during Linux startup")
    end = live._counters(mon)
    if (any(end[k] != reset[k] for k in end if k != "now-ns") or end["pending"]
            or end["arms"] != 1 or end["resets"] != 2 or end["acks"] != 1 or end["pulses"] < 2
            or end["expirations"] != int(expired) or end["decision-ns"] < live.FIRST
            or end["last"] < end["decision-ns"] + (end["pulses"] - 1 + int(expired))*live.INTERVAL
            or not end["last"] <= end["reset-ns"] <= reset["now-ns"] <= end["now-ns"]
            or end["now-ns"] - end["reset-ns"] <= live.INTERVAL):
        raise RuntimeError("Unexpected runtime timer behavior")
    mon.finished = True
    mon.command("quit")
    if vm.wait(timeout=5) or mon.resets != 1 or mon.watchdogs != int(expired):
        raise RuntimeError("Unexpected exit or additional reset")
    return dict(**model, stock=serial, journal=retired, frames=frames,
                guest_resets=mon.resets, watchdog_events=mon.watchdogs, checks=end["pulses"],
                reset_ns=end["reset-ns"],
                last_check_ns=end["last"], stock_observed_ns=end["now-ns"]-end["reset-ns"],
                armed_after_reset=end["pending"])


def _trial(qemu, folder, disk, inputs, case, store, initial, blocks, seen, power=None):
    layout, image, tree, _, shelf = inputs
    prior, generations, last, frames = CASES[case]
    torn = case == "torn"
    nonce = random.randrange(2, watch.MASK)
    books = int.from_bytes(shelf[BOOK_COUNT:BOOK_COUNT+2], "little")
    ops = cold_trial._ops(books, generations, "cut" if torn else None)
    extra = ["-trace", "enable=arm_psci_call", "-trace", "enable=watchdog_perform_action",
             "-global", f"zero-boot-watch.timeout-ns={live.FIRST}", "-global",
             f"zero-boot-watch.interval-ns={live.INTERVAL}", "-global", f"zero-boot-watch.nonce={nonce}",
             "-action", "watchdog=reset"]
    if power is not None:
        frames += power.frames
        extra.extend(power.trace_args())
    if torn:
        extra += ["-global", "amaro-journal.cut-write=1"]
    _image(store, shelf, initial, prior)
    with warm._machine(qemu, folder, disk, layout, image, tree, shelf, extra=extra, journal=store) as vm:
        row, result = _observe(*vm[:2], folder, vm[2], inputs, case, nonce, store, initial, blocks, seen, ops,
                               power)
    _image(store, shelf, result, last)
    trace = folder / "trace"
    if not 0 < trace.stat().st_size <= warm_trace.TRACE_LIMIT:
        raise RuntimeError("Invalid save trial trace size")
    writes = [blocks[gen-1] for gen in generations]
    validate = save_trace.validate if power is None else power.validate
    io, boot = validate(trace.read_bytes(), frames, watchdog=case in EXPIRE,
                        ops=ops, initial=initial, writes=writes)
    row["stock"].update(boot)
    return dict(**row, io=io, trial_sha256=hashlib.sha256(image).hexdigest(),
                prior_sha256=hashlib.sha256(initial).hexdigest(), after_sha256=hashlib.sha256(result).hexdigest()), result


def _case(qemu, directory, inputs, case, initial, blocks, seen, power=None):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        with cold_store.open_store(directory, inputs[-1]) as store:
            row, result = _trial(qemu, folder, disk, inputs, case, store, initial, blocks, seen, power)
        if identity != cold._identity(disk) or digest != stock._digest(disk):
            raise RuntimeError("The underlying stock card changed during the progress test")
        row["stock"]["base_unchanged"] = True
        return row, result


def check_result(report, control, *, power_frames=None):
    """Verify the chain across independent guest processes and both kinds of reset."""
    cases = report["cases"]
    normal, fixture = report["reader_sha256"], report["fixture_sha256"]
    if (report["simulation"] != "passed" or report["synthetic"] is not True
            or report["profile"] != ("sim-live-power" if power_frames else "sim-live-journal")
            or report["hardware_ready"] is not False
            or report["temporary_boot"] != "unverified" or report["recovery"] != "unverified"
            or report["physical_power_loss_verified"] is not False or report["verified_backup_bytes"]
            or report["firmware"] != "5.20.3" or report["user_area_bytes"] != stock.SIZE
            or report["host_resets"] or report["journal_bytes"] != cold_store.SIZE
            or report["cold_launches"] != 4 or set(cases) != set(CASES)
            or report["page"] != 2 or report["bookmarks"] != 1
            or normal == fixture or report["books"] != 3):
        raise RuntimeError("Unexpected save rehearsal scope")
    if (not control["base_unchanged"] or control["overlay_write_partitions"] != [10]
            or not control["dm0_mounted"] or control["user_store"] != "mounted" or control["partitions"] != 10):
        raise RuntimeError("Incomplete stock control")
    chain = [cases["saved"]["prior_sha256"]]
    marked = cases["saved"]["marked_frame"]
    for name, (prior, generations, last, frames) in CASES.items():
        row = cases[name]
        if power_frames is not None:
            frames += power_frames[name]
        device, io = row["journal"], row["io"]
        torn, expired = name == "torn", int(name in EXPIRE)
        writes = len(generations)
        reads = 2 * report["books"] + 4 * writes - 2 * int(torn)
        if (row["stock"] != control or row["guest_resets"] != 1 or row["watchdog_events"] != expired
                or row["initial_generation"] != prior or row["final_generation"] != last
                or row["frames"] != frames or row["marked_frame"] != marked
                or row["trial_sha256"] != (fixture if expired else normal)
                or row["prior_sha256"] != chain[-1] or row["checks"] < 2
                or row["armed_after_reset"] is not False or row["stock_observed_ns"] <= live.INTERVAL
                or not live.FIRST + (row["checks"] - 1 + expired)*live.INTERVAL <= row["last_check_ns"] <= row["reset_ns"]
                or device["available"] is not False or device["resets"] != 2
                or device["reads"] != reads or device["writes"] != writes or device["flushes"] != writes
                or io["journal_reads"] != reads or io["journal_header_reads"] != 1
                or io["journal_writes"] != writes or io["journal_torn"] is not torn
                or io["journal_write_bytes"] != (64 if torn else 512 * writes)
                or io["guest_block_reads"] or io["guest_block_writes"] or io["msdc_mmio"]
                or io["snapshot_setup_writes"] != 2 or io["hardware_ready"] is not False
                or io["touch_transfers"] <= 2):
            raise RuntimeError("Unexpected storage, progress or reset in " + name)
        frozen = row["freeze"]
        if expired:
            if (not frozen or frozen["samples"] != 3 or not 0 < frozen["counter"] <= watch.MASK
                    or not high.ENTRY <= frozen["pc"] < 0x46200000 or frozen["pc"] % 4
                    or not 2 <= frozen["accepted"] <= row["checks"] <= frozen["accepted"] + 1
                    or not live.FIRST + live.INTERVAL <= frozen["frozen_ns"] < row["last_check_ns"]):
                raise RuntimeError("Missing foreground stall")
        elif frozen is not None:
            raise RuntimeError("Unexpected stall during confirmed user return")
        chain.append(row["after_sha256"])
    if (len(set(chain[:-1])) != 4 or chain[-1] != chain[-2]
            or any(not re.fullmatch("[0-9a-f]{64}", key) for key in (*chain, marked, normal, fixture))):
        raise RuntimeError("Unexpected progress file history")


def _report(cases, *, power_frames=None):
    report = dict(simulation="passed", synthetic=True, hardware_ready=False, host_resets=0,
                  recovery="unverified", temporary_boot="unverified", verified_backup_bytes=0,
                  physical_power_loss_verified=False, firmware="5.20.3",
                  profile="sim-live-power" if power_frames else "sim-live-journal",
                  user_area_bytes=stock.SIZE, journal_bytes=cold_store.SIZE, cold_launches=len(cases),
                  reader_sha256=cases["repair"]["trial_sha256"], fixture_sha256=cases["saved"]["trial_sha256"],
                  books=cases["reopen"]["journal"]["reads"] // 2, page=2, bookmarks=1, cases=cases)
    control = json.loads((ROOT / "docs/zero-readiness.json").read_bytes())
    check_result(report, control["stock_geometry"]["ext4"], power_frames=power_frames)
    return report


def run(qemu):
    stock.layout.audit(stock_report=None, partition_report=None)
    qemu = Path(qemu).resolve(strict=True)
    normal, fixture, image, blocks = _inputs()
    return _report(_run_cases(qemu, normal, fixture, image, blocks))


def _run_cases(qemu, normal, fixture, image, blocks, trial=None):
    cases, seen = {}, {}
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp).resolve() / "progress"
        for case in CASES:
            try:
                inputs = fixture if case in EXPIRE else normal
                cases[case], image = _case(qemu, directory, inputs, case, image, blocks, seen,
                                           trial(case) if trial else None)
            except Exception as error:
                error.add_note("Progress recovery case " + case)
                raise
    if set(seen) != {"marked", "warning", "third"} or len({v["y8"] for v in seen.values()}) != 3:
        raise RuntimeError("Missing or duplicate display evidence")
    return cases


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
