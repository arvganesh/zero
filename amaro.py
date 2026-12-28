#!/usr/bin/env python3
"""Build and run Zero's AO5 development machine with a local RAM shelf or generated card."""
import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
import signal
import fcntl
import sqlite3
import tempfile
import socket
import subprocess
import struct

import run
from qemu import battery, book_image, boot_fit, fault_record, native_image, persistence, room

QEMU = os.environ.get("AMARO_QEMU", "qemu/qemu-system-aarch64")
TARGET = Path(os.environ.get("CARGO_TARGET_DIR", "target"))
OUT = TARGET / "amaro"
# Keep the guest's native panel resolution and touch coordinates. Scale only
# the Mac view, with interpolation for small text and a visible host pointer.
COCOA = "cocoa,zoom-to-fit=on,zoom-interpolation=on,show-cursor=on"


LIVE_DTB = Path("../pw7-diagnostics/live/hardware.dtb")


def compile_micro(features, *, atlas=None, arm32=True, offline=False):
    """Hold a project lock until Cargo's shared output is in private memory."""
    triple = "armv7a-none-eabi" if arm32 else "aarch64-unknown-none"
    env = dict(os.environ, CARGO_TARGET_DIR=str(TARGET.absolute()))
    if atlas:
        env["INKLAB_ATLAS"] = str(atlas.absolute())
    TARGET.mkdir(parents=True, exist_ok=True)
    with (TARGET / ".zero-micro.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        subprocess.run(["cargo", "build", "--locked", *(["--offline"] if offline else []),
                        "--release", "--bin", "micro", "--target", triple, "--features", features],
                       check=True, env=env)
        data = (TARGET / triple / "release/micro").read_bytes()
    # External Cargo invocations don't honor our lock. Reject mixed profiles
    # before publishing any ELF, even if an unrelated build won that race.
    if arm32:
        mask = {"amaro": 1, "amaro-reader": 3, "amaro-book": 7, "ao5-inspect": 7, "reading-room": 15,
                "ko-service": 31, "kernel-check,amaro-book": 39, "ram-shelf": 143,
                "amaro-iova": 143, "high-ram": 143, "sim-read-only": 143, "sim-journal": 143, "bellatrix-mdp": 71, "ram-shelf,bellatrix-mdp": 207,
                "high-ram,bellatrix-mdp": 207, "sim-stock-return": 207, "sim-toprgu": 207, "sim-boot-watch": 207, "sim-live-watch": 207,
                "sim-live-journal": 207, "sim-live-power": 207, "sim-lid": 207,
                "bellatrix-power": 207, "bellatrix-usb": 207, "bellatrix-reader": 207, "bellatrix-cable": 207}[features]
        marker = native_image.MARKER
        live_power = features == "sim-live-power"
        power = features in ("bellatrix-power", "bellatrix-reader", "bellatrix-cable") or live_power
        live_journal = features == "sim-live-journal" or live_power
        store = features == "sim-journal" or live_journal
        live_watch = features == "sim-live-watch" or live_journal
        boot_watch = features == "sim-boot-watch" or live_watch
        toprgu = features == "sim-toprgu"
        stock_return = features == "sim-stock-return" or boot_watch or toprgu
        read_only = features == "sim-read-only"
        lid = features == "sim-lid"
        high = read_only or lid or features in ("high-ram", "sim-journal", "high-ram,bellatrix-mdp") or stock_return
        if (data.count(marker) != 1 or marker + bytes([mask]) not in data or
                data.count(b"ZERO-USB-ECM") != int(features in ("bellatrix-usb", "bellatrix-reader", "bellatrix-cable")) or
                data.count(b"ZERO-CABLE-RO") != int(features == "bellatrix-cable") or
                data.count(b"ZERO-GPT-RO") != int(features == "ao5-inspect") or
                data.count(b"ZERO-PMIC-RO") != int(power) or
                data.count(native_image.LIVE_POWER_MARKER) != int(live_power) or
                data.count(native_image.LIVE_POWER_WORDS) != int(live_power) or
                data.count(native_image.LID_MARKER) != int(lid) or
                data.count(native_image.HIGH_MARKER) != int(high) or
                data.count(native_image.SNAPSHOT_MARKER) != int(read_only) or
                data.count(native_image.STORE_MARKER) != int(store) or
                data.count(native_image.RETURN_MARKER) != int(stock_return) or
                (native_image.RETURN_CONFIRMATION in data) != stock_return or
                data.count(native_image.RGU_MARKER) != int(toprgu) or
                data.count(native_image.RGU_WORDS) != int(toprgu) or
                data.count(native_image.BOOT_WATCH_MARKER) != int(boot_watch) or
                data.count(native_image.BOOT_WATCH_WORDS) != int(boot_watch) or
                data.count(native_image.LIVE_WATCH_MARKER) != int(live_watch) or
                data.count(native_image.LIVE_WATCH_WORDS) != int(live_watch) or
                data.count(native_image.LIVE_JOURNAL_MARKER) != int(live_journal) or
                data.count(native_image.TRANSLATED) != int(features == "amaro-iova")):
            raise ValueError(f"Unexpected ARM32 build profile for {features}")
        if high:
            native_image.audit(data, ram_shelf=True, high=True, store=store, read_only=read_only,
                               bellatrix=features == "high-ram,bellatrix-mdp" or stock_return or lid, lid=lid,
                               stock_return=stock_return, boot_watch=boot_watch, live_watch=live_watch,
                               live_journal=live_journal, power=power, live_power=live_power, toprgu=toprgu)
    return data


