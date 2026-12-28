"""Test whether a rejected page turn preserves a durable bookmark in QEMU."""
import argparse
import hashlib
import json
from pathlib import Path
import random
import re
import socket
import tempfile
import time

from . import (cold_store, cold_trial, guest_return as guest, guest_trace,
                  high_trial as high, live_return as live, panel_trial, panel_watch,
                  ram_shelf, retained_trial, save_return as save, save_trace,
                  stock_geometry as stock, stock_return as cold, warm_return as warm,
                  warm_trace, watch_return as watch, watch_trace, wrot_trial as wrot)


def _split(before, data, fault):
    if fault:
        marker = panel_watch.FAULT
        if (not before.endswith(marker) or not data.startswith(before) or data.count(marker) != 1
                or b"ROOM Read page=3" in data or b"JOURNAL " in data[len(before):]):
            raise RuntimeError("Unconfirmed page or unexpected checkpoint")
        data = before[:-len(marker)] + data[len(before):]
        before = before[:-len(marker)]
        expected = [f"JOURNAL durable book=1 generation={g}".encode() for g in (1, 2, 3)]
    else:
        expected = [b"JOURNAL recovered book=1 generation=3"]
    if before.count(b"ROOM Read page=2 size=1 dark=false marks=1 ") != 1:
        raise RuntimeError("Expected the saved bookmark")
    return save._serial(before, data, expected, fault, 4)


def _reopen(reader, shelf, seen):
    count = (len(shelf) - ram_shelf.HEADER) // ram_shelf.PAGE
    for prefix in (b"PASS EL0 translation", b"PASS ARM32 SVC", b"PASS AO5 timer=13000000",
                   f"PASS RAM shelf records={count}\n".encode()):
        reader.console.expect(prefix)
    reader.line(b"JOURNAL recovered book=1 generation=3")
    reader.console.screen(2, 1, name="Home")
    reader.show("home")
    reader.tap((229, 504))
    reader.console.screen(2, 1)
    reader.show("marked")
    if reader.seen["marked"] != seen["marked"]:
        raise RuntimeError("Reopened bookmark does not match the last confirmed page")
    reader.tap((90, 73))
    reader.console.screen(2, 1, name="Home")
    reader.show("home")
    reader.tap(guest.BUTTON)
    reader.line(b"RETURN confirm")
    reader.show("confirm")


def _reject(mon, wire, reader, control, nonce):
    planes = wrot._planes(reader.memory)
    if planes[0] != planes[1] or planes[0] != live._pixels(reader.memory):
        raise RuntimeError("Missing the confirmed bookmarked page")
    control.settimeout(3)
    with control.makefile("rwb", buffering=0) as stream:
        panel = panel_trial.VirtualPanel(stream)
        if panel.reg(wrot.STATUS):
            raise RuntimeError("Initial writeback still busy")
        panel.reg(wrot.TRIGGER, 1)
        panel.reg(wrot.TRIGGER, 0)
        if panel.reg(wrot.STATUS) != 1 or wrot._planes(reader.memory) != planes:
            raise RuntimeError("Missing stale transfer")
    before = wire.drain()
    reader.tap((1050, 850))
    reader.line(panel_watch.FAULT.rstrip())
    if wire.drain() != before + panel_watch.FAULT:
        raise RuntimeError("Unexpected publication after rejection")
    fault_ns = mon.field("now-ns")
    pulse = bytes(reader.memory[watch.SLOT:live.PULSE+16])
    if (pulse[:32] != watch._words(nonce, True) or not live._pulse(reader.memory, nonce)
            or planes[0] == live._pixels(reader.memory)):
        raise RuntimeError("No distinct pending page or missing progress evidence")
    for _ in range(3):
        time.sleep(.05)
        if (not mon.command("query-status")["running"] or not mon.field("pending")
                or reader.memory[watch.SLOT:live.PULSE+16] != pulse or wrot._planes(reader.memory) != planes):
            raise RuntimeError("Published a rejected page or advanced the reader")
    return fault_ns


