"""Append selected books to a running virtual Zero reader using USB ECM."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import time
import zlib

from . import ram_map, ram_shelf, usb_books

HEADER, PAGE = ram_shelf.HEADER, ram_shelf.PAGE


def catalog(data):
    """Use only complete volume boundaries from a local prepared shelf."""
    if (not HEADER + PAGE < len(data) <= ram_shelf.CAPACITY or
            (len(data)-HEADER) % PAGE or data[:8] != ram_shelf.MAGIC or
            data[HEADER:HEADER+8] != b"INKSHLF2"):
        raise ValueError("Expected a prepared Zero library")
    count, = struct.unpack_from("<H", data, HEADER+8)
    if not 1 <= count <= 32:
        raise ValueError("Invalid library size")
    bounds = struct.unpack_from(f"<{count+1}H", data, HEADER+10)
    start = HEADER + 12 + 2*count
    order = data[start:start+count]
    if (bounds[0] != 1 or bounds[-1] * PAGE != len(data)-HEADER or
            any(a >= b for a, b in zip(bounds, bounds[1:])) or
            sorted(order) != list(range(count))):
        raise ValueError("Invalid library index")
    return bounds, order


def prefix(data, original_count):
    """Keep all original records byte-identical, including covers and anchors."""
    bounds, order = catalog(data)
    if not 1 <= original_count < len(order):
        raise ValueError("Choose at least one original title and one addition")
    base = bytearray(data[:HEADER+bounds[original_count]*PAGE])
    index = b"INKSHLF2" + struct.pack(f"<{original_count+2}H", original_count,
                                     *bounds[:original_count+1])
    index += bytes(i for i in order if i < original_count)
    base[HEADER:HEADER+PAGE] = index.ljust(PAGE-1, b" ") + b"\x0c"
    struct.pack_into("<III", base, 8, bounds[original_count], len(base)-HEADER,
                     zlib.crc32(memoryview(base)[HEADER:]))
    return base


def altered_cover(data):
    """One valid image change to an existing cover must prevent replacement."""
    bounds, _ = catalog(data)
    changed = bytearray(data)
    changed[HEADER + (bounds[1]-1)*PAGE] ^= 1
    struct.pack_into("<I", changed, 16, zlib.crc32(memoryview(changed)[HEADER:]))
    return changed


def tap(qmp, x, y):
    for down in (True, False):
        qmp("input-send-event", events=[
            {"type": "abs", "data": {"axis": "x", "value": x*32767//1272}},
            {"type": "abs", "data": {"axis": "y", "value": y*32767//1696}},
            {"type": "btn", "data": {"button": "left", "down": down}}])


def exercise(folder, args, candidate, initial, *, failures=(), touch=True,
             screen=None, capture=None):
    data = prefix(candidate, initial)
    total = len(catalog(candidate)[1])
    success = len(failures) < 3
    added = total-initial if success else 0
    # Use page 2 if the first book has one in all layouts.
    counts = struct.unpack_from("<3H", data, HEADER+PAGE+12)
    page = 2 if min(counts) >= 2 else 1
    outcome = {}

    def interact(qmp, link, uart, console, verify_clear):
        def expect(prefix, key=b""):
            if key:
                uart.sendall(key)
            line = console.readline(512).decode().strip()
            if not line.startswith(prefix):
                raise RuntimeError(f"Expected {prefix!r}, got {line!r}")
            return line

        def panel():
            path = folder / "panel.ppm"
            qmp("screendump", filename=str(path.absolute()), format="ppm")
            return path.read_bytes()

        def check_sleep():
            awake = panel()
            reading = expect("PMIC ", b"{")
            if reading != "PMIC external=false mv=4000 temp_deci_c=250 mode=Discharging":
                raise RuntimeError(f"Unexpected simulated power reading {reading!r}")
            expect("POWER standby cover")
            if panel() == awake:
                raise RuntimeError("Standby did not redraw the panel")
            expect("POWER resumed", b"n}")
            if panel() != awake:
                raise RuntimeError("Page changed across virtual cover wake")

        def shot(name):
            if capture is not None:
                path = (capture / (name + ".png")).absolute()
                with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"):
                    qmp("screendump", filename=str(path), format="png")

        def check_bank(start, expected):
            path = folder / "check.bin"
            qmp("pmemsave", val=start, size=len(expected), filename=str(path.absolute()))
            if path.read_bytes() != expected:
                raise RuntimeError("Reader modified a protected library record")

        def unpublished():
            check_bank(ram_map.SHELF_START, data)
            verify_clear(ram_map.APPEND_START, ram_shelf.CAPACITY)

        expect("ROOM Read page=1 ", b"r")
        if page == 2:
            expect("ROOM Read page=2 ", b"n")
        marked = expect(f"ROOM Read page={page} ", b"b")
        if " marks=1 " not in marked or not marked.endswith(" book=1"):
            raise RuntimeError("Missing original bookmark")
        check_sleep()
        expect(f"ROOM Home page={page} ", b"h")
        shot("before")
        if touch:
            tap(qmp, 704, 828)
        else:
            uart.sendall(b"U")
        expect(f"USB receiving books={initial}")
        rejected = []
        for attempt, fault in enumerate(failures):
            payload = altered_cover(candidate) if fault == "rewrite" else candidate
            chunks = usb_books.transfer(link, payload, fault=fault, attempt=attempt,
                                        ready=unpublished, append=True)
            rejected.append(dict(reason=fault, chunks=chunks))
            if fault == "disconnect":
                qmp("set_link", name="books", up=False)
                time.sleep(.05)
                qmp("set_link", name="books", up=True)
        if success:
            usb_books.transfer(link, candidate, attempt=len(failures), ready=unpublished, append=True)
            expect(f"USB added books={added} total={total}")
            check_bank(ram_map.APPEND_START, candidate)
        else:
            expect(f"USB transfer failed books={initial}")
            unpublished()
        expect(f"ROOM Home page={page} ")
        shot("after")
        check_bank(ram_map.SHELF_START, data)
        # A second request must never hand the active slot back to the writer.
        if expect("ROOM Read page=", b"Ur") != marked:
            raise RuntimeError("Progress, controls or bookmark changed during append")
        check_sleep()
        expect(f"ROOM Library books={initial+added} ", b"l")
        if success:
            # Make the first newly imported edition visible on a paged shelf.
            for _ in range(initial//4):
                expect(f"ROOM Library books={total} ", b"n")
            expect("ROOM Home page=1 ", bytes([ord("1")+initial%4]))
            opened = expect("ROOM Read page=1 ", b"r")
            if not opened.endswith(f" book={initial+1}"):
                raise RuntimeError("Newly imported edition did not open")
            check_bank(ram_map.APPEND_START, candidate)
        check_bank(ram_map.SHELF_START, data)
        outcome.update(before=initial, after=initial+added, added=added, original_page=page,
                       original_marks=1, original_bytes=len(data), original_unchanged=True,
                       cover_restores=2, temperature_deci_c=250, voltage_mv=4000,
                       new_book_open=success, rejected=rejected, touch=touch)

    usb_books.observe(folder, args, data, on_home=interact, screen=screen)
    return outcome


def run(folder, qemu, *, books=None, additions=None, screen=None, capture=None):
    import amaro
    demo = not books and not additions
    if demo:
        books, additions = amaro.DEMO_SHELF[:1], amaro.DEMO_SHELF[1:]
    if not books or not additions:
        raise ValueError("Provide both existing titles and --add titles")
    args, data, kernel = usb_books.prepare(folder, qemu, [*books, *additions], power=True)
    result = dict(simulation="passed", hardware_ready=False, resets=0, block_devices=0,
                  kernel_sha256=hashlib.sha256(kernel).hexdigest())
    if demo:
        result["preserved"] = exercise(folder, args, data, len(books), touch=False,
                                       failures=("rewrite", "corrupt", "boot_frame"))
    result["appended"] = exercise(folder, args, data, len(books), screen=screen, capture=capture,
                                  failures=("disconnect", "stale") if demo else ())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    parser.add_argument("--screen", type=Path, help="Save a new PNG of the newly opened book")
    parser.add_argument("books", nargs="*", type=Path)
    parser.add_argument("--add", nargs="+", type=Path)
    parser.add_argument("--window", action="store_true",
                        help="Open an interactive Mac reader. Tap Import books to add the selected titles.")
    opts = parser.parse_args()
    if opts.window and opts.screen:
        parser.error("Choose either --window or --screen")
    with tempfile.TemporaryDirectory() as work:
        if opts.window:
            from .usb_view import launch
            launch(Path(work), opts.qemu, opts.books, opts.add)
            return
        result = run(Path(work), opts.qemu, books=opts.books, additions=opts.add,
                     screen=opts.screen)
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
