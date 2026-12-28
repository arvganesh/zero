"""Compare the full, diskless Zero reader across two independent virtual boards."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time

from qemu import compare_bellatrix, entry_audit, ram_map, ram_shelf, readiness

SIZE = 1272 * 1696
Y4 = bytes((i >> 4) * 17 for i in range(256))
STEPS = (
    ("home", b"", "ROOM Home page=1"),
    ("read", (229, 504), "ROOM Read page=1"),
    ("next", (1050, 850), "ROOM Read page=2"),
    ("sleep", b"z", "POWER standby key"),
    ("wake", (1050, 850), "POWER resumed"),
    ("bookmark", (1174, 76), "ROOM Read page=2"),
    ("night", b"d", "ROOM Read page=2"),
    ("library", b"l", "ROOM Library books=3"),
    ("other", b"2", "ROOM Home page=1"),
    ("second", (229, 504), "ROOM Read page=1"),
)


def luminance(ppm):
    fmt, dimensions, depth, rgb = ppm.split(b"\n", 3)
    if (fmt, dimensions, depth) != (b"P6", b"1272 1696", b"255") or len(rgb) != 3 * SIZE:
        raise ValueError("Invalid 1272 x 1696 RGB screen")
    y = rgb[::3]
    if rgb[1::3] != y or rgb[2::3] != y:
        raise ValueError("Unexpected color on a monochrome panel")
    return y


def compare_frame(frame, pixels, *, mdp):
    if len(frame) != SIZE or len(set(frame)) < 3:
        raise ValueError("Empty or invalid guest luminance frame")
    expected = frame if mdp else frame.translate(Y4)
    if pixels != expected:
        raise ValueError("Screen differs from the submitted luminance plane")
    return dict(y8=hashlib.sha256(frame).hexdigest(),
                panel_y4=hashlib.sha256(pixels.translate(Y4)).hexdigest())


def register_writes(trace, registers):
    writes = []
    for row in trace.splitlines():
        if not row.startswith(b"memory_region_ops_write "):
            continue
        match = re.search(rb"addr 0x([0-9a-fA-F]+) value 0x([0-9a-fA-F]+) size (\d+)", row)
        if not match:
            raise RuntimeError("Malformed display trace")
        address = int(match[1], 16)
        if address in registers:
            if not row.startswith(b"memory_region_ops_write cpu 0 ") or match[3] != b"4":
                raise RuntimeError("Unexpected DMA register access")
            writes.append((address, int(match[2], 16)))
    return writes


def check_sources(trace, count, *, mdp, translated=False):
    """Require every frame to use the dedicated DMA window on each model."""
    if translated and mdp:
        raise ValueError("The translated amaro32 model has no MDP")
    expected = [(0x1400df08, 0x88000000 if translated else 0x41000000)]
    if mdp:
        expected = [(0x1400df08, 0x41400000), (0x15007f00, 0x41000000), (0x1500af00, 0x41400000)]
    writes = register_writes(trace, (0x1400df08, 0x15007f00, 0x1500af00))
    if count <= 0 or writes != expected * count:
        raise RuntimeError("Unexpected display DMA buffer or submission count")


def observe(args, folder, *, mdp, translated=False):
    if any(opt in args for opt in ("-drive", "-blockdev", "-sd")):
        raise ValueError("Diskless comparison cannot use a disk")
    trace = folder / ("mdp.log" if mdp else "reference.log")
    frame, screen = folder / "plane.raw", folder / "panel.ppm"
    records = ((folder / "shelf.bin").stat().st_size - ram_shelf.HEADER) // ram_shelf.PAGE
    reports = {}
    counters = {}
    current = "startup"

    uart, guest = socket.socketpair()
    uart.settimeout(5)
    with uart, guest, uart.makefile("rb") as console:
        fd = guest.fileno()
        cmd = [*args, "-display", "none", "-nic", "none", "-qmp", "stdio",
               "-chardev", f"socket,id=uart,fd={fd}", "-serial", "chardev:uart",
               "-trace", f"enable=memory_region_ops_*,file={str(trace).replace(',', ',,')}"]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              pass_fds=(fd,), bufsize=0) as vm:
            guest.close()

            def expect(prefix):
                try:
                    line = console.readline().decode().strip()
                except TimeoutError as exc:
                    raise TimeoutError(f"No guest event for {current}, expected {prefix}") from exc
                if not line.startswith(prefix):
                    raise RuntimeError(f"{current} expected {prefix}, got {line!r}")
                return line

            def read_plane(address):
                qmp("pmemsave", val=address, size=SIZE, filename=str(frame.absolute()))
                return frame.read_bytes()

            try:
                qmp = entry_audit.Monitor(vm, seconds=40).command
                if qmp("query-block"):
                    raise RuntimeError("Unexpected virtual storage in display test")
                for prefix in ("PASS EL0 translation", "PASS ARM32 SVC", "PASS AO5 timer=13000000",
                               f"PASS RAM shelf records={records}"):
                    expect(prefix)
                for current, key, prefix in STEPS:
                    if isinstance(key, tuple):
                        x, y = key
                        for pressed in (True, False):
                            qmp("input-send-event", events=[
                                {"type": "abs", "data": {"axis": "x", "value": x*32767//1272}},
                                {"type": "abs", "data": {"axis": "y", "value": y*32767//1696}},
                                {"type": "btn", "data": {"button": "left", "down": pressed}},
                            ])
                    elif key:
                        uart.sendall(key)
                    line = expect(prefix)
                    if current == "bookmark" and "marks=1" not in line:
                        raise RuntimeError("Bookmark missing")
                    if current == "night" and "dark=true" not in line:
                        raise RuntimeError("Night mode failed")
                    if current in ("other", "second") and "book=2" not in line:
                        raise RuntimeError("Wrong book opened")
                    data = read_plane(0x40800000 + (SIZE if current == "sleep" else 0))
                    if read_plane(0x41000000) != data:
                        raise RuntimeError(f"Staged DMA image differs from {current} frame")
                    if mdp and read_plane(0x41400000) != data:
                        raise RuntimeError(f"MDP output does not match {current} frame")
                    end = time.monotonic() + 1
                    expected = data if mdp else data.translate(Y4)
                    while True:
                        qmp("screendump", filename=str(screen.absolute()), format="ppm")
                        pixels = luminance(screen.read_bytes())
                        if pixels == expected or time.monotonic() >= end:
                            break
                        time.sleep(.03)
                    try:
                        reports[current] = compare_frame(data, pixels, mdp=mdp)
                    except ValueError as error:
                        raise RuntimeError(f"{current}: {error}") from error
                if reports["next"] != reports["wake"] or len({v["y8"] for v in reports.values()}) != len(STEPS)-1:
                    raise RuntimeError("Wrong wake frame or a stale display")
                if mdp:
                    for name in ("mdp-writebacks", "mdp-writeback-failures", "scanout-read-failures",
                                 "scanout-refreshes", "pipeline-triggers", "waveform-triggers"):
                        counters[name] = qmp("qom-get", path="/machine/soc/hwtcon", property=name)
                    if (counters["mdp-writebacks"] < len(STEPS) or counters["mdp-writeback-failures"]
                            or counters["scanout-read-failures"] or counters["scanout-refreshes"] < len(STEPS)):
                        raise RuntimeError("Incomplete display transfer")
                qmp("quit")
                if vm.wait(timeout=4):
                    raise RuntimeError("Guest failed to exit")
            finally:
                if vm.poll() is None:
                    vm.kill()
    activity = readiness.trace_counts(trace)
    if activity["mmc"]:
        raise RuntimeError("Guest accessed the virtual card controller")
    check_sources(trace.read_bytes(), len(STEPS), mdp=mdp, translated=translated)
    return reports, counters


def bellatrix_args(folder, second_qemu, *, power=False):
    import amaro
    profile = "bellatrix-power" if power else "ram-shelf,bellatrix-mdp"
    kernel = amaro.compile_micro(profile, atlas=amaro.OUT / "room.atlas", offline=True)
    image = folder / "mdp.elf"
    image.write_bytes(kernel)
    tree, shelf = folder / "tree.dtb", folder / "shelf.bin"
    iomem = amaro.LIVE_DTB.with_name("iomem.txt")
    saved = iomem.read_text() if iomem.is_file() and iomem.stat().st_size <= 1 << 20 else None
    layout = ram_map.validate(tree.read_bytes(), kernel, shelf.stat().st_size,
                              bellatrix=True, power=power, iomem=saved)
    overlap = ([o for o in layout["stock_linux"]["kernel_overlaps"] if o["guest"] == "MDP output and padding"]
               if layout["stock_linux"] else None)
    launcher = folder / "test.dtb"
    compare_bellatrix.launcher(launcher)
    second = [second_qemu, "-M", "mt8113-bellatrix4,board=amaro,device-profile=production",
              "-m", "1G", "-accel", "tcg", "-nodefaults", "-no-reboot", "-bios", launcher,
              *ram_shelf._loader(image), *ram_shelf._loader(tree, ram_map.DTB),
              *ram_shelf._loader(shelf, ram_map.SHELF_START)]
    return second, kernel, overlap


def run(folder, second_qemu):
    import amaro
    args = amaro.reading_room(folder, amaro.LIVE_DTB, amaro.DEMO_SHELF, ram_shelf=True)
    reference, _ = observe(args, folder, mdp=False)
    second, kernel, overlap = bellatrix_args(folder, second_qemu)
    measured, counters = observe(second, folder, mdp=True)
    if reference != measured:
        raise RuntimeError("Reader frames differ between AO5 and Bellatrix")
    return dict(hardware_ready=False, comparison="passed", screens=len(measured),
                staged_frames_checked=2 * len(measured), staging_address=0x41000000,
                mmc_events=0, frames=measured, bellatrix=counters, mdp_stock_overlap=overlap,
                touch_steps=[step for step, key, _ in STEPS if isinstance(key, tuple)],
                reader_sha256=hashlib.sha256((folder/"reader.elf").read_bytes()).hexdigest(),
                mdp_sha256=hashlib.sha256(kernel).hexdigest())


def main():
    import amaro
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True, help="Independent Bellatrix4 QEMU binary")
    opts = parser.parse_args()
    amaro.OUT.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        print(json.dumps(run(Path(tmp), opts.qemu), indent=2))


if __name__ == "__main__":
    main()
