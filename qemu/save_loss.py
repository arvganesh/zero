"""Exercise unavailable reading progress during five simulated returns to Linux.

Generate the progress file, shelves, RAM and stock disks in private temporary
directories. The optional screenshots show only generated sample pages.
"""
import argparse
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import random
import re
import sys
import tempfile

from . import (cold_store, cold_trial, guest_return as guest, high_trial as high,
               live_return as live, power_return as power, ram_shelf, retained_trial,
               save_return as save, stock_geometry as stock, stock_return as cold,
               warm_return as warm, warm_trace, watch_return as watch)

# The return confirmation and Restart count as separate display submissions.
CASES = {"absent": 12, "unbound": 12, "foreign": 12, "denied": 14, "reopen": 11}
UNAVAILABLE = [f"JOURNAL unavailable book={n}".encode() for n in range(1, 4)]
RECOVERED = b"JOURNAL recovered book=1 generation=3"
REFUSED = b"JOURNAL unconfirmed book=1 reason=storage"


def _shelves(plain):
    bound, empty = cold_store.prepare(plain)
    if int.from_bytes(bound[save.BOOK_COUNT:save.BOOK_COUNT+2], "little") != 3:
        raise ValueError("Expected three generated books")
    # An otherwise valid legacy checkpoint requests a dark, reordered shelf.
    # The monitored reader may not select this alternate writer.
    legacy = bytearray(plain)
    off = ram_shelf.HEADER + 128
    legacy[off:off+14] = b"INKSAVE1" + bytes((1, 0, 0, 2, 1, 0))
    # Keep the first book identical and change just the last cover. The
    # per-edition key still matches, but the whole-shelf identity must not.
    other = bytearray(plain)
    other[-ram_shelf.PAGE] ^= 1
    foreign, _ = cold_store.prepare(cold_store._sealed(other))
    if foreign[off+16:off+20] == empty[8:12]:
        raise ValueError("Expected immediate disagreement in the first identity word")
    blocks = retained_trial._blocks(cold_store.as_retained(bound))
    if retained_trial._blocks(cold_store.as_retained(foreign)) != blocks:
        raise ValueError("Unexpected change to the first edition")
    image = empty[:512] + blocks[2] + blocks[1] + empty[1536:]
    state = cold_store.inspect(bound, image)[0]
    if (state["generation"], state["page"], state["saved"]) != (3, 2, 1):
        raise RuntimeError("Missing bookmarked page in generated progress")
    shelves = dict(absent=bytes(plain), unbound=cold_store._sealed(legacy), foreign=foreign,
                   denied=bound, reopen=bound)
    return shelves, image, blocks[3]


def _capture(reader, directory, name):
    if directory is None:
        return
    path = reader.path.with_name("screen.png")
    reader.qmp("screendump", filename=str(path), format="png")
    with (directory / (name + ".png")).open("xb") as output:
        output.write(path.read_bytes())


def _drive(reader, mon, case, power_trial, records):
    matched = case in ("denied", "reopen")
    denied = case == "denied"
    events = [RECOVERED] if matched else list(UNAVAILABLE)
    for prefix in (b"PASS EL0 translation", b"PASS ARM32 SVC", b"PASS AO5 timer=13000000"):
        reader.console.expect(prefix)
    reader.line(f"PASS RAM shelf records={records}".encode())
    for event in events:
        reader.line(event)
    reader.console.screen(2 if matched else 1, int(matched), name="Home")
    reader.show("initial")
    reader.tap((229, 504))
    reader.console.screen(2 if matched else 1, int(matched))
    reader.show("open")
    if case != "reopen":
        reader.tap((1050, 850))
        if denied:
            reader.line(REFUSED)
            events.append(REFUSED)
            reader.frames += 1  # Page submission before the failed save and redraw.
        reader.console.screen(3 if matched else 2, int(matched))
        reader.show("turned")
        if denied:
            reader.tap((140, 850))
            reader.console.screen(2, 1)
            reader.show("warning")
    key = "warning" if denied else "open" if matched else "turned"
    page = live._pixels(reader.memory)
    if denied:
        _capture(reader, power_trial.images, "save-disabled")
    power_trial.exercise(mon, reader, key)
    if live._pixels(reader.memory) != page:
        raise RuntimeError("Wake changed the page")
    reader.tap((90, 73))
    reader.console.screen(2, int(matched), name="Home")
    reader.show("initial" if case == "reopen" else "home")
    home = live._pixels(reader.memory)
    reader.tap(guest.BUTTON)
    reader.line(b"RETURN confirm")
    reader.show("confirm")
    dialog = live._pixels(reader.memory)
    live._check_dialog(dialog, home, dialog)
    if denied:
        _capture(reader, power_trial.images, "unsaved-restart")
    live._wait(mon, 2)
    reader.console.quiet(.05)
    return events, page, dialog


