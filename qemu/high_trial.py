"""Run the relocated diskless reader in a fresh amaro32 simulator only."""
import hashlib
import json
import mmap
from pathlib import Path
import re
import socket
import struct
import subprocess
import tempfile
import time

from . import (commit_trial, cross_display, entry_audit, fault_record, handoff_trial, irq_map,
               ram_map, ram_shelf, readiness, usb_live)

RAM, LOW_END = ram_map.BANKS[0]
BASE, ENTRY = 0x46000000, 0x46008000
FRAMES, STAGING = 0x46800000, 0x47000000
FAULT = BASE - RAM + fault_record.OFFSET
IMG, TX, RX = 0x1400DF08, 0x1100019C, 0x110001A0
CONFLICTS = dict(trampoline=BASE, entry=ENTRY, fault=0x462FF000, stack=0x46300000,
                 frames=FRAMES, staging=STAGING, gap=0x47400000, touch=0x47A01000,
                 last_page=0x47DFF000, journal_first=0x49800000, journal_last=0x49807000)
PROTECTED = (
    (RAM, LOW_END), (ram_map.DTB, ram_map.DTB_LIMIT),
    (BASE, BASE + (2 << 20)),  # EL2 trampoline and immutable ARM32 image
    (ram_map.SHELF_START, ram_map.SHELF_START + ram_map.SHELF_SIZE),
    # A standard shelf must leave the opt-in retained journal untouched.
    (ram_map.RETAINED_START, ram_map.RETAINED_START + ram_map.RETAINED_SIZE),
)


def _stub(folder):
    """Move the QEMU-only EL2 entry as well. Leave the entire first bank free."""
    source = Path(__file__).with_name("entry32.rs")
    rs, ld, stub = folder / "stub.rs", folder / "stub.ld", folder / "stub"
    text, script = source.read_text(), source.with_suffix(".ld").read_text()
    old = "    mov x9, #0x40000000"
    if text.count(old) != 1 or script.count("0x40000000") != 1 or script.count("0x40008000") != 1:
        raise ValueError("Unexpected QEMU entry harness")
    rs.write_text(text.replace(old, f"    mov x9, #{BASE:#x}"))
    ld.write_text(script.replace("0x40000000", hex(BASE)).replace("0x40008000", hex(ENTRY)))
    entry_audit.compile_arm(rs, stub, ld, "aarch64-unknown-none")
    return stub


def _reserved(tree, address):
    """Add one page reservation in a disposable tree, leaving every node intact."""
    _, structure, strings, start = struct.unpack_from(">4I", tree, 4)
    ranges = list(ram_map.reservations(tree))
    raw = bytearray(tree)
    # The saved tree has slack after the string table. Reuse it so the
    # captured self-reservation shortfall stays exact. Small synthetic
    # trees have enough reserved space to grow by one reservation instead.
    string_size, = struct.unpack_from(">I", tree, 32)
    if len(raw) - strings - string_size >= 16:
        del raw[-16:]
    raw[start:start] = struct.pack(">QQ", address, 4096)
    struct.pack_into(">3I", raw, 4, len(raw), structure + 16, strings + 16)
    if list(ram_map.reservations(raw)) != [(address, 4096), *ranges]:
        raise ValueError("Invalid test reservation")
    return bytes(raw)


def _digest(memory, lo, hi):
    with memoryview(memory)[lo-RAM:hi-RAM] as data:
        if len(data) != hi - lo:
            raise RuntimeError("Truncated simulated memory")
        return hashlib.sha256(data).digest()