def publish(path, data):
    # Readers see either complete version when two launches share a cache.
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        stage = Path(tmp) / path.name
        stage.write_bytes(data)
        stage.replace(path)


def compile_stub(path, args):
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        stage = Path(tmp) / path.name
        subprocess.run([*args, "-o", stage], check=True)
        stage.replace(path)


def build(reader, arm32=True, dtb=LIVE_DTB, *, book=False, rom=False, atlas=None, ko=False,
          kernel_check=False, paired=False, ram_shelf=False, translated=False):
    if translated and not ram_shelf:
        raise ValueError("Translated DMA requires the diskless ARM32 profile")
    if ram_shelf and (not book or not atlas or ko or rom or kernel_check or paired):
        raise ValueError("A RAM shelf requires the direct native reading room")
    if kernel_check and (not book or rom or atlas or ko):
        raise ValueError("Kernel diagnostics require the direct ARM32 card build")
    if rom and not book:
        raise ValueError("The card boot test uses the ARM32 book reader")
    if book and not (reader and arm32):
        raise ValueError("Storage requires the ARM32 reader")
    if translated:
        features, name = "amaro-iova", "iova"
    elif ram_shelf:
        features, name = "ram-shelf", "ram"
    elif kernel_check:
        features, name = "kernel-check,amaro-book", "check"
    elif ko:
        features, name = "ko-service", "ko"
    elif atlas:
        features, name = "reading-room", "room"
    elif book:
        features, name = "amaro-book", "book"
    elif reader:
        features, name = "amaro-reader", "demo"
    else:
        features, name = "amaro", "bench"
    data = compile_micro(features, atlas=atlas, arm32=arm32)
    kernel = OUT / (name + ("-arm32.elf" if arm32 else "-arm64.elf"))
    publish(kernel, data)
    machine = "amaro32" if arm32 else "amaro"
    args = [QEMU, "-machine", machine, "-accel", "tcg", "-nodefaults", "-no-reboot"]
    if translated:
        from qemu.ram_shelf import TRANSLATED
        args += ["-global", TRANSLATED]
    if not arm32:
        return args + ["-kernel", str(kernel)]

    if not dtb.is_file() or not 40 <= dtb.stat().st_size <= 0x80000:
        raise ValueError(f"Expected AO5 hardware.dtb (40..524288 bytes) at {dtb}. Supply --dtb PATH.")
    with dtb.open("rb") as stream:
        if struct.unpack(">II", stream.read(8)) != (0xd00dfeed, dtb.stat().st_size):
            raise ValueError("Malformed DTB header or size")
    if rom:
        # A software KOReader guest starts a second CPU. Keep that ROM
        # separate so preparing it cannot change a pending native boot.
        reset = OUT / ("reset-ko.bin" if ko and not paired else "reset.bin")
        compile_stub(reset, ["rustc", "--edition", "2024", "--target", "aarch64-unknown-none",
                        "-C", "panic=abort", "-C", "link-arg=-Tqemu/reset.ld",
                        "-C", "link-arg=--oformat=binary", "-C", "opt-level=s",
                        *(["--cfg","ko_service"] if ko and not paired else []), "qemu/reset.rs"])
        return args + ["-bios", str(reset)]
    stub = OUT / "entry32"
    compile_stub(stub, ["rustc", "--edition", "2024", "--target", "aarch64-unknown-none",
                    "-C", "panic=abort", "-C", "link-arg=-Tqemu/entry32.ld",
                    "-O", "qemu/entry32.rs"])
    # QEMU's generic loader honors the ELF physical segments. Only the
    # separate EL2 trampoline sets PC. Pass a raw tree without QEMU fixups.
    escaped = str(dtb).replace(",", ",,")
    escaped_kernel = str(kernel).replace(",", ",,")
    return args + ["-kernel", str(stub), "-device", f"loader,file={escaped_kernel}",
                   "-device", f"loader,file={escaped},addr=0x44000000,force-raw=on"]