def _observe(vm, uart, memory, folder, inputs, store, initial, blocks, seen, ops, nonce, control):
    layout, image, tree, _, shelf = inputs
    fault = control is not None
    mon, wire = save.Monitor(vm, seconds=40), warm.Wire(uart)
    overlay = mon.checkpoint("prelaunch")
    geometry = stock._boot_model(mon.command, 4)
    watch._initial(mon.counters())
    mon.journal(retired=False, ops=[])
    if memory[watch.SLOT:live.PULSE+16] != watch._words(nonce) + bytes(16):
        raise RuntimeError("Bad power-on mailbox")
    warm._firmware(folder, memory)
    warm._select_once(memory)
    protected = high._loaded(memory, high._digest(memory, high.RAM, high.LOW_END),
                             layout, image, tree, shelf)
    reader = guest.Reader(mon, wire, folder, memory, protected)
    mon.command("cont")
    if fault:
        result = save._read(reader, mon, store, shelf, "saved", initial, blocks, seen)
        fault_ns = _reject(mon, wire, reader, control, nonce)
    else:
        _reopen(reader, shelf, seen)
        live._wait(mon, 2)
        result, fault_ns = initial, None
    mon.journal(retired=False, ops=ops)
    save._image(store, shelf, result, 3)
    high._check(memory, protected)

    def retired():
        counters = mon.journal(retired=True, ops=ops)
        save._image(store, shelf, result, 3)
        return counters

    row = save._return(vm, mon, reader, wire, folder, overlay, 4 if fault else 5, fault, False,
                       geometry, retired, lambda before, data: _split(before, data, fault))
    return dict(row, fault_ns=fault_ns, marked_frame=reader.seen["marked"]["y8"]), result


def _trace(raw, fault, ops, initial, writes):
    frames = 4 if fault else 5
    io, boot = save_trace.validate(raw, frames, watchdog=fault, ops=ops, initial=initial, writes=writes)
    edge = watch_trace.EXPIRED if fault else guest_trace.RESET
    reader = raw.split(warm_trace.START, 1)[1].split(edge, 1)[0]
    mmio = b"".join(row for row in reader.splitlines(keepends=True) if row.startswith(b"memory_region_ops_"))
    wrot.check_order(mmio, frames, replay=fault)
    if fault:
        # No progress command can follow the replay, including a read that
        # could begin the next two-slot commit. Reject even a reordered trace.
        _, trigger, tail = reader.partition(b"memory_region_ops_write cpu -1 ")
        if not trigger or save_trace.NAME in tail or b"blk_co_" in tail:
            raise RuntimeError("Journal activity after the stale writeback")
    return io, boot


def _case(qemu, directory, inputs, initial, blocks, seen, fault):
    layout, image, tree, _, shelf = inputs
    nonce = random.randrange(2, watch.MASK)
    books = int.from_bytes(shelf[save.BOOK_COUNT:save.BOOK_COUNT+2], "little")
    ops = cold_trial._ops(books, (1, 2, 3) if fault else (), None)
    options = ("-trace", "enable=arm_psci_call", "-trace", "enable=watchdog_perform_action",
               "-global", f"zero-boot-watch.timeout-ns={live.FIRST}", "-global",
               f"zero-boot-watch.interval-ns={live.INTERVAL}", "-global", f"zero-boot-watch.nonce={nonce}",
               "-action", "watchdog=reset")
    with tempfile.TemporaryDirectory() as tmp, cold_store.open_store(directory, shelf) as store:
        folder = Path(tmp).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        save._image(store, shelf, initial, 0 if fault else 3)
        control, peer = socket.socketpair()
        with control, peer, warm._machine(qemu, folder, disk, layout, image, tree, shelf, extra=options,
                                          journal=store, panel_peer=peer if fault else None) as vm:
            peer.close()
            row, result = _observe(*vm, folder, inputs, store, initial, blocks, seen, ops, nonce,
                                   control if fault else None)
        save._image(store, shelf, result, 3)
        trace = folder / "trace"
        if not 0 < trace.stat().st_size <= warm_trace.TRACE_LIMIT:
            raise RuntimeError("Invalid save trial trace size")
        io, boot = _trace(trace.read_bytes(), fault, ops, initial, blocks[:3] if fault else [])
        if identity != cold._identity(disk) or digest != stock._digest(disk):
            raise RuntimeError("Base changed")
        row["stock"].update(boot, base_unchanged=True)
        return dict(row, io=io, prior_sha256=hashlib.sha256(initial).hexdigest(),
                    after_sha256=hashlib.sha256(result).hexdigest()), result