def _observe(vm, uart, memory, folder, inputs, case, nonce, store, owner, initial, ops, trial):
    layout, kernel, tree, _, shelf = inputs
    mon = (save.Monitor if store else watch.Monitor)(vm, seconds=50)
    wire = warm.Wire(uart)
    overlay = mon.checkpoint("prelaunch")
    geometry = stock._boot_model(mon.command, 4)
    watch._initial(mon.counters())

    def checked(retired=True):
        if store is None:
            return None
        save._image(store, owner, initial, 3)
        return mon.journal(retired=retired, ops=ops, denied=case == "denied")

    if store:
        mon.journal(retired=False, ops=[])
        save._image(store, owner, initial, 3)
    if memory[watch.SLOT:live.PULSE+16] != watch._words(nonce) + bytes(16):
        raise RuntimeError("Missing clean start")
    warm._firmware(folder, memory)
    warm._select_once(memory)
    seed = high._digest(memory, high.RAM, high.LOW_END)
    protected = high._loaded(memory, seed, layout, kernel, tree, shelf)
    reader = guest.Reader(mon, wire, folder, memory, protected)
    records = (len(shelf) - ram_shelf.HEADER) // ram_shelf.PAGE
    mon.command("cont")
    expected, page, dialog = _drive(reader, mon, case, trial, records)
    checked(False)
    high._check(memory, protected)
    offset = live.ram_map.RETAINED_START - high.RAM
    if any(memory[offset:offset + live.ram_map.RETAINED_SIZE]):
        raise RuntimeError("Unexpected warm journal use")
    row = save._return(vm, mon, reader, wire, folder, overlay, CASES[case], False, True, geometry,
                       checked, lambda a, b: save._serial(a, b, expected, False, 4))
    return row, page, dialog


def _trial(qemu, folder, disk, inputs, case, owner, initial, store, fourth, images):
    layout, kernel, tree, _, shelf = inputs
    nonce = random.randrange(2, watch.MASK)
    trial = power.Trial(case, images, steps=(0, 2, 0))
    extra = ["-trace", "enable=arm_psci_call", "-trace", "enable=watchdog_perform_action",
             "-global", f"zero-boot-watch.timeout-ns={live.FIRST}", "-global",
             f"zero-boot-watch.interval-ns={live.INTERVAL}", "-global", f"zero-boot-watch.nonce={nonce}",
             "-action", "watchdog=reset", *trial.trace_args()]
    ops, writes = [], []
    if case == "denied":
        extra.extend(["-global", "amaro-journal.fail-write=1"])
        ops, writes = cold_trial._ops(3, [4], "fail"), [fourth]
    elif case == "reopen":
        ops = cold_trial._ops(3, [], None)
    with warm._machine(qemu, folder, disk, layout, kernel, tree, shelf, extra=extra, journal=store) as vm:
        row, page, dialog = _observe(*vm, folder, inputs, case, nonce, store, owner, initial, ops, trial)
    if store:
        save._image(store, owner, initial, 3)
    trace = folder / "trace"
    if not 0 < trace.stat().st_size <= warm_trace.TRACE_LIMIT:
        raise RuntimeError("Unexpected trace size")
    io, boot = trial.validate(trace.read_bytes(), CASES[case], watchdog=False, ops=ops, writes=writes,
                              initial=initial if store else None, loss=None if case == "reopen" else case)
    row["stock"].update(boot)
    return dict(row, io=io, page_sha256=hashlib.sha256(page).hexdigest()), page, dialog