def verify_rom_load(qmp, dtb):
    """Compare only immutable copies. Discard the private readback immediately."""
    code = boot_fit.flatten((OUT / "book-arm32.elf").read_bytes())
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        for name, address, expected in [
            ("reset", 0, (OUT / "reset.bin").read_bytes()),
            ("kernel", boot_fit.ENTRY, code[:0x40200000 - boot_fit.ENTRY]),
            ("DTB", boot_fit.DTB, dtb.read_bytes()),
        ]:
            path = Path(temp) / name
            qmp("pmemsave", val=address, size=len(expected), filename=str(path))
            if path.read_bytes() != expected:
                raise RuntimeError(f"Boot memory differs at {name} ({address:#x})")
    print("PASS ROM, ARM32 read-only image and raw DTB byte comparison")


def smoke(args, arm32=True, *, cocoa=False, hashes=None, folder=None,
          dtb=LIVE_DTB, reset=False):
    folder = folder or OUT
    folder.mkdir(parents=True, exist_ok=True)
    next_page = 1 if hashes and len(hashes) == 1 else 2

    def timeout(*_):
        raise TimeoutError("AO5 boot or display timed out")

    serial, guest = socket.socketpair()
    with serial, guest:
        fd = guest.fileno()
        cmd = args + ["-name", "Zero", "-display", COCOA if cocoa else "none", "-qmp", "stdio", "-chardev",
                      f"socket,id=uart,fd={fd}", "-serial", "chardev:uart"]
        proc = subprocess.Popen(cmd, pass_fds=(fd,), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, text=True)
        guest.close()
        console = serial.makefile("rb")
        previous = signal.signal(signal.SIGALRM, timeout)
        signal.alarm(30)
        try:

            def expect(prefix):
                line = console.readline().decode().strip()
                print(line, flush=True)
                if not line.startswith(prefix):
                    raise RuntimeError(f"Expected {prefix}, received {line!r}")
                return line

            def qmp(name, **args):
                print(json.dumps({"execute": name, "arguments": args}),
                      file=proc.stdin, flush=True)
                while True:
                    reply = json.loads(proc.stdout.readline())
                    if "event" not in reply:
                        if "error" in reply:
                            raise RuntimeError(reply)
                        return reply["return"]

            def screen(key, page, bpp):
                if key is not None:
                    serial.sendall(key)
                line = expect(f"PAGE {page} bpp={bpp} hash=")
                if hashes and bpp == 1 and int(line.split("=")[-1], 16) != hashes[page - 1]:
                    raise RuntimeError(f"Guest and host page signatures differ at page {page}")
                if arm32:
                    # The synthetic demo alone has a fixed header.
                    top = 0 if key == b"" or hashes else 192
                    for offset, expected in [(0xd0e0, top << 16),
                                             (0xd0e4, ((1696 - top) << 16) | 1272),
                                             (0x4d58, 0), (0x4008, 0), (0xa004, 0)]:
                        cmd = f"xp /1wx {0x14000000 + offset:#x}"
                        result = qmp("human-monitor-command", **{"command-line": cmd})
                        if int(result.split()[-1], 16) != expected:
                            raise RuntimeError(f"Unexpected HWTCON state for {cmd} ({result.strip()})")
                path = folder / f"page-{page}-{bpp}.ppm"
                qmp("screendump", filename=str(path))
                header, dims, depth, rgb = path.read_bytes().split(b"\n", 3)
                if (header, dims, depth) != (b"P6", b"1272 1696", b"255"):
                    raise RuntimeError("Wrong panel geometry")
                if len(rgb) != 1272*1696*3 or not (0 in rgb and 255 in rgb):
                    raise RuntimeError("Missing or blank frame")
                return rgb

            def pointer(x, y, down=None, *, cocoa=False):
                events = [{"type": "abs", "data": {"axis": axis, "value": value}}
                          for axis, value in (("x", x), ("y", y))]
                if down is not None:
                    button = {"type": "btn", "data": {"button": "left", "down": down}}
                    events.insert(0 if cocoa else len(events), button)
                qmp("input-send-event", events=events)

            greeting = proc.stdout.readline()
            if not greeting:
                raise RuntimeError(f"QEMU exited before startup ({proc.wait()}). Check {QEMU} supports -M amaro")
            json.loads(greeting)["QMP"]
            qmp("qmp_capabilities")
            if len(qmp("query-cpus-fast")) != 2:
                raise RuntimeError("Expected two A53 cores")

            def first_frame():
                if "-bios" in args:
                    expect("PASS ROM eMMC FIT ARM32 AO5 DTB")
                expect("PASS EL0 translation checks")
                if arm32:
                    expect("PASS ARM32 SVC LPAE AO5 FDT GICv3 timer IRQ")
                expect("PASS AO5 timer=13000000 panel=1272x1696")
                if arm32:
                    expect("PASS FocalTech 5452 I2C2 DMA IRQ")
                if hashes:
                    expect(f"MSDC sectors={book_image.SECTORS}")
                    expect(f"PASS eMMC FAT32 pages={len(hashes)}")
                pixels = screen(b"", 1, 8)
                if "-bios" in args:
                    verify_rom_load(qmp, dtb)
                return pixels

            first = first_frame()
            if reset:
                qmp("system_reset")
                if first_frame() != first:
                    raise RuntimeError("System reset changed first page")
                print("PASS system reset and second boot from eMMC")
            qmp("screendump", filename=str(folder / "page.png"), format="png")
            second = screen(b"n", next_page, 8)
            if ((not hashes and second == first) or screen(b"m", next_page, 1) != second
                    or screen(b"p", 1, 1) != first):
                raise RuntimeError("Page turn or packed framebuffer mismatch")
            if arm32:
                # A vertical drag must not turn the page. Inject the next tap
                # immediately, so queued input also exercises deferred release.
                pointer(30000, 0, True)
                pointer(30000, 32767, False)
                for start, end, page, pixels in [(32767, 32767, next_page, second),
                                                  (0, 0, 1, first),
                                                  (12000, 1000, next_page, second),
                                                  (21000, 31000, 1, first)]:
                    pointer(start, 16384, True)
                    if start != end:
                        pointer((start + end) // 2, 16384)
                    pointer(end, 16384, False)
                    if screen(None, page, 1) != pixels:
                        raise RuntimeError("Touch and UART screenshots differ")
                # macOS sends button before coordinates in the same input batch.
                for x, page, pixels in [(31500, next_page, second), (500, 1, first)]:
                    pointer(x, 2500, True, cocoa=True)
                    pointer(x, 2500, False, cocoa=True)
                    if screen(None, page, 1) != pixels:
                        raise RuntimeError("Button-first gesture mapped to wrong page")
                print("PASS taps, swipes, vertical drag ignored, Cocoa button order")
            if hashes:
                # Check every page of the bundled sample, including the final
                # page clamp. Bound the work for arbitrary large imports.
                stop = min(16, len(hashes))
                for page in range(2, stop + 1):
                    screen(b"n", page, 1)
                if stop == len(hashes):
                    screen(b"n", stop, 1)
                print(f"PASS eMMC host/guest signatures for {stop} pages")
            serial.sendall(b"q")
            expect("DONE micro")
            if proc.wait() != 0:
                raise RuntimeError("PSCI shutdown failed")
            print("PASS two CPUs, UART, forward/back, 1/8 bpp pixel equality, PSCI")
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
            console.close()
            proc.stdin.close()
            proc.stdout.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait()


DEMO_SHELF = [book_image.SAMPLE, Path("samples/The-Night-Train.epub"), Path("samples/Windfall.epub")]


def picker_binary(folder):
    tool = folder / "pick-books"
    subprocess.run(["cc", "-fobjc-arc", "qemu/pick_books.m", "-framework", "AppKit",
                    "-framework", "UniformTypeIdentifiers", "-o", tool], check=True)
    return tool


def pick_books(folder):
    data = subprocess.check_output([picker_binary(folder), Path("samples").resolve()])
    return [Path(name) for name in json.loads(data)]


def reading_room(folder, dtb, epub, notes=None, ko=False, *, state=None, dictionary=None,
                 all_plugins=False, ram_shelf=False, translated=False):
    if translated and not ram_shelf:
        raise ValueError("Translated display requires the RAM shelf")
    if ram_shelf and (ko or dictionary or all_plugins):
        raise ValueError("The RAM shelf only supports the native ARM32 reader")
    atlas, metrics = room.fonts(OUT)
    books = epub if isinstance(epub, list) else [epub]
    records = room.shelf(books, metrics, folder, notes, state=state)
    if ram_shelf:
        from qemu.ram_shelf import attach
        args = build(True, dtb=dtb, book=True, atlas=atlas, ram_shelf=True, translated=translated)
        elf = OUT / ("iova-arm32.elf" if translated else "ram-arm32.elf")
        return attach(folder, args, dtb, elf, records) + battery.loader()
    from qemu.ko import accelerate, service
    pair = accelerate.prepare(folder) if ko else None
    args = build(True, dtb=dtb, book=True, rom=True, atlas=atlas, ko=ko, paired=bool(pair))
    if ko:
        args += ["-nic", "none", *service.guest(books, folder, state, dictionary, all_plugins,
                                                paired=bool(pair))]
        if pair:
            args = pair[0] + args + pair[1]
    fit = boot_fit.pack(OUT / ("ko-arm32.elf" if ko else "room-arm32.elf"), dtb)
    disk = folder / "room.raw"
    book_image.create(disk, fit=fit, records=records)
    return args + book_image.drive(disk) + battery.loader()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("reader", "check", "bench"))
    parser.add_argument("--arch", choices=("arm32", "arm64"), default="arm32")
    parser.add_argument("--dtb", type=Path, help="ARM32 AO5 device tree, defaults to live capture")
    parser.add_argument("--cocoa", action="store_true", help="show the Mac window during check")
    parser.add_argument("--book", type=Path, help="local unencrypted EPUB for ARM32 reader or check")
    parser.add_argument("--ko", action="store_true", help="enable the KOReader Linux service")
    parser.add_argument("--ram-shelf", action="store_true", help="native ARM32 reader without a virtual disk")
    parser.add_argument("--translated-dma", action="store_true", help="exercise translated panel addresses with --ram-shelf")
    parser.add_argument("--all-plugins", action="store_true", help="load the full KOReader plugin set with --ko")
    parser.add_argument("--dictionary", type=Path, help="local StarDict .ifo for offline lookup with --ko")
    parser.add_argument("--pick", action="store_true", help="select EPUBs using the Mac file picker")
    parser.add_argument("--library", type=Path, help="directory of up to 32 local EPUBs")
    parser.add_argument("--samples", action="store_true", help="switch back to the sample shelf")
    storage = parser.add_mutually_exclusive_group()
    storage.add_argument("--journal-dir", type=Path,
                         help="save native progress and bookmarks in a separate two-copy journal with --ram-shelf")
    storage.add_argument("--state-dir", type=Path, help="override the native reader profile directory")
    storage.add_argument("--no-state", action="store_true", help="run without reading or saving a profile")
    parser.add_argument("--classic", action="store_true", help="original bitmap book reader")
    parser.add_argument("--koreader", type=Path, help="KOReader JSON highlights for the selected EPUB")
    parser.add_argument("--demo", action="store_true", help="use the built-in sample without storage")
    opts = parser.parse_args()
    if opts.book and (opts.demo or opts.arch != "arm32" or opts.mode == "bench"):
        parser.error("--book requires ARM32 reader or check without --demo")
    if opts.demo and opts.mode == "bench":
        parser.error("--demo applies to reader or check")
    if opts.cocoa and opts.mode != "check":
        parser.error("--cocoa applies only to check")
    mode = opts.mode
    arm32 = opts.arch == "arm32"
    if not arm32 and opts.dtb:
        parser.error("--dtb applies only to ARM32")
    global OUT
    if not arm32:
        OUT = OUT / "arm64"
    OUT.mkdir(parents=True, exist_ok=True)
    dtb = opts.dtb or LIVE_DTB
    use_room = arm32 and mode == "reader" and not (opts.demo or opts.classic)
    if opts.journal_dir and not opts.ram_shelf:
        parser.error("--journal-dir requires --ram-shelf")
    if opts.translated_dma and not opts.ram_shelf:
        parser.error("--translated-dma requires --ram-shelf")
    if opts.ram_shelf and (not use_room or opts.ko):
        parser.error("--ram-shelf needs the native ARM32 reader without --ko, --demo or --classic")
    if (opts.samples or opts.state_dir or opts.no_state) and not use_room:
        parser.error("--samples, --state-dir and --no-state need the default ARM32 reader")
    if (opts.koreader or opts.ko or opts.library or opts.pick) and not use_room:
        parser.error("--pick, --library, --ko and --koreader need the default ARM32 reader")
    if (opts.dictionary or opts.all_plugins) and not (use_room and opts.ko):
        parser.error("--dictionary and --all-plugins need reader --ko")
    if use_room:
        if opts.samples and (opts.library or opts.pick or opts.book):
            parser.error("Use --samples on its own or select your own EPUBs")
        if opts.pick and (opts.library or opts.book):
            parser.error("Use --pick on its own or supply --book and/or --library")
        books = [opts.book] if opts.book else []
        if opts.library:
            if not opts.library.is_dir():
                parser.error("--library expects a directory")
            books.extend(sorted(p for p in opts.library.iterdir() if p.is_file() and not p.is_symlink()
                                and p.suffix.lower() == ".epub" and p != opts.book))
            if not books:
                parser.error("No EPUBs found in --library directory")
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            if opts.pick:
                books = pick_books(Path(tmp))
                if not books:
                    return
            if len(books) > 32:
                parser.error("Choose up to 32 EPUBs for one library")
            directory = None if opts.no_state else opts.state_dir or persistence.DEFAULT
            try:
                if opts.journal_dir:
                    from qemu import journal
                    profile = journal.profile(opts.journal_dir, confirmed=True)
                    print("Journal mode saves native positions, bookmarks, text size and night mode per book.", flush=True)
                else:
                    profile = persistence.profile(directory)
                with profile as state:
                    if state and not opts.journal_dir and not books and not opts.samples:
                        books = state.previous_books()
                    args = reading_room(Path(tmp), dtb, books or DEMO_SHELF, opts.koreader,
                                        opts.ko, state=state, dictionary=opts.dictionary,
                                        all_plugins=opts.all_plugins, ram_shelf=opts.ram_shelf,
                                        translated=opts.translated_dma)
                    keys = "Library l, Home h, Read r, Contents c, Notebook j, Bookmark b, Type t, Light L, Standby z, Close cover {, Open cover }, Quit q"
                    print(keys + (", KOReader k, Layout a, Focus u, Reading stats i, Search f, Map g, Page grid w, Text view v, More m, Contrast d" if opts.ko else ""), flush=True)
                    commits = state.confirmations(args, Path(tmp)) if opts.journal_dir else nullcontext()
                    from qemu import frontlight
                    light_dir, initial = frontlight.preferences(opts.journal_dir or directory)
                    frontlight.attach(args, initial)
                    with (commits, battery.monitor(args, Path(tmp)) as ram, fault_record.watch(ram),
                          frontlight.watch(ram, light_dir, initial)):
                        persistence.run(args + ["-name", "Zero", "-display", COCOA, "-serial", "stdio"], state)
            except (ValueError, OSError, RuntimeError, sqlite3.Error) as error:
                parser.error(str(error))
        return
    if arm32 and mode != "bench" and not opts.demo:
        if mode == "check" and not opts.book:
            smoke(build(True, dtb=dtb))
        args = build(True, dtb=dtb, book=True, rom=True)
        fit = boot_fit.pack(OUT / "book-arm32.elf", dtb)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            disk = Path(tmp) / "card.raw"
            hashes = book_image.create(disk, opts.book or book_image.SAMPLE, fit=fit)
            args += book_image.drive(disk)
            if mode == "check":
                dest = Path(tmp) if opts.book else OUT / "book"
                smoke(args, cocoa=opts.cocoa, hashes=hashes, folder=dest, dtb=dtb)
            else:
                print(f"Loaded {len(hashes)} pages. Click left/right or swipe to turn pages.", flush=True)
                print("Terminal keys are n, p, m (pixel format) and q (quit).", flush=True)
                subprocess.run(args + ["-name", "Zero", "-display", COCOA, "-serial", "stdio"], check=True)
        return
    args = build(mode != "bench", arm32, dtb)
    if mode == "reader":
        print("Use the terminal for n (next), p (previous), m (toggle packed), q (quit).", flush=True)
        if arm32:
            print("Click left/right to turn pages or drag horizontally to swipe.", flush=True)
        os.execvp(QEMU, args + ["-name", "Zero", "-display", COCOA, "-serial", "stdio"])
    elif mode == "check":
        smoke(args, arm32, cocoa=opts.cocoa)
    else:
        output = run.boot("micro", args + ["-display", "none", "-serial", "stdio"])
        if arm32 and "PASS ARM32 SVC LPAE AO5 FDT GICv3 timer IRQ" not in output:
            raise RuntimeError("ARM32 boot checks missing")
        (OUT / "bench.log").write_text(output)
        cases, probes = run.parse(output, width=1272, height=1696)
        print(f"PASS {len(cases)} cases and {len(probes)} probes. See {OUT}/bench.log")


if __name__ == "__main__":
    main()