def _seed(memory):
    # Seed *before* QEMU loads any file. Even an old direct-entry stub or
    # zero-filled misplaced BSS must disturb the pattern in the first bank.
    chunk = 1 << 20
    for offset in range(0, LOW_END - RAM, chunk):
        memory[offset:offset+chunk] = bytes([0xA5 ^ (offset // chunk)]) * chunk
    return _digest(memory, RAM, LOW_END)


def _check(memory, expected):
    if fault_record.decode(memory[FAULT:FAULT + fault_record.SIZE]) is not None:
        raise RuntimeError("High reader reported a terminal fault")
    if tuple(_digest(memory, *span) for span in PROTECTED) != expected:
        raise RuntimeError("High reader modified a protected memory window")


def _loaded(memory, seed, layout, kernel, tree, shelf):
    for address, data in ((ram_map.DTB, tree), (ram_map.SHELF_START, shelf)):
        if memory[address-RAM:address-RAM+len(data)] != data:
            raise RuntimeError("Simulated DTB or RAM shelf differs from input")
    for segment in layout["segments"]:
        offset, size = segment["offset"], segment["file_size"]
        data = kernel[offset:offset + size] + bytes(segment["memory_size"] - size)
        if memory[segment["start"]-RAM:segment["end"]-RAM] != data:
            raise RuntimeError("Simulated ARM32 load differs from audited image")
    expected = seed, *(_digest(memory, *span) for span in PROTECTED[1:])
    _check(memory, expected)
    return expected


def _screen(qmp, memory, path, *, asleep=False, mdp=False):
    size = cross_display.SIZE
    start = FRAMES - RAM + (size if asleep else 0)
    frame = memory[start:start+size]
    if frame != memory[STAGING-RAM:STAGING-RAM+size]:
        raise RuntimeError("High reader frame missing from display DMA staging")
    output = 0x47400000 - RAM
    if mdp and frame != memory[output:output + size]:
        raise RuntimeError("High reader frame missing from MDP output")
    expected = frame if mdp else frame.translate(cross_display.Y4)
    deadline = time.monotonic() + 1
    while True:
        qmp("screendump", filename=str(path), format="ppm")
        pixels = cross_display.luminance(path.read_bytes())
        if pixels == expected or time.monotonic() >= deadline:
            return cross_display.compare_frame(frame, pixels, mdp=mdp)
        time.sleep(.02)


def _read(qmp, uart, memory, expected, folder, count, *, mdp=False, finish=True):
    console = commit_trial.Console(uart)
    for token in (b"PASS EL0 translation", b"PASS ARM32 SVC", b"PASS AO5 timer=13000000",
                  f"PASS RAM shelf records={count}\n".encode()):
        console.expect(token)
    reports = {}

    def frame(name):
        reports[name] = _screen(qmp, memory, folder / "screen.ppm", asleep=name == "standby", mdp=mdp)
        _check(memory, expected)

    console.screen(1, name="Home")
    frame("home")
    usb_live.tap(qmp, 229, 504)
    console.screen(1)
    frame("open")
    usb_live.tap(qmp, 1050, 850)
    console.screen(2)
    frame("next")
    usb_live.tap(qmp, 1174, 76)
    console.screen(2, 1)
    frame("marked")
    console.expect(b"POWER standby key\n", b"z")
    frame("standby")
    usb_live.tap(qmp, 1050, 850)
    console.expect(b"POWER resumed\n")
    frame("resumed")
    console.expect(b"ROOM Read page=2 size=1 dark=true marks=1 ", b"d")
    frame("night")
    if (reports["resumed"] != reports["marked"]
            or len({row["panel_y4"] for row in reports.values()}) != len(reports) - 1):
        raise RuntimeError("Stale high reader display or incorrect wake page")
    if finish:
        console.expect(b"DONE micro\n", b"q")
    return len(reports)


def _trace(path, screens):
    if readiness.trace_counts(path)["mmc"]:
        raise RuntimeError("High reader touched a simulated MMC controller")
    _display_trace(path.read_bytes(), screens)


def _display_trace(data, screens):
    if cross_display.register_writes(data, (IMG,)) != [(IMG, STAGING)] * screens:
        raise RuntimeError("Unexpected high reader display DMA address or submission count")
    writes = cross_display.register_writes(data, (TX, RX))
    pairs = len(writes) // 2
    # Chip identification alone uses two transfers. Require live contacts too.
    if pairs <= 2 or writes != [(TX, 0x47A01000), (RX, 0x47A01040)] * pairs:
        raise RuntimeError("Unexpected high reader touch DMA addresses or transfer count")


def _run(qemu, folder, layout, kernel, dtb, shelf, count):
    ram, trace = folder / "ram", folder / "trace"
    args = [qemu, "-machine", "amaro32,memory-backend=memory", "-accel", "tcg",
            "-nodefaults", "-no-reboot", "-no-shutdown", "-S", "-nic", "none",
            "-display", "none", "-qmp", "stdio", "-kernel", _stub(folder),
            "-object", "memory-backend-file,id=memory,size=1G,mem-path="
            + str(ram).replace(",", ",,") + ",share=on",
            "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,")]
    for name, data, address in (("reader.elf", kernel, None), ("tree.dtb", dtb, ram_map.DTB),
                                ("shelf.bin", shelf, ram_map.SHELF_START)):
        path = folder / name
        path.write_bytes(data)
        path.chmod(0o400)
        args += ram_shelf._loader(path, address)
    with ram.open("x+b") as stream:
        stream.truncate(1 << 30)
        with mmap.mmap(stream.fileno(), 0) as memory:
            seed = _seed(memory)
            screens = _observe(args, folder, memory, seed, layout, kernel, dtb, shelf, count)
    _trace(trace, screens)
    return screens


def _observe(args, folder, memory, seed, layout, kernel, dtb, shelf, count):
    uart, peer = socket.socketpair()
    with uart, peer:
        uart.settimeout(6)
        fd = peer.fileno()
        args += ["-chardev", f"socket,id=uart,fd={fd}", "-serial", "chardev:uart"]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              pass_fds=(fd,), bufsize=0) as vm:
            peer.close()
            try:
                monitor = entry_audit.Monitor(vm, seconds=30)
                qmp = monitor.command
                if qmp("query-block") or qmp("query-status")["running"]:
                    raise RuntimeError("Expected a paused diskless reader")
                if not re.search(rf"\bPC=0*{BASE:x}\b", monitor.regs()):
                    raise RuntimeError("Unexpected QEMU trampoline address")
                expected = _loaded(memory, seed, layout, kernel, dtb, shelf)
                qmp("cont")
                screens = _read(qmp, uart, memory, expected, folder, count)
                while qmp("query-status")["status"] != "shutdown":
                    time.sleep(.01)
                qmp("quit")
                if vm.wait(timeout=3) or monitor.resets:
                    raise RuntimeError("Unexpected high reader reset or simulator exit")
            finally:
                if vm.poll() is None:
                    vm.kill()
                    vm.wait(timeout=3)
    _check(memory, expected)
    return screens


def _admission(qemu, folder, layout, kernel, tree, shelf, iomem, count):
    # First run the same reader with the new page immediately beyond its
    # guard. A broken insertion must not count as successful rejections.
    control = _reserved(tree, 0x47E00000)
    checked = ram_map.validate(control, kernel, len(shelf), iomem=iomem, high=True)
    _run(qemu, folder, checked, kernel, control, shelf, count)
    path = folder / "conflict.dtb"
    args = [qemu, "-machine", "amaro32", "-accel", "tcg", "-nodefaults", "-no-reboot",
            "-kernel", folder / "stub", *ram_shelf._loader(folder / "reader.elf"),
            *ram_shelf._loader(path, ram_map.DTB),
            *ram_shelf._loader(folder / "shelf.bin", ram_map.SHELF_START)]
    for address in CONFLICTS.values():
        trial = _reserved(tree, address)
        ram_map._tree(trial)  # independently require valid reservation syntax
        try:
            ram_map.validate(trial, kernel, len(shelf), iomem=iomem, high=True)
        except ValueError as error:
            if "overlaps" not in str(error):
                raise
        else:
            raise RuntimeError("Host allowed a conflicting high reader reservation")
        path.write_bytes(trial)
        handoff_trial.observe(args, 7, layout["segments"][-1], high=True)
    return dict(control_page=0x47E00000, rejected=dict(CONFLICTS), code=7,
                mmio_events=0, writable_image_unchanged=True)


def run(qemu, dtb, iomem, shelf, work):
    """Exercise the shifted profile with an unmodified tree and fresh sample shelf."""
    import amaro
    tree, data = bytes(dtb), bytes(shelf)
    irq_map.validate(tree)
    atlas, _ = amaro.room.fonts(amaro.OUT)
    kernel = amaro.compile_micro("high-ram", atlas=atlas, offline=True)
    layout = ram_map.validate(tree, kernel, len(data), iomem=iomem, high=True)
    if (layout["segments"][0]["start"] != ENTRY or not layout["stock_linux"]
            or layout["stock_linux"]["kernel_overlaps"]):
        raise ValueError("High reader overlaps the saved Linux kernel or lacks map evidence")
    count = (len(data) - ram_shelf.HEADER) // ram_shelf.PAGE
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        root = Path(tmp).absolute()
        screens = _run(qemu, root, layout, kernel, tree, data, count)
        control = root / "admission"
        control.mkdir()
        admission = _admission(qemu, control, layout, kernel, tree, data, iomem, count)
    return dict(simulation="passed", hardware_ready=False, physical_ownership_verified=False,
                reader_sha256=hashlib.sha256(kernel).hexdigest(), entry=ENTRY, trampoline=BASE,
                protected_bank=dict(start=RAM, end=LOW_END, unchanged=True),
                mmc_events=0, resets=0, drives=0, fault_record_clear=True,
                kernel_overlaps=layout["stock_linux"]["kernel_overlaps"],
                display_staging=STAGING, touch_tx=0x47A01000, touch_rx=0x47A01040,
                records=count, screens=screens, page=2, bookmarks=1, wake_restored=True,
                admission=admission, retained=dict(layout["retained"], unchanged=True),
                outcome="read, bookmark, sleep, wake, exit")


if __name__ == "__main__":
    import amaro
    _, metrics = amaro.room.fonts(amaro.OUT)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        root = Path(tmp)
        payload = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF, metrics, root))
        print(json.dumps(run(amaro.QEMU, amaro.LIVE_DTB.read_bytes(),
                             amaro.LIVE_DTB.with_name("iomem.txt").read_text(), payload, root),
                         indent=2))
