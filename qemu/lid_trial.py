"""Check in-memory Hall and touch inputs on the isolated Bellatrix4 guest."""
import argparse
import hashlib
import json
import mmap
from pathlib import Path
import re
import socket
import subprocess
import tempfile

from . import (commit_trial, compare_bellatrix, entry_audit, handoff_trial, high_trial as high, lid_map,
               ram_map, ram_shelf, readiness, usb_live, watch_return, wrot_trial)


def _run(vm, uart, channel, memory, folder, count):
    qmp = entry_audit.Monitor(vm, seconds=35).command
    if qmp("query-block") or qmp("query-status")["running"]:
        raise RuntimeError("Expected stopped, diskless simulation")
    console = commit_trial.Console(uart)
    frames = []

    def now():
        return qmp("qom-get", path=watch_return.PATH, property="now-ns")

    def level(high):
        # Local socketpair connected only to this disposable machine.
        channel.write(b"set_irq_in /machine/soc/gpio gpio-in 14 " + (b"1" if high else b"0") + b"\n")
        if channel.readline(128).strip() != b"OK":
            raise RuntimeError("Virtual Hall line unavailable")

    def screen(asleep=False):
        frame = high._screen(qmp, memory, folder / "panel.ppm", asleep=asleep, mdp=True)
        frames.append(frame["y8"])
        return frame

    def quiet(ns):
        until = now() + ns
        while now() < until:
            try:
                console.quiet(.01)
            except RuntimeError as e:
                raise RuntimeError("Unexpected reader output during a quiet lid interval") from e

    def room(prefix, key=b""):
        line = console.line(key)
        if line.startswith(b"INKSAVE1 0 "):
            line = console.line()
        if not line.startswith(prefix):
            raise RuntimeError(f"Expected {prefix!r}, saw {line[:26]!r}")
        return screen()

    level(False)
    qmp("cont")
    for prefix in (b"PASS EL0", b"PASS ARM32", b"PASS AO5", f"PASS RAM shelf records={count}".encode()):
        console.expect(prefix)
    room(b"ROOM Home page=1")
    original = room(b"ROOM Read page=1", b"r")
    # UART cover characters cannot stand in for a sensor transition.
    uart.sendall(b"{}")
    quiet(310_000_000)
    start = now()
    level(True)
    console.expect(b"POWER standby cover\n")
    first_ns = now() - start
    standby = screen(True)
    usb_live.tap(qmp, 1050, 850)
    uart.sendall(b"}n")
    quiet(350_000_000)
    if high._screen(qmp, memory, folder / "panel.ppm", asleep=True, mdp=True) != standby:
        raise RuntimeError("Covered screen changed")
    level(False)
    console.expect(b"POWER resumed\n")
    if screen() != original:
        raise RuntimeError("Wake changed the page")
    # An unstable close cancels when the input goes low. The next high
    # within the recent-open interval needs its own full delay.
    level(True)
    quiet(50_000_000)
    uart.sendall(b"n")
    quiet(50_000_000)
    level(False)
    quiet(400_000_000)
    start = now()
    level(True)
    quiet(2_650_000_000)
    console.expect(b"POWER standby cover\n")
    recent_ns = now() - start
    if screen(True) != standby:
        raise RuntimeError("Changed cover frame")
    level(False)
    console.expect(b"POWER resumed\n")
    if screen() != original:
        raise RuntimeError("Page changed after bounce")
    usb_live.tap(qmp, 1050, 850)
    room(b"ROOM Read page=2")
    console.expect(b"DONE micro\n", b"q")
    if vm.wait(timeout=5) or console.pending or uart.recv(1):
        raise RuntimeError("Unexpected exit after lid trial")
    return dict(frames=frames, normal_ns=first_ns, recent_ns=recent_ns)


