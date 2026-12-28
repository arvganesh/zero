"""Restart the ARM32 reader in six independent VMs sharing only a simulated journal."""
from contextlib import contextmanager
import json
import mmap
import os
from pathlib import Path
import signal
import socket
import subprocess
import tempfile
import time

from . import (cold_reader, cold_store, commit_trial, cross_display, entry_audit, high_trial,
               ram_shelf, retained_trial, slot_trial, usb_live)

# name, expected initial generation, writes attempted, injected device behavior
CASES = (
    ("first_cut", 0, [1], "cut"),
    ("saved", 0, [1, 2, 3], None),
    ("failed", 3, [4], "fail"),
    ("turn_cut", 3, [4], "cut"),
    ("repair", 3, [4, 5], None),
    ("reopen", 5, [], None),
)
INDEX, COMMAND = 0x110FF004, 0x110FF008


def _guard(qmp):
    check_media(qmp("query-block"))


def check_media(devices):
    if len(devices) != 1 or devices[0].get("qdev") != "/machine/journal":
        raise RuntimeError("Expected only the dedicated virtual journal")
    media = devices[0]["inserted"]
    if (media["drv"] != "raw" or media["ro"] or media["cache"]["no-flush"]
            or media["image"]["virtual-size"] != cold_store.SIZE or media["file"] != "/dev/fdset/1"):
        raise RuntimeError("Unexpected journal backing or flush behavior")


def _ops(books, generations, fault):
    # Require both copies at startup and before each commit. A successful
    # write requires a fresh read of both sectors before confirmation.
    ops = [(i, 1) for i in range(2 * books)]
    for gen in generations:
        ops.extend([(0, 1), (1, 1), ((gen - 1) % 2, 2)])
        if not fault:
            ops.extend([(0, 1), (1, 1)])
    return ops


def _image(store, shelf, expected):
    data = os.pread(store.fd, cold_store.SIZE + 1, 0)
    if data != expected:
        raise RuntimeError("Journal changed outside the expected sector or failed to flush")
    return cold_store.inspect(shelf, data)[0]["generation"]


def _counter(qmp, name):
    return qmp("qom-get", path="/machine/journal", property=name)


@contextmanager
def _launch(args, store, folder, fault=None):
    """Start an isolated reader paused, with read-only RAM observation."""
    trace = folder / "events"
    if fault:
        args += ["-global", f"amaro-journal.{fault}-write=1"]
    args += ["-display", "none", "-S", "-no-shutdown", "-qmp", "stdio",
             "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,")]
    uart, peer = socket.socketpair()
    with uart, peer, (folder / "ram").open("rb") as stream, mmap.mmap(
            stream.fileno(), 0, access=mmap.ACCESS_READ) as memory:
        args += ["-chardev", f"socket,id=uart,fd={peer.fileno()}", "-serial", "chardev:uart"]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
                              pass_fds=(*(store.fds if store else ()), peer.fileno())) as vm:
            peer.close()
            try:
                yield vm, uart, memory, trace
            finally:
                if vm.poll() is None:
                    vm.kill()
                    vm.wait(timeout=5)


def _case(qemu, reader, directory, case, image, blocks, frames):
    name, first, writes, fault = case
    books = int.from_bytes(reader.shelf[ram_shelf.HEADER+8:ram_shelf.HEADER+10], "little")
    ops = _ops(books, writes, fault)
    abrupt = name in ("first_cut", "saved", "turn_cut")
    with reader.boot(qemu, directory) as (args, store, folder, before):
        if _image(store, reader.shelf, image) != first:
            raise RuntimeError("Wrong initial checkpoint")
        with _launch(args, store, folder, fault) as (vm, uart, memory, trace):
            row, image = _observe(vm, uart, store, memory, folder, reader, before,
                                  case, image, blocks, frames, abrupt, ops)
            _check(memory, before, reader, "exit")
        if _image(store, reader.shelf, image) != row["final_generation"]:
            raise RuntimeError("Unexpected journal generation after VM exit")
        high_trial._trace(trace, row["screens"] + int(bool(fault)))
        actual = cross_display.register_writes(trace.read_bytes(), (INDEX, COMMAND))
        if actual != [write for i, op in ops for write in ((INDEX, i), (COMMAND, op))]:
            raise RuntimeError("Unexpected sector or command sequence")
        return row, image


def _check(memory, before, reader, stage):
    slot_trial._check(memory, before, reader.inputs, "absent", stage)
    if any(memory[slot_trial.BANK-slot_trial.RAM:slot_trial.BANK_END-slot_trial.RAM]):
        raise RuntimeError("Cold reader used the warm-reset journal")