def _case(qemu, path, inputs, case, owner, initial, fourth, images=None):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        media = nullcontext() if case == "absent" else cold_store.open_store(path, owner)
        with media as store:
            row, page, dialog = _trial(qemu, folder, disk, inputs, case, owner, initial, store, fourth, images)
        if cold._identity(disk) != identity or stock._digest(disk) != digest:
            raise RuntimeError("Base disk changed")
        row["stock"]["base_unchanged"] = True
        return row, page, dialog


def _region(image, x, y, width, height):
    if len(image) != 1272 * 1696:
        raise RuntimeError("Incomplete reader frame")
    return b"".join(image[r*1272+x:r*1272+x+width] for r in range(y, y+height))


def _changes(a, b, bounds, *, stride=1272):
    x, y, w, h = bounds
    changes = 0
    for index, (before, after) in enumerate(zip(a, b, strict=True)):
        if before != after:
            if not x <= index % stride < x + w or not y <= index // stride < y + h:
                raise RuntimeError("Unexpected change outside the status text")
            changes += 1
    if changes == 0:
        raise RuntimeError("Missing warning")
    return changes


def run(qemu, *, verbose=False, images=None):
    stock.layout.audit(stock_report=None, partition_report=None)
    qemu = Path(qemu).resolve(strict=True)
    if images is not None:
        images = Path(images)
        images.mkdir(mode=0o700)
    inputs = cold._reader(live_power=True)
    shelves, image, fourth = _shelves(inputs[-1])
    rows, pages, prompts = {}, {}, {}
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp).resolve() / "generated"
        directory.mkdir(mode=0o700)
        path = directory / cold_store.NAME
        with path.open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(image)
        original = path.stat()
        for case in CASES:
            try:
                row, page, dialog = _case(qemu, directory, (*inputs[:-1], shelves[case]),
                                          case, shelves["reopen"], image, fourth, images)
                now = path.stat()
                if (not os.path.samestat(original, now) or original.st_mtime_ns != now.st_mtime_ns
                        or original.st_ctime_ns != now.st_ctime_ns or path.read_bytes() != image):
                    raise RuntimeError("The generated checkpoint changed")
                pages[case] = page
                prompts[case] = _region(dialog, 140, 558, 992, 580)
                rows[case] = dict(row, dialog_sha256=hashlib.sha256(prompts[case]).hexdigest())
                if verbose:
                    print(f"Checked {case} through stock mounts", file=sys.stderr, flush=True)
            except Exception as exc:
                exc.add_note("Storage loss trial " + case)
                raise
    if (not pages["absent"] == pages["unbound"] == pages["foreign"]
            or len({prompts[k] for k in CASES if k != "reopen"}) != 1):
        raise RuntimeError("Unexpected difference between storage warnings")
    caption = _changes(pages["denied"], pages["reopen"], (300, 30, 440, 90))
    message = _changes(prompts["denied"], prompts["reopen"], (5, 288, 982, 55), stride=992)
    report = dict(simulation="passed", synthetic=True, hardware_ready=False, firmware="5.20.3",
                  recovery="unverified", temporary_boot="unverified", verified_backup_bytes=0,
                  physical_power_loss_verified=False, profile="sim-live-power", journal_bytes=len(image),
                  initial_generation=3, final_generation=3, journal_unchanged=True, host_resets=0,
                  reader_sha256=hashlib.sha256(inputs[1]).hexdigest(), cold_launches=len(rows),
                  caption_pixels=caption, prompt_pixels=message, frames=sum(r["frames"] for r in rows.values()),
                  cases=rows)
    docs = save.ROOT / "docs"
    control = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
    check_result(report, control, json.loads((docs / "standby-return.json").read_bytes()))
    return report


