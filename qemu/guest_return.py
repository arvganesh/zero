"""Test an explicit in-reader return to archived Linux in Bellatrix4 only.

A temporary model handoff selects the reader once. The guest alone may
request reset. The Mac checks input, screen contents, PSCI, QMP and disk I/O.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import tempfile
import time

from . import (commit_trial, guest_trace, high_trial as high, idle_card, ram_shelf,
               stock_geometry as stock, stock_return as cold, usb_live, warm_return as warm,
               warm_trace)

BUTTON = (704, 828)
CANCEL = (414, 1008)
RESTART = (859, 1008)
CONFIRMED = b"RETURN confirmed\n"


class Monitor(warm.Monitor):
    armed = False
    finished = False

    def command(self, name, /, **args):
        if name == "system_reset":
            raise RuntimeError("This test never requests a host reset")
        return super().command(name, **args)

    def event(self, answer):
        if answer.get("event") == "RESET":
            if (not self.armed or self.resets or
                    answer.get("data") != {"guest": True, "reason": "guest-reset"}):
                raise RuntimeError("Expected a single requested guest reset")
            self.resets += 1
        elif (self.finished and answer.get("event") == "SHUTDOWN"
              and answer.get("data") == {"guest": False, "reason": "host-qmp-quit"}):
            return
        elif answer.get("event") in ("WATCHDOG", "GUEST_PANICKED", "SHUTDOWN"):
            raise RuntimeError("Unexpected VM event")


class Reader:
    def __init__(self, mon, wire, folder, memory, protected):
        self.console = commit_trial.Console(wire)
        self.qmp = mon.command
        self.memory = memory
        self.protected = protected
        self.path = folder / "panel.ppm"
        self.seen = {}
        self.frames = 0

    def show(self, name, *, asleep=False):
        frame = high._screen(self.qmp, self.memory, self.path, asleep=asleep, mdp=True)
        high._check(self.memory, self.protected)
        if frame != self.seen.setdefault(name, frame):
            raise RuntimeError("Frame changed after cancelling or waking")
        if len({item["y8"] for item in self.seen.values()}) != len(self.seen):
            raise RuntimeError("A new screen repeated a previous frame")
        self.frames += 1

    def tap(self, point):
        usb_live.tap(self.qmp, *point)

    def line(self, expected, key=b""):
        if self.console.line(key) != expected + b"\n":
            raise RuntimeError("Unexpected user-interface response")

    def begin(self, shelf):
        count = (len(shelf) - ram_shelf.HEADER) // ram_shelf.PAGE
        for prefix in (b"PASS EL0 translation", b"PASS ARM32 SVC", b"PASS AO5 timer=13000000",
                       f"PASS RAM shelf records={count}\n".encode()):
            self.console.expect(prefix)
        self.console.screen(1, name="Home")
        self.show("home")
        self.tap(BUTTON)
        self.line(b"RETURN confirm")
        self.show("confirm")

    def exercise(self, *, standby=None):
        self.tap(CANCEL)
        self.line(b"RETURN cancelled")
        self.console.screen(1, name="Home")
        self.show("home")
        for point, page, marks, name in (((229, 504), 1, 0, "open"), ((1050, 850), 2, 0, "page"),
                                         ((1174, 76), 2, 1, "marked")):
            self.tap(point)
            self.console.screen(page, marks)
            self.show(name)
        self.console.expect(b"ROOM Read page=2 size=1 dark=true marks=1 ", b"d")
        self.show("night")
        self.tap((90, 73))
        home = b"ROOM Home page=2 size=1 dark=true marks=1 "
        self.console.expect(home)
        self.show("home-dark")
        self.tap(BUTTON)
        self.line(b"RETURN confirm")
        self.show("confirm-dark")
        self.line(b"POWER standby key", b"z")
        self.show("sleep", asleep=True)
        if standby is not None:
            standby(self)
        # Press directly over Restart on wake. It must not count as consent.
        self.tap(RESTART)
        self.line(b"POWER resumed")
        self.line(b"RETURN cancelled")
        self.frames += 1  # standby restores slot 0 before sending CANCEL
        self.console.expect(home)
        self.show("home-dark")
        self.tap(BUTTON)
        self.line(b"RETURN confirm")
        self.show("confirm-dark")
        self.console.quiet(.1)


def _serial(data, *, boot_mib=8, stop_at_loop=False):
    if data.count(CONFIRMED) != 1:
        raise RuntimeError("Missing or repeated explicit return")
    zero, linux = data.split(CONFIRMED)
    actions = [line for line in zero.splitlines() if line.startswith(b"RETURN ")]
    if (actions != [b"RETURN confirm", b"RETURN cancelled", b"RETURN confirm",
                    b"RETURN cancelled", b"RETURN confirm"]
            or zero.count(b"PASS ARM32 SVC") != 1 or zero.count(b"POWER resumed") != 1
            or b"U-Boot" in zero or stock.MOUNT in zero or b"Linux version" in zero
            or any(word in data for word in (b"ERROR display unconfirmed", b"DONE micro"))
            or any(word in linux for word in (b"ROOM ", b"RETURN ", b"PASS ARM32"))
            or linux.count(stock.MOUNT) != int(not stop_at_loop) or linux.count(stock.LOOP) != 1):
        raise RuntimeError("Invalid guest return console sequence")
    return stock._serial(linux, True, boot_mib=boot_mib, stop_at_loop=stop_at_loop)


def _start(vm, uart, folder, memory, layout, image, tree, shelf, *, monitor=Monitor):
    mon = monitor(vm, seconds=45)
    wire = warm.Wire(uart)
    overlay = mon.checkpoint("prelaunch")
    warm._firmware(folder, memory)
    warm._select_once(memory)
    seed = high._digest(memory, high.RAM, high.LOW_END)
    protected = high._loaded(memory, seed, layout, image, tree, shelf)
    reader = Reader(mon, wire, folder, memory, protected)
    mon.command("cont")
    reader.begin(shelf)
    return mon, wire, overlay, reader


def _confirm(mon, reader, folder, *, standby=None):
    if standby is None:
        reader.exercise()
    else:
        reader.exercise(standby=standby)
    warm._firmware(folder, reader.memory)
    warm._panel(mon.command, folder, reader.frames, "confirmed-prompt")
    if mon.resets or not mon.command("query-status")["running"]:
        raise RuntimeError("Early reset or stopped guest")
    mon.armed = True
    reader.tap(RESTART)
    mon.deadline = time.monotonic() + 10
    while not mon.resets:
        mon.event(mon.message())
    mon.command("trace-event-set-state", name="memory_region_ops_*", enable=False)
    if not mon.command("query-status")["running"]:
        raise RuntimeError("Guest needed host resume")
    mon.deadline = time.monotonic() + 60


def _observe(vm, uart, folder, memory, layout, image, tree, shelf):
    mon, wire, overlay, reader = _start(vm, uart, folder, memory, layout, image, tree, shelf)
    _confirm(mon, reader, folder)
    data = warm._wait_stock(mon, wire, folder, overlay)
    serial = _serial(data)
    mon.finished = True
    mon.command("quit")
    if vm.wait(timeout=5) or mon.resets != 1:
        raise RuntimeError("Unexpected emulator exit")
    return serial, reader.frames + 1  # include the final Restarting frame


def _trial(qemu, folder, disk, layout, image, tree, shelf):
    with warm._machine(qemu, folder, disk, layout, image, tree, shelf,
                       extra=("-trace", "enable=arm_psci_call")) as (vm, uart, memory):
        serial, frames = _observe(vm, uart, folder, memory, layout, image, tree, shelf)
    trace = folder / "trace"
    if not 0 < trace.stat().st_size <= warm_trace.TRACE_LIMIT:
        raise RuntimeError("Missing or oversized guest trace")
    io, linux = guest_trace.validate(trace.read_bytes(), frames)
    return dict(stock=dict(**serial, **linux), frames=frames, io=io)


def _quit(qemu, folder, disk, layout, image, tree, shelf):
    # Same guest, same prompt, but normal quit must still power off.
    with warm._machine(qemu, folder, disk, layout, image, tree, shelf,
                       extra=("-trace", "enable=arm_psci_call")) as (vm, uart, memory):
        mon, wire, _, reader = _start(vm, uart, folder, memory, layout, image, tree, shelf)
        reader.line(b"DONE micro", b"q")
        shutdown = mon.message()
        if (shutdown.get("event") != "SHUTDOWN"
                or shutdown.get("data") != {"guest": True, "reason": "guest-shutdown"}
                or mon.resets or vm.wait(timeout=5) or CONFIRMED in wire.data):
            raise RuntimeError("Normal quit failed to power off")
    trace = folder / "trace"
    if not 0 < trace.stat().st_size <= warm_trace.TRACE_LIMIT:
        raise RuntimeError("Invalid shutdown trace size")
    return _quit_trace(trace.read_bytes())


SHUTDOWN = b"runstate_set current_run_state 9 (running) new_state 11 (shutdown)\n"


def _quit_trace(raw):
    stream = io.BytesIO(raw)
    setup = stream.readline(512) + stream.readline(512)
    if stream.readline(512) != warm_trace.START:
        raise RuntimeError("Missing normal boot")
    first = stream.tell()
    for row in stream:
        call = guest_trace.CALL.fullmatch(row)
        if call:
            if call[1] != b"84000008" or not row.endswith(b"cpuid=0x0\n"):
                raise RuntimeError("Unexpected PSCI operation on quit")
            break
    else:
        raise RuntimeError("No guest poweroff")
    zero = setup + raw[first:stream.tell()-len(row)]
    if stream.read() != SHUTDOWN:
        raise RuntimeError("Unexpected events after poweroff")
    idle = idle_card.validate(zero)
    idle["touch_transfers"] = cold._check_dma(zero, 2, expected=2)
    return dict(poweroff=True, guest_resets=0, frames=2, io=idle)


def _run(qemu, args, *, quit_only):
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        exercise = _quit if quit_only else _trial
        result = exercise(qemu, folder, disk, *args)
        if cold._identity(disk) != identity or stock._digest(disk) != digest:
            raise RuntimeError("Base disk changed")
        if quit_only:
            result["base_unchanged"] = True
        else:
            result["stock"]["base_unchanged"] = True
        return result


def run(qemu):
    stock.layout.audit(stock_report=None, partition_report=None)
    qemu = Path(qemu).resolve(strict=True)
    layout, image, tree, _, shelf = cold._reader(guest_return=True)
    args = layout, image, tree, shelf
    control = _run(qemu, args, quit_only=True)
    trial = _run(qemu, args, quit_only=False)
    if trial["frames"] != 14:
        raise RuntimeError("Unexpected display transaction count")
    return dict(simulation="passed", synthetic=True, hardware_ready=False, recovery="unverified",
                temporary_boot="unverified", verified_backup_bytes=0, firmware="5.20.3",
                user_area_bytes=stock.SIZE, reader_sha256=hashlib.sha256(image).hexdigest(),
                profile="sim-stock-return", automatic_fallback_verified=False,
                quit_control=control, guest_resets=1, host_resets=0, reset="PSCI SYSTEM_RESET",
                same_overlay=True, cancelled_to_same_home=True, wake_cancelled_restart=True,
                last_page=2, bookmarks=1, **trial)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
