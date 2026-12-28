"""Exercise the ARM32 read-only GPT inspector on a generated, disposable card."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from qemu import (book_image, boot_fit, cross_display, entry_audit, irq_map, ram_map,
                  ram_shelf, storage_fixture as fixture)
from stock.arm32 import gpt, layout

GEOMETRY = "amaro-msdc.pw7-geometry=on"
ARG, CMD = 0x11230038, 0x11230034
METADATA = [*range(34), *range(layout.CAPACITY - 33, layout.CAPACITY)]
# Opcode, response type and argument for Zero's existing PIO initialization.
INIT = [(0, 0, 0), (1, 3, 0x40ff8000), (2, 2, 0), (3, 1, 65536),
        (9, 2, 65536), (7, 7, 65536), (8, 1, 0)]


def check_trace(trace, sectors):
    if any(lba not in METADATA for lba in sectors):
        raise RuntimeError("Unexpected partition data in inspection plan")
    check_commands(trace, sectors)


def check_commands(trace, sectors):
    writes = cross_display.register_writes(trace, (ARG, CMD))
    expected = []
    for opcode, response, arg in [*INIT, *((17, 1, n) for n in sectors)]:
        data = (512 << 16) | (1 << 11) if opcode in (8, 17) else 0
        expected.extend([(ARG, arg), (CMD, opcode | (response << 7) | data)])
    if writes != expected:
        raise RuntimeError("Unexpected eMMC commands or read locations")


def _cases():
    good = fixture.make_metadata()
    yield "matching", good, METADATA
    yield "hybrid", {**good, 0: fixture.replace(good[0], 466, b"\x0c")}, [0]
    # A header with a valid CRC still cannot point to a partition payload.
    p = fixture.replace(good[512], 72, struct.pack("<Q", layout.CAPTURE[0][0]))
    yield "redirected", {**good, 512: fixture._checksum(p, good[1024])}, [0, 1]
    alternate = fixture.ALTERNATE
    yield "tail_crc", {**good, alternate: fixture.replace(good[alternate], 16,
                                                          struct.pack("<I", 0))}, METADATA
    yield "wrong_extent", fixture.mutated_entries(32, struct.pack("<Q", 2049)), METADATA
    yield "wrong_name", fixture.mutated_entries(128 + 56, b"X"), METADATA
    mismatch = fixture.mutated_entries(16, b"changed identity")
    yield "different_mirrors", {**good, fixture.MIRROR: mismatch[fixture.MIRROR],
                               alternate: mismatch[alternate]}, METADATA


def _card(path, regions):
    if {k: len(v) for k, v in regions.items()} != fixture.REGIONS:
        raise ValueError("Unexpected synthetic regions")
    # QEMU's eMMC backing must be a power of two. The opt-in controller
    # presents a smaller capacity and rejects requests into the extra tail.
    with path.open("xb") as disk:
        disk.truncate(book_image.SECTOR * book_image.SECTORS)
        for pos, raw in regions.items():
            disk.seek(pos)
            disk.write(raw)
        disk.seek(0)
        disk.write(book_image.MARKER)
    path.chmod(0o400)
    return book_image.drive(path)


def _run(folder, args, drive, sectors):
    trace = folder / "trace.log"
    result = subprocess.run([*args, *drive, "-display", "none", "-serial", "stdio",
                             "-nic", "none", "-trace",
                             "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,")],
                            capture_output=True, timeout=15, check=True)
    if not 0 < trace.stat().st_size <= 16 << 20:
        raise RuntimeError("Missing or oversized eMMC trace")
    check_trace(trace.read_bytes(), sectors)
    trace.unlink()
    return result.stdout.splitlines()


def _inspect(lines, capacity, valid):
    status = b"PASS simulated GPT mirrors partitions=10" if valid else b"ERROR simulated GPT"
    if (len(lines) != 6 or not lines[0].startswith(b"PASS EL0 ")
            or not lines[1].startswith(b"PASS ARM32 ") or not lines[2].startswith(b"PASS AO5 ")
            or lines[3:] != [f"MSDC sectors={capacity}".encode(), status, b"DONE micro"]):
        raise RuntimeError("Missing or unexpected partition inspection result")


def run(dtb):
    import amaro

    amaro.OUT.mkdir(parents=True, exist_ok=True)
    tree = dtb.read_bytes()
    ram_map._tree(tree)
    irq_map.validate(tree)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        root = Path(tmp).absolute()
        stub, elf, snapshot = root / "entry.elf", root / "inspect.elf", root / "tree.dtb"
        snapshot.write_bytes(tree)
        entry_audit.compile_arm(Path(__file__).with_name("entry32.rs"), stub,
                                Path(__file__).with_name("entry32.ld"), "aarch64-unknown-none")
        data = amaro.compile_micro("ao5-inspect", offline=True)
        elf.write_bytes(data)
        boot_fit.flatten(data)
        base = [amaro.QEMU, "-machine", "amaro32", "-accel", "tcg", "-nodefaults", "-no-reboot"]
        loaders = ["-kernel", stub, *ram_shelf._loader(elf), *ram_shelf._loader(snapshot, ram_map.DTB)]
        capped = [*base, "-global", GEOMETRY]
        cases = {}
        for name, regions, sectors in _cases():
            folder = root / name
            folder.mkdir(mode=0o700)
            card = folder / "guest.raw"
            drive = _card(card, regions)
            initial = card.stat()
            with card.open("rb") as stream:
                def read_at(pos, size):
                    stream.seek(pos)
                    return stream.read(size)
                try:
                    gpt.validate(read_at)
                except ValueError:
                    valid = False
                else:
                    valid = True
            if valid != (name == "matching"):
                raise RuntimeError("Unexpected host GPT verdict")
            lines = _run(folder, capped + loaders, drive, sectors)
            _inspect(lines, layout.CAPACITY, valid)
            cases[name] = dict(accepted=valid, sector_reads=len(sectors))
            if valid:
                _inspect(_run(folder, base + loaders, drive, []), book_image.SECTORS, False)
                classic = amaro.build(True, dtb=snapshot, book=True)
                lines = _run(folder, [*classic, "-global", GEOMETRY], drive, [])
                if lines[-2:] != [b"ERROR eMMC volume", b"DONE micro"]:
                    raise RuntimeError("Ordinary reader did not decline the PW7-sized card")
                rom = amaro.build(True, dtb=snapshot, book=True, rom=True)
                if _run(folder, [*rom, "-global", GEOMETRY], drive, []) != [b"ROM ERROR partition"]:
                    raise RuntimeError("Virtual ROM did not decline the PW7-sized card")
            after = card.stat()
            if (initial.st_ino, initial.st_size, initial.st_mtime_ns) != (
                    after.st_ino, after.st_size, after.st_mtime_ns):
                raise RuntimeError("Synthetic card changed")
        return dict(simulation="passed", hardware_ready=False, hardware_profile_confirmed=False,
                    inspector_sha256=hashlib.sha256(data).hexdigest(), cases=cases,
                    card_sectors=layout.CAPACITY, payload_reads=0, write_commands=0,
                    rejection_before_read=["wrong_capacity", "classic_reader", "reset_rom"])


if __name__ == "__main__":
    import amaro
    print(json.dumps(run(amaro.LIVE_DTB), indent=2))