def check_result(report, control, reference):
    """Compare fresh stock, journal, watchdog and display observations."""
    cases = report["cases"]
    if (report["simulation"] != "passed" or report["synthetic"] is not True
            or report["profile"] != "sim-live-power" or report["firmware"] != "5.20.3"
            or report["hardware_ready"] is not False or report["physical_power_loss_verified"] is not False
            or report["temporary_boot"] != "unverified" or report["recovery"] != "unverified"
            or report["host_resets"] or report["verified_backup_bytes"]
            or report["journal_bytes"] != cold_store.SIZE or report["journal_unchanged"] is not True
            or report["initial_generation"] != 3 or report["final_generation"] != 3
            or set(cases) != set(CASES) or report["cold_launches"] != 5 or report["frames"] != 61
            or not re.fullmatch("[0-9a-f]{64}", report["reader_sha256"])):
        raise RuntimeError("Unexpected loss rehearsal scope")
    if (control["base_unchanged"] is not True or control["overlay_write_partitions"] != [10]
            or control["dm0_mounted"] is not True or control["user_store"] != "mounted"
            or control["partitions"] != 10 or control["init_started"] is not True):
        raise RuntimeError("Incomplete stock control")
    standard = reference["cases"]["reopen"]
    images = standard["io"]["standby_sha256"]
    pages = {k: row["page_sha256"] for k, row in cases.items()}
    dialogs = {k: row["dialog_sha256"] for k, row in cases.items()}
    if (not pages["absent"] == pages["unbound"] == pages["foreign"] or len(set(pages.values())) != 3
            or pages["reopen"] != standard["marked_frame"]
            or len({dialogs[k] for k in cases if k != "reopen"}) != 1
            or dialogs["reopen"] == dialogs["absent"]
            or any(not re.fullmatch("[0-9a-f]{64}", v) for v in (*pages.values(), *dialogs.values()))
            or not 0 < report["caption_pixels"] <= 440 * 90 or not 0 < report["prompt_pixels"] <= 982 * 55):
        raise RuntimeError("Missing storage warning or changed bookmark")
    for name, frames in CASES.items():
        row = cases[name]
        io = row["io"]
        reads = {"denied": 8, "reopen": 6}.get(name, 0)
        writes = int(name == "denied")
        expected = None if name == "absent" else dict(reads=reads, writes=writes, resets=2,
                                                      flushes=0, available=False)
        if (row["journal"] != expected or io["journal_reads"] != reads or io["journal_writes"] != writes
                or io["journal_header_reads"] != int(name != "absent")
                or io.get("journal_identity_probes") != {"foreign": 3, "denied": 4, "reopen": None}.get(name, 0)
                or io["journal_write_bytes"] or io["journal_torn"] is not False
                or io["snapshot_setup_writes"] != 2 or io["guest_block_reads"] or io["guest_block_writes"]
                or io["msdc_mmio"] or io["hardware_ready"] is not False):
            raise RuntimeError("Unexpected storage access in " + name)
        if (row["boot_model"] != dict(boot_area_bytes=4194304, in_memory=True)
                or row["linux_boot_areas"] != [4194304]*2 or row["stock"] != control
                or row["guest_resets"] != 1 or row["watchdog_events"] or row["armed_after_reset"] is not False
                or row["stock_observed_ns"] <= live.INTERVAL or not 2 <= io["checks_while_charging"] <= row["checks"]
                or not live.FIRST + (row["checks"] - 1)*live.INTERVAL <= row["last_check_ns"] <= row["reset_ns"]):
            raise RuntimeError("Unexpected return to stock in " + name)
        if (row["frames"] != frames or io["touch_transfers"] != {"denied": 14, "reopen": 10}.get(name, 12)
                or io["cover_restores"] != 3 or io["standby_sha256"] != {k: images[k] for k in ("unplugged", "charging")}
                or io["pmic_reads"] != 18 or io["pmic_writes"] or io["pmic_samples"] != 3
                or io["pmic_tx"] != power.PAGE or io["pmic_rx"] != power.PAGE + 64 or io["pmic_rx_bytes"] != 24
                or io["input_history"] != [0, 1, 0] or io["charger_history"] != [0, 1, 0]
                or io["thermistor_history"] != [0]*3):
            raise RuntimeError("Unexpected display, touch or power in " + name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", required=True, type=Path)
    parser.add_argument("--screens", type=Path, help="New directory for two simulated warning screens")
    args = parser.parse_args()
    print(json.dumps(run(args.qemu, verbose=True, images=args.screens), indent=2))