def run(qemu):
    qemu = Path(qemu).resolve(strict=True)
    stock.layout.audit(stock_report=None, partition_report=None)
    layout, image, tree, iomem, plain = cold._reader(live_journal=True)
    shelf, initial = cold_store.prepare(plain)
    inputs = layout, image, tree, iomem, shelf
    blocks = retained_trial._blocks(cold_store.as_retained(shelf))
    with tempfile.TemporaryDirectory() as tmp:
        directory, seen = Path(tmp).resolve() / "progress", {}
        first, saved = _case(qemu, directory, inputs, initial, blocks, seen, True)
        second, reopened = _case(qemu, directory, inputs, saved, blocks, seen, False)
        if reopened != saved:
            raise RuntimeError("Reopening a confirmed page changed the journal")
    result = dict(simulation="passed", synthetic=True, hardware_ready=False, firmware="5.20.3",
                  temporary_boot="unverified", recovery="unverified", host_resets=0,
                  verified_backup_bytes=0, physical_fallback_verified=False, profile="sim-live-journal",
                  journal_bytes=cold_store.SIZE, page=2, bookmarks=1, generation=3, fault=first, reopen=second,
                  reader_sha256=hashlib.sha256(image).hexdigest())
    ref = json.loads((save.ROOT / "docs/zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
    check_result(result, ref)
    return result


def check_result(report, ref):
    if (report["profile"] != "sim-live-journal" or report["simulation"] != "passed"
            or report["synthetic"] is not True or report["hardware_ready"] is not False
            or report["host_resets"] or report["physical_fallback_verified"] is not False
            or report["verified_backup_bytes"] or report["temporary_boot"] != "unverified"
            or report["recovery"] != "unverified" or report["firmware"] != "5.20.3"
            or report["journal_bytes"] != cold_store.SIZE or report["generation"] != 3
            or (report["page"], report["bookmarks"]) != (2, 1)
            or not re.fullmatch("[a-f0-9]{64}", report["reader_sha256"])):
        raise RuntimeError("Wrong simulator profile, scope or progress")
    earlier = json.loads((save.ROOT / "docs/save-return.json").read_bytes())["cases"]["saved"]
    first, second = report["fault"], report["reopen"]
    if (any(first[key] != earlier[key] for key in ("prior_sha256", "after_sha256", "marked_frame"))
            or first["prior_sha256"] == first["after_sha256"] or first["marked_frame"] != second["marked_frame"]
            or not first["after_sha256"] == second["prior_sha256"] == second["after_sha256"]
            or not 0 < first["fault_ns"] < first["last_check_ns"] or second["fault_ns"] is not None):
        raise RuntimeError("Inconsistent frame, journal contents or fault timing")
    for row, fault, reads, writes in ((first, True, 18, 3), (second, False, 6, 0)):
        io = row["io"]
        if (row["frames"] != (4 if fault else 5) or row["guest_resets"] != 1
                or row["boot_model"] != dict(boot_area_bytes=4 << 20, in_memory=True)
                or row["linux_boot_areas"] != [4 << 20] * 2
                or row["stock"] != ref or not ref["dm0_mounted"] or not ref["base_unchanged"]
                or ref["user_store"] != "mounted" or ref["overlay_write_partitions"] != [10]
                or row["watchdog_events"] != int(fault) or row["armed_after_reset"] is not False
                or row["checks"] < 2 or row["stock_observed_ns"] <= live.INTERVAL
                or not live.FIRST + live.INTERVAL * (row["checks"] - 1 + int(fault))
                <= row["last_check_ns"] <= row["reset_ns"]
                or row["journal"] != dict(reads=reads, writes=writes, flushes=writes, resets=2, available=False)
                or io["hardware_ready"] is not False or io["snapshot_setup_writes"] != 2
                or io["msdc_mmio"] or io["guest_block_reads"] or io["guest_block_writes"]
                or io["touch_transfers"] <= 2 or io["journal_header_reads"] != 1
                or io["journal_reads"] != reads or io["journal_writes"] != writes
                or io["journal_write_bytes"] != 512 * writes or io["journal_torn"] is not False):
            raise RuntimeError("Invalid journal, reboot or Linux result")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", required=True)
    print(json.dumps(run(**vars(parser.parse_args())), indent=2))