def _observe(vm, uart, store, memory, folder, reader, before, case, image, blocks, frames,
             abrupt, ops):
    name, first, writes, fault = case
    monitor = entry_audit.Monitor(vm, seconds=20)
    qmp = monitor.command
    _guard(qmp)
    if qmp("query-status")["running"]:
        raise RuntimeError("VM ran before the initial checks")
    _check(memory, before, reader, "paused")
    uart.settimeout(8)
    console = commit_trial.Console(uart)
    qmp("cont")
    for token in (b"PASS EL0 translation", b"PASS ARM32 SVC", b"PASS AO5 timer=13000000",
                  f"PASS RAM shelf records={reader.records}\n".encode()):
        console.expect(token)
    if first:
        console.expect(f"JOURNAL recovered book=1 generation={first}\n".encode())
    console.screen(2 if first else 1, int(bool(first)), name="Home")
    _check(memory, before, reader, "home")
    screens = 0

    def capture(key, *, asleep=False):
        nonlocal screens
        result = high_trial._screen(qmp, memory, folder / "panel.ppm", asleep=asleep)
        screens += 1
        if result != frames.setdefault(key, result):
            raise RuntimeError(f"Page pixels changed on restart or wake in {name}")
        return result

    capture("home_mark" if first else "home_new")
    if first:
        usb_live.tap(qmp, 229, 504)
        console.screen(2, 1)
        capture("marked")
    generation = first
    for gen in writes:
        x, y, page, marks, screen = {
            1: (229, 504, 1, 0, "first"), 2: (1050, 850, 2, 0, "second"),
            3: (1174, 76, 2, 1, "marked"), 4: (1050, 850, 3, 1, "third"),
            5: (140, 850, 2, 1, "marked")
        }[gen]
        usb_live.tap(qmp, x, y)
        if fault:
            console.expect(b"JOURNAL unconfirmed book=1 reason=storage\n")
        else:
            console.expect(f"JOURNAL durable book=1 generation={gen}\n".encode())
            generation = gen
        console.screen(page, marks)
        capture(screen + ("_warning" if fault else ""))
        n = {None: 512, "cut": 64, "fail": 0}[fault]
        offset = 512 + 512 * ((gen - 1) % 2)
        image = image[:offset] + blocks[gen - 1][:n] + image[offset+n:]
        if _image(store, reader.shelf, image) != generation:
            raise RuntimeError("Incorrect on-disk progress after display")
    if name in ("repair", "reopen"):
        console.expect(b"POWER standby key\n", b"z")
        capture("standby", asleep=True)
        usb_live.tap(qmp, 1050, 850)
        console.expect(b"POWER resumed\n")
        capture("marked")
    _check(memory, before, reader, "wake")
    counters = {key: _counter(qmp, key) for key in ("reads", "writes", "flushes")}
    if counters != dict(reads=len(ops)-len(writes), writes=len(writes),
                        flushes=len(writes)-int(fault == "fail")):
        raise RuntimeError("Missing journal I/O or flush evidence")
    if abrupt:
        # No quit command, guest shutdown, state export or memory reload.
        vm.kill()
        if vm.wait(timeout=5) != -signal.SIGKILL:
            raise RuntimeError("Missing abrupt process termination")
    else:
        console.expect(b"DONE micro\n", b"q")
        while qmp("query-status")["status"] != "shutdown":
            time.sleep(.01)
        qmp("quit")
        if vm.wait(timeout=5):
            raise RuntimeError("Cold reader did not exit cleanly")
    if monitor.resets:
        raise RuntimeError("Unexpected warm reset during cold launch")
    return dict(**counters, initial_generation=first, final_generation=generation, screens=screens,
                abrupt_exit=abrupt, warning=bool(fault), partial_bytes=64 if fault == "cut" else 0), image


def run(qemu, tree, iomem, shelf, work):
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        root = Path(tmp).absolute()
        reader = cold_reader.Reader.build(root, tree, iomem, shelf)
        rom = reader.rom.read_bytes()
        blocks = retained_trial._blocks(cold_store.as_retained(reader.shelf))
        _, image = cold_store.prepare(shelf)
        frames, cases = {}, {}
        for case in CASES:
            try:
                cases[case[0]], image = _case(qemu, reader, root / "store", case, image,
                                              blocks, frames)
            except Exception as exc:
                exc.add_note("Cold journal case " + case[0])
                raise
            if reader.rom.read_bytes() != rom:
                raise RuntimeError("ROM changed across cold launches")
        if len(frames) != 9 or len({v["panel_y4"] for v in frames.values()}) != len(frames):
            raise RuntimeError("Missing, stale or indistinguishable display evidence")
        return dict(simulation="passed", hardware_ready=False, physical_power_loss_verified=False,
                    reader_sha256=reader.reader_sha256, records=reader.records, cases=cases,
                    cold_boots=len(cases), storage_bytes=len(image), mmc_events=0,
                    retained_bank_unchanged=True, final_generation=5, page=2, bookmarks=1,
                    wake_restored=True, matched_reopened_frame=True)


if __name__ == "__main__":
    import amaro
    _, metrics = amaro.room.fonts(amaro.OUT)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        root = Path(tmp)
        payload = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF, metrics, root))
        print(json.dumps(run(amaro.QEMU, amaro.LIVE_DTB.read_bytes(),
                             amaro.LIVE_DTB.with_name("iomem.txt").read_text(), payload, root),
                         indent=2))
