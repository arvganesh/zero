"""Exercise Zero's native front-light controls in two fresh, headless amaro32 VMs."""
import hashlib
import json
import mmap
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import time

from . import (cold_reader, cold_trial, commit_trial, cross_display, entry_audit, frontlight,
               high_trial, light_profile, ram_shelf, usb_live)

DAY, NIGHT = (17, 14), (5, 21)
SAVED = 0x5a400000 | DAY[0] | DAY[1] << 5 | NIGHT[0] << 10 | NIGHT[1] << 15


def _capture(qmp, memory, path, light, asleep=False):
    """Check the complete RGB surface independently against guest Y8 and DMA."""
    level, warmth = light
    output, = struct.unpack_from("<I", memory, frontlight.HIGH)
    if output != (0x5a4c0000 | level | warmth << 8):
        raise RuntimeError("Unexpected guest front-light output")
    size = cross_display.SIZE
    start = high_trial.FRAMES - high_trial.RAM + (size if asleep else 0)
    staging = high_trial.STAGING - high_trial.RAM
    frame = memory[start:start + size]
    if frame != memory[staging:staging + size] or min(frame) >= 32 or max(frame) < 224:
        raise RuntimeError("Missing guest ink or display DMA mismatch")
    # Quantize to the retained Y4 panel, then scale each component of the
    # selected paper white. RGB transformation belongs to the display alone.
    white = [(160 * (24 - level) * 24 + level * (255 * (24 - warmth) + amber * warmth)
              + 288) // 576 for amber in (255, 224, 183)]
    planes = [frame.translate(bytes(((i >> 4) * c + 7) // 15 for i in range(256)))
              for c in white]
    deadline = time.monotonic() + 1
    while True:
        qmp("screendump", filename=str(path), format="ppm")
        fmt, dimensions, depth, rgb = path.read_bytes().split(b"\n", 3)
        if (fmt, dimensions, depth) != (b"P6", b"1272 1696", b"255") or len(rgb) != 3 * size:
            raise RuntimeError("Unexpected front-light panel geometry")
        if all(rgb[i::3] == plane for i, plane in enumerate(planes)):
            return hashlib.sha256(frame).digest()
        if time.monotonic() >= deadline:
            raise RuntimeError("Rendered RGB disagrees with guest ink and light")
        time.sleep(.02)


def _exercise(vm, uart, memory, folder, reader, before, restart, frames):
    monitor = entry_audit.Monitor(vm, seconds=30)
    qmp = monitor.command
    cold_trial._guard(qmp)
    if qmp("query-status")["running"]:
        raise RuntimeError("Reader started before checks")
    cold_trial._check(memory, before, reader, "paused")
    console = commit_trial.Console(uart)
    screens = 0

    def capture(light, name=None, *, dark=False, asleep=False):
        nonlocal screens
        digest = _capture(qmp, memory, folder / "panel.ppm", light, asleep)
        screens += 1
        settings, = struct.unpack_from("<I", memory, frontlight.HIGH + 4)
        pair = (settings >> (10 if dark else 0)) & 1023
        if not light_profile.valid(settings) or (not asleep and pair != (light[0] | light[1] << 5)):
            raise RuntimeError("Active light setting disagrees with confirmed panel")
        # Type includes the numeric light summary. Reading and Home ink
        # should remain identical when changing only the light.
        key = name, dark, light if name == "Type" else None
        if name and frames.setdefault(key, digest) != digest:
            raise RuntimeError(f"Guest ink changed on returning to {name}")

    def tap(x, y):
        usb_live.tap(qmp, x, y)

    def room(name, light, *, dark=False, generation=None):
        if generation:
            console.expect(f"JOURNAL durable book=1 generation={generation}\n".encode())
        mode = str(dark).lower()
        console.expect(f"ROOM {name} page=1 size=1 dark={mode} marks=0 ".encode())
        capture(light, name, dark=dark)

    def adjust(x, y, light, *, dark=False):
        tap(x, y)
        mode = str(dark).lower()
        console.expect(f"LIGHT brightness={light[0]} warmth={light[1]} dark={mode}\n".encode())
        capture(light, dark=dark)

    qmp("cont")
    for token in (b"PASS EL0 translation", b"PASS ARM32 SVC", b"PASS AO5 timer=13000000",
                  f"PASS RAM shelf records={reader.records}\n".encode()):
        console.expect(token)
    if restart:
        console.expect(b"JOURNAL recovered book=1 generation=2\n")
        room("Home", NIGHT, dark=True)
    else:
        room("Home", (24, 0))
    cold_trial._check(memory, before, reader, "home")
    if not restart:
        adjust(539, 68, (24, 0))       # Home sun
        adjust(1010, 1204, (8, 12))    # Bedtime
        adjust(260, 1204, (0, 12))     # Off preserves warmth
        adjust(636, 1204, (24, 0))     # Daylight
        adjust(796, 550, (17, 0))
        adjust(700, 865, DAY)
        tap(636, 1540)
        room("Home", DAY)
        tap(229, 504)
        room("Read", DAY, generation=1)
        tap(1000, 74)
        room("Type", DAY)
        tap(1120, 1030)
        room("Type", (8, 12), dark=True, generation=2)
        adjust(636, 1198, (8, 12), dark=True)
        adjust(444, 550, (6, 12), dark=True)
        adjust(132, 550, (5, 12), dark=True)
        adjust(892, 865, (5, 20), dark=True)
        adjust(1130, 865, NIGHT, dark=True)
        tap(636, 1540)
        room("Type", NIGHT, dark=True)
        tap(92, 68)
    else:
        tap(229, 504)
    room("Read", NIGHT, dark=True)
    if restart:
        adjust(678, 74, NIGHT, dark=True)
        tap(92, 68)
        room("Read", NIGHT, dark=True)
        tap(1000, 74)
        room("Type", NIGHT, dark=True)
        tap(1120, 1030)
        room("Type", DAY, generation=3)
        tap(92, 68)
        room("Read", DAY)
    else:
        console.expect(b"POWER standby key\n", b"z")
        capture((0, 0), asleep=True)
        tap(1050, 850)
        console.expect(b"POWER resumed\n")
        capture(NIGHT, "Read", dark=True)
    cold_trial._check(memory, before, reader, "wake")
    writes = 1 if restart else 2
    if any(cold_trial._counter(qmp, key) != writes for key in ("writes", "flushes")):
        raise RuntimeError("Front-light control changed the edition journal")
    console.expect(b"DONE micro\n", b"q")
    while qmp("query-status")["status"] != "shutdown":
        time.sleep(.01)
    qmp("quit")
    if vm.wait(timeout=5) or monitor.resets:
        raise RuntimeError("Unexpected reader exit or reset")
    return screens


def _boot(qemu, reader, profile, restart, frames):
    with reader.boot(qemu, profile) as (args, store, folder, before):
        ram, trace = folder / "ram", folder / "trace"
        uart, peer = socket.socketpair()
        with (uart, peer, ram.open("rb") as stream, mmap.mmap(
                stream.fileno(), 0, access=mmap.ACCESS_READ) as memory,
              frontlight.watch(ram, profile, reader.light, high=True)):
            args += ["-display", "none", "-S", "-no-shutdown", "-qmp", "stdio",
                     "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,"),
                     "-chardev", f"socket,id=uart,fd={peer.fileno()}", "-serial", "chardev:uart"]
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
                                  pass_fds=(*store.fds, peer.fileno())) as vm:
                peer.close()
                try:
                    count = _exercise(vm, uart, memory, folder, reader, before, restart, frames)
                finally:
                    if vm.poll() is None:
                        vm.kill()
                        vm.wait(timeout=5)
            cold_trial._check(memory, before, reader, "exit")
        high_trial._trace(trace, count)
        return count


def run(root, tree, iomem, plain):
    """Keep only the private profile between boots. Return no user or book data."""
    import amaro
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp).resolve()
        profile = work / "profile"
        profile.mkdir(mode=0o700)
        frames, total, digest = {}, 0, None
        for restart in (False, True):
            word = light_profile.load(profile)
            if word != (SAVED if restart else light_profile.DEFAULT):
                raise RuntimeError("Unexpected initial light profile")
            with tempfile.TemporaryDirectory(dir=work) as build:
                reader = cold_reader.Reader.build(Path(build), tree, iomem, plain, light=word)
                if restart and digest != reader.reader_sha256:
                    raise RuntimeError("Reader changed across cold boots")
                digest = reader.reader_sha256
                total += _boot(amaro.QEMU, reader, profile, restart, frames)
            if light_profile.load(profile) != SAVED:
                raise RuntimeError("Day or night light settings were lost")
        return dict(simulation="passed", hardware_ready=False, reader_sha256=digest,
                    records=reader.records, cold_boots=2, rgb_frames=total, standby_off=True,
                    wake_restored=True, independent_modes=True, profile_reopened=True, mmc_events=0)


if __name__ == "__main__":
    import amaro
    _, metrics = amaro.room.fonts(amaro.OUT)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        root = Path(tmp)
        plain = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF, metrics, root))
        print(json.dumps(run(root, amaro.LIVE_DTB.read_bytes(),
                             amaro.LIVE_DTB.with_name("iomem.txt").read_text(), plain), indent=2))