def _session(args, folder, memory, count):
    uart, guest = socket.socketpair()
    host, peer = socket.socketpair()
    uart.settimeout(12)
    host.settimeout(3)
    with uart, guest, host, peer, host.makefile("rwb", buffering=0) as channel:
        cmd = [*args, "-S", "-display", "none", "-nic", "none", "-qmp", "stdio",
               "-chardev", f"socket,id=uart,fd={guest.fileno()}", "-serial", "chardev:uart",
               "-chardev", f"socket,id=wire,fd={peer.fileno()}", "-qtest", "chardev:wire",
               "-qtest-log", "/dev/null"]
        with subprocess.Popen(cmd, pass_fds=(guest.fileno(), peer.fileno()), bufsize=0,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as vm:
            guest.close()
            peer.close()
            try:
                return _run(vm, uart, channel, memory, folder, count)
            finally:
                if vm.poll() is None:
                    vm.kill()
                    vm.wait(timeout=5)


MUTATIONS = (
    ("controller", lid_map.PCTL, "reg", 4, 0x10006000),
    ("window", lid_map.PCTL, "reg", 12, 0x2000),
    ("regmap", lid_map.PINS, "mediatek,pctl-regmap", 0, 12),
    ("provider", lid_map.HALL, "hall_int_n", 0, 23),
    ("pin", lid_map.HALL, "hall_int_n", 4, 15),
    ("flags", lid_map.HALL, "hall_int_n", 8, 1),
    ("mux", lid_map.HALL_STATE + "/pins_int", "pinmux", 0, 0xf00),
    ("group", lid_map.HALL, "pinctrl-0", 0, 0x62),
    ("driver", lid_map.HALL, "compatible", 5, b"t"),
    ("polarity", lid_map.HALL, "enable-active-high", 0, None),
)


def _admission(folder, tree, layout):
    import amaro
    offsets = {}
    ram_map._nodes(tree, offsets=offsets)
    high._stub(folder)
    dtb = folder / "bad.dtb"
    args = [amaro.QEMU, "-machine", "amaro32", "-accel", "tcg", "-nodefaults", "-no-reboot",
            "-kernel", folder / "stub", *ram_shelf._loader(folder / "reader.elf"),
            *ram_shelf._loader(dtb, ram_map.DTB),
            *ram_shelf._loader(folder / "shelf", ram_map.SHELF_START)]
    rejected = {}
    for label, path, key, delta, change in MUTATIONS:
        start = offsets[path, key] + delta
        if change is None:
            # Remove this empty property alone using three FDT_NOP tokens.
            start -= 12
            change = (4).to_bytes(4, "big") * 3
        if type(change) is int:
            change = change.to_bytes(4, "big")
        candidate = tree[:start] + change + tree[start + len(change):]
        try:
            lid_map.validate(candidate)
        except ValueError:
            pass
        else:
            raise RuntimeError("Unexpected valid lid variant: " + label)
        dtb.write_bytes(candidate)
        handoff_trial.observe(args, 7, layout["segments"][-1], high=True)
        rejected[label] = 7
    return dict(rejected=rejected, mmio_events=0, writable_image_unchanged=True)


def _route(raw):
    # Only a read-only input page and the two owned bits of EINT port 0.
    hall, touch, gpio, eint = 1 << 14, 1 << 15, 0x10005000, 0x1000b000
    history, pending = [], []
    masks = changes = touches = 0
    latched = False
    sequence = [(0xc0, touch), (0xc0, hall), (0x400, hall), (0x180, hall),
                (0x400, hall | touch), (0x1c0, touch), (0x380, touch)]
    for line in raw.splitlines():
        m = wrot_trial.ACCESS.fullmatch(line)
        if m is None:
            raise ValueError("Invalid model trace")
        address, value = int(m[3], 16), int(m[4], 16)
        if address & ~4095 not in (gpio, eint):
            continue
        if m[2] != b"0" or m[5] != b"4":
            raise ValueError("Wrong reader CPU or access width")
        if pending:
            if m[1] != b"write" or (address - eint, value) != pending.pop(0):
                raise ValueError("Incorrect Hall acknowledgement or trigger")
        elif address == gpio and m[1] == b"read":
            high_level = bool(value & hall)
            if not history or high_level != history[-1]:
                history.append(high_level)
            pending = [(0x380 if high_level else 0x340, hall), (0x40, hall)]
        elif address in (eint, eint + 0x400) and m[1] == b"read":
            if address == eint and value & hall:
                changes += 1
        elif m[1] == b"write" and sequence:
            if (address - eint, value) != sequence.pop(0):
                raise ValueError("Mismatched EINT setup")
        elif m[1] == b"write" and address == eint + 0x40 and value == touch:
            touches += 1
        elif (m[1] == b"write" and value == hall | touch
              and address == eint + (0xc0 if latched else 0x100)):
            latched = not latched
            masks += int(latched)
        else:
            raise ValueError("Unexpected GPIO or EINT operation")
    if (sequence or pending or latched or masks < 10 or touches != 4 or changes != 6
            or history != [False, True, False, True, False, True, False]):
        raise ValueError("Incomplete lid and touch trace")
    return dict(gpio_writes=0, hall_interrupts=changes, touch_reports=touches, shared_waits=masks)


def check_result(report):
    frames = report["frames"]
    if (report["simulation"] != "passed" or report["profile"] != "sim-lid"
            or report["synthetic"] is not True or report["hardware_ready"] is not False
            or report["physical_wake_verified"] is not False or report["recovery"] != "unverified"
            or report["temporary_boot"] != "unverified" or report["mmc_events"]
            or not 250_000_000 <= report["normal_ns"] < 1_000_000_000
            or not 3_000_000_000 <= report["recent_ns"] < 4_000_000_000
            or len(frames) != 7 or len(set(frames)) != 4
            or not frames[1] == frames[3] == frames[5] or frames[2] != frames[4]
            or any(not re.fullmatch("[0-9a-f]{64}", v) for v in [*frames, report["reader_sha256"]])
            or report["route"]["gpio_writes"] or report["route"]["hall_interrupts"] != 6
            or report["route"]["touch_reports"] != 4 or report["route"]["shared_waits"] < 10
            or report["admission"] != dict(rejected={m[0]: 7 for m in MUTATIONS}, mmio_events=0,
                                           writable_image_unchanged=True)):
        raise RuntimeError(f"Incomplete virtual lid trial: {report}")


def run(qemu):
    import amaro
    tree = amaro.LIVE_DTB.read_bytes()
    iomem = amaro.LIVE_DTB.with_name("iomem.txt").read_text()
    amaro.OUT.mkdir(parents=True, exist_ok=True)
    atlas, metrics = amaro.room.fonts(amaro.OUT)
    reader = amaro.compile_micro("sim-lid", atlas=atlas, offline=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        folder = Path(tmp).resolve()
        books = amaro.room.shelf(amaro.DEMO_SHELF, metrics, folder)
        shelf = ram_shelf.pack(books)
        layout = ram_map.validate(tree, reader, len(shelf), iomem=iomem, high=True, bellatrix=True, lid=True)
        if layout["stock_linux"]["kernel_overlaps"]:
            raise RuntimeError("Named Linux kernel overlap")
        launcher = folder / "launcher"
        compare_bellatrix.launcher(launcher, high=True)
        trace, ram = folder / "trace", folder / "ram"
        args = [str(Path(qemu).resolve(strict=True)), "-M",
                "mt8113-bellatrix4,board=amaro,device-profile=production,memory-backend=memory",
                "-m", "1G", "-accel", "tcg", "-nodefaults", "-no-reboot", "-bios", launcher,
                "-object", "memory-backend-file,id=memory,size=1G,mem-path="
                + str(ram).replace(",", ",,") + ",share=on",
                "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,")]
        for name, contents, addr in (("reader.elf", reader, None), ("tree", tree, ram_map.DTB),
                                     ("shelf", shelf, ram_map.SHELF_START)):
            (folder / name).write_bytes(contents)
            args += ram_shelf._loader(folder / name, addr)
        admission = _admission(folder, tree, layout)
        with ram.open("x+b") as stream:
            stream.truncate(1 << 30)
            with mmap.mmap(stream.fileno(), 0) as memory:
                result = _session(args, folder, memory, len(books))
        if not 0 < trace.stat().st_size <= 8 << 20:
            raise RuntimeError("Missing or oversized sensor trace")
        if readiness.trace_counts(trace)["mmc"]:
            raise RuntimeError("Unexpected card traffic")
        wrot_trial.check_order(trace.read_bytes(), 7, replay=False)
        report = dict(**result, admission=admission, route=_route(trace.read_bytes()),
                      simulation="passed", profile="sim-lid", synthetic=True, hardware_ready=False,
                      recovery="unverified", temporary_boot="unverified", physical_wake_verified=False,
                      mmc_events=0, reader_sha256=hashlib.sha256(reader).hexdigest())
        check_result(report)
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))

