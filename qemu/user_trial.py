"""QEMU only. Try a reader from a generated ext4 user store, then test fallback."""
from dataclasses import dataclass
import hashlib
import json
import mmap
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import time
import zlib

from . import (book_image, boot_once_trial, cold_store, cold_trial, commit_trial, cross_display,
               fault_record, high_trial, ram_map, ram_shelf, slot_map, slot_trial, slot_watch,
               retained_trial, storage_trial, usb_live, user_fixture)
from .slot_map import ACTIVE, CANDIDATE, FALLBACK, SCRATCH, SIZE
from .slot_trial import END, RAM
from stock.arm32 import layout

STAGE = 0x46400000
SHELF = ram_map.SHELF_START
POISON = b"\xd7" * (1 << 20)
PROTECTED = (
    (RAM, high_trial.LOW_END), (ram_map.DTB, ram_map.DTB_LIMIT),
    (SCRATCH + 32, SCRATCH + 0x1000), (SCRATCH + 0x1200, SCRATCH + 0x4000),
    (SCRATCH + 0x1C000, SCRATCH + 0x20000),
    (FALLBACK, FALLBACK + SIZE), (CANDIDATE, CANDIDATE + SIZE),
    (slot_trial.BANK - 4096, slot_trial.BANK_END + 4096),
)


@dataclass(frozen=True)
class Images:
    tree: bytes
    fallback: bytes
    plain: bytes
    candidate: bytes
    shelf: bytes
    fallback_sha256: str
    candidate_sha256: str

    @classmethod
    def build(cls, tree, iomem, plain):
        import amaro
        atlas, _ = amaro.room.fonts(amaro.OUT)
        fallback = amaro.compile_micro("high-ram", atlas=atlas, offline=True)
        candidate = amaro.compile_micro("sim-journal", atlas=atlas, offline=True)
        shelf, _ = cold_store.prepare(plain)
        if len(plain) > SIZE:
            raise ValueError("Resident sample shelf must fit the 3 MiB recovery slot")
        resident = slot_map.prepare(tree, iomem, plain, fallback)
        test = slot_map.prepare(tree, iomem, shelf, candidate, store=True)
        if resident[:2 << 20] == test[:2 << 20]:
            raise ValueError("Missing distinct readers")
        return cls(bytes(tree).ljust(slot_trial.TREE_SIZE, b"\0"), resident, bytes(plain),
                   test, shelf, hashlib.sha256(fallback).hexdigest(),
                   hashlib.sha256(candidate).hexdigest())

    @property
    def payload(self):
        return self.candidate + self.shelf

    @property
    def records(self):
        return (len(self.plain) - ram_shelf.HEADER) // ram_shelf.PAGE

    def rom(self, root, interrupt=False):
        source = Path(__file__).with_name("user_rom.rs")
        path = root / ("interrupt.bin" if interrupt else "reader.bin")
        regions = dict(TREE=self.tree, FALLBACK=self.fallback, LIBRARY=self.plain.ljust(SIZE, b"\0"),
                       SHELF=self.shelf.ljust(ram_shelf.CAPACITY, b"\0"),
                       RESCUE_SHELF=self.plain.ljust(ram_shelf.CAPACITY, b"\0"),
                       READER=self.candidate, FILE=self.payload)
        env = dict(os.environ, ZERO_FILE_SIZE=str(len(self.payload)))
        env.update({f"ZERO_{key}_CRC": str(zlib.crc32(data)) for key, data in regions.items()})
        subprocess.run(["rustc", "--edition", "2024", "--target", "aarch64-unknown-none",
                        "-C", "panic=abort", "-C", "link-arg=-T" + str(source.with_name("reset.ld")),
                        "-C", "link-arg=--oformat=binary", "-C", "opt-level=s", "-Dwarnings",
                        *(["--cfg", "interrupt_install"] if interrupt else []), source, "-o", path],
                       check=True, timeout=30, env=env)
        if not 0 < path.stat().st_size <= 65536:
            raise RuntimeError("ROM exceeds virtual reset window")
        path.chmod(0o400)
        return path


def _seed(path, images, case):
    ticket = boot_once_trial._inputs("empty" if case == "absent" else case, images.payload)[1]
    fallback = images.fallback
    if case == "bad_fallback":
        fallback = slot_trial._flip(fallback, 0x8000)
    with path.open("xb+") as stream:
        stream.truncate(1 << 30)
        with mmap.mmap(stream.fileno(), 0) as ram:
            high_trial._seed(ram)
            # The active reader, work area and shelf start poisoned. The only
            # preloaded reader is the independent resident fallback.
            for a, b in ((ACTIVE, END), (SHELF, SHELF + ram_shelf.CAPACITY)):
                for pos in range(a - RAM, b - RAM, len(POISON)):
                    ram[pos:pos+len(POISON)] = POISON
            for addr, data in ((SCRATCH, ticket), (FALLBACK, fallback),
                               (CANDIDATE, images.plain), (ram_map.DTB, images.tree)):
                ram[addr-RAM:addr-RAM+len(data)] = data
            return ticket, _protected(ram)


def _protected(ram):
    return tuple(high_trial._digest(ram, a, b) for a, b in PROTECTED)


# The simulator ROM publishes a decision after validating the installed
# image. Code 1 on an interrupted copy belongs to the subsequent reset.
CASES = {
    "accepted": 5, "reopened": 5, "absent": 1, "torn": 2, "bad_fallback": 24,
    "wrong_capacity": 20, "bad_table": 21,
    "archive_format": 22, "dirty": 22, "incompatible": 22, "wrong_name": 22, "bad_root": 22,
    "bad_inode": 22, "truncated": 22, "escaped_extent": 22, "missing_bitmap": 22,
    "damaged_payload": 23, "damaged_shelf": 23, "cut_copy": 1,
}


def _expected(case, fixture):
    if case in ("absent", "torn", "bad_fallback"):
        return None
    if case == "wrong_capacity":
        return []
    result = storage_trial.METADATA.copy()
    if case == "bad_table":
        return result
    if CASES[case] == 22:
        count = {"archive_format": 2, "dirty": 2, "incompatible": 2, "wrong_name": 21, "bad_root": 21,
                 "bad_inode": 22, "truncated": 22, "escaped_extent": 22 + 8 * fixture.depth,
                 "missing_bitmap": 22 + 8 * fixture.depth}[case]
        return result + list(fixture.order[:count])
    return result + list(fixture.order)


def _trace(path, fixture, case, screens, books):
    if path.stat().st_size > 12 << 20:
        raise RuntimeError("Excessive MMIO write trace")
    raw = path.read_bytes()
    plan = _expected(case, fixture)
    if plan is None:
        if cross_display.register_writes(raw, (storage_trial.ARG, storage_trial.CMD)):
            raise RuntimeError("Unrequested card initialization")
    else:
        prefix = storage_trial.METADATA
        end = user_fixture.FS_LBA + 8 * user_fixture.BLOCKS
        if (plan and plan[:len(prefix)] != prefix) or any(
                lba not in fixture.sectors or not user_fixture.FS_LBA <= lba < end
                for lba in plan[len(prefix):]):
            raise RuntimeError("Invalid filesystem inspection plan")
        storage_trial.check_commands(raw, plan)
    payload = len(fixture.payload_sectors.intersection(plan or []))
    if bool(payload) != (CASES[case] in (5, 23) or case == "cut_copy"):
        raise RuntimeError("Unexpected payload access")
    # The host never asks the reader to save anything in the recovery cases.
    ops = cold_trial._ops(books, [1, 2, 3] if case == "accepted" else [], None) if CASES[case] == 5 else []
    index, command = cold_trial.INDEX, cold_trial.COMMAND
    if cross_display.register_writes(raw, (index, command)) != [
            pair for slot, op in ops for pair in ((index, slot), (command, op))]:
        raise RuntimeError("Unexpected journal operation")
    if case == "bad_fallback":
        if raw or screens:
            raise RuntimeError("Bad resident reader accessed peripherals")
    else:
        # The MMC sequence above has already been checked in full.
        high_trial._display_trace(raw, screens)
    return len(plan or []), payload


def _guard(qmp, fixture):
    devices = qmp("query-block")
    cards = [d for d in devices if d.get("device") == "sd0"]
    if len(devices) != 2 or len(cards) != 1:
        raise RuntimeError("Expected a snapshot and a private journal only")
    cold_trial._guard(lambda _: [d for d in devices if d not in cards])
    card = cards[0]["inserted"]
    if (card["drv"] != "qcow2" or card["backing_file_depth"] != 1
            or card["image"]["virtual-size"] != book_image.SECTORS * 512
            or not fixture.path.samefile(card["backing_file"])):
        raise RuntimeError("Missing disposable snapshot")
    stats = [d["stats"] for d in qmp("query-blockstats") if d.get("device") == "sd0"]
    if len(stats) != 1 or stats[0]["wr_bytes"] or stats[0]["wr_operations"]:
        raise RuntimeError("Virtual eMMC received a write")


def _check(ram, before, images, case, stage):
    ticket, guards = before
    if _protected(ram) != guards:
        raise RuntimeError("Protected RAM modified")
    code = CASES[case]
    target = 1 if code == 5 else 3 if code == 24 else 2
    if stage == "paused":
        expected = ticket + bytes(16)
    elif stage == "interrupt":
        expected = bytes(32)
    else:
        expected = struct.pack("<8I", 0, 0, 0, 0, 1, code, code, target)
    if ram[SCRATCH-RAM:SCRATCH-RAM+32] != expected:
        raise RuntimeError(f"Unexpected request or selection at {stage}")
    if stage in ("paused", "interrupt") or target == 3:
        if ram[SHELF-RAM:SHELF-RAM+ram_shelf.CAPACITY] != POISON * 16:
            raise RuntimeError("Shelf populated before admission")
        if stage == "interrupt":
            mid = ACTIVE - RAM + SIZE//2
            if (ram[ACTIVE-RAM:mid] != images.candidate[:SIZE//2]
                    or ram[mid:ACTIVE-RAM+SIZE] != (POISON*2)[:SIZE//2]
                    or ram[STAGE-RAM:STAGE-RAM+len(images.payload)] != images.payload):
                raise RuntimeError("Did not observe the interrupted installation")
        else:
            for pos in range(ACTIVE-RAM, END-RAM, len(POISON)):
                if ram[pos:pos+len(POISON)] != POISON:
                    raise RuntimeError("Reader memory changed before admission")
        return
    code_bytes, books = ((images.candidate, images.shelf) if target == 1
                          else (images.fallback, images.plain))
    if ram[ACTIVE-RAM:ACTIVE-RAM+(2 << 20)] != code_bytes[:2 << 20]:
        raise RuntimeError("Wrong running reader")
    if ram[SHELF-RAM:SHELF-RAM+ram_shelf.CAPACITY] != books.ljust(ram_shelf.CAPACITY, b"\0"):
        raise RuntimeError("Wrong active shelf")
    start = high_trial.FAULT
    if fault_record.decode(ram[start:start+fault_record.SIZE]) is not None:
        raise RuntimeError("Terminal fault in the installed reader")


def _run_reader(console, qmp, ram, folder, images, case, frames):
    screens = 0

    def capture(key):
        nonlocal screens
        frame = high_trial._screen(qmp, ram, folder / "screen.ppm", asleep=key in ("sleep", "rescue_sleep"))
        screens += 1
        if frame != frames.setdefault(key, frame):
            raise RuntimeError("Display mismatch on the reopened or fallback reader")

    resumed = case == "reopened"
    slot_watch._home(console, images.records, recovered=resumed)
    capture("resume" if resumed else "home")
    usb_live.tap(qmp, 229, 504)
    if case == "accepted":
        console.expect(b"JOURNAL durable book=1 generation=1\n")
    console.screen(2 if resumed else 1, int(resumed))
    capture("marked" if resumed else "page")
    if case == "accepted":
        for generation, x, y, key in ((2, 1050, 850, "second"), (3, 1174, 76, "marked")):
            usb_live.tap(qmp, x, y)
            console.expect(f"JOURNAL durable book=1 generation={generation}\n".encode())
            console.screen(2, generation - 2)
            capture(key)
    if CASES[case] == 5 or case == "cut_copy":
        console.expect(b"POWER standby key\n", b"z")
        capture("sleep" if CASES[case] == 5 else "rescue_sleep")
        usb_live.tap(qmp, 1050, 850)
        console.expect(b"POWER resumed\n")
        capture("marked" if CASES[case] == 5 else "page")
    return screens


def _observe(vm, uart, folder, ram, before, images, fixture, case, frames):
    monitor = boot_once_trial.Monitor(vm)
    qmp = monitor.command
    if qmp("query-status")["running"] or slot_watch._rom_pc(monitor.regs()) != 0:
        raise RuntimeError("Expected paused reset vector")
    _guard(qmp, fixture)
    _check(ram, before, images, case, "paused")
    monitor.verify(0)
    console = commit_trial.Console(uart)
    uart.settimeout(10)
    qmp("cont")
    if case in ("cut_copy", "bad_fallback"):
        mode = "interrupt" if case == "cut_copy" else "park"
        slot_watch._wait_site(monitor, ram, mode)
        _check(ram, before, images, case, mode)
        console.quiet(.03)
        monitor.verify(0)
    screens = 0
    if case != "bad_fallback":
        screens = _run_reader(console, qmp, ram, folder, images, case, frames)
        _check(ram, before, images, case, "running")
        console.expect(b"DONE micro\n", b"q")
        while qmp("query-status")["status"] != "shutdown":
            time.sleep(.01)
    monitor.verify(int(case == "cut_copy"))
    _guard(qmp, fixture)
    qmp("quit")
    if vm.wait(timeout=4) or monitor.resets != int(case == "cut_copy"):
        raise RuntimeError("Unexpected emulator exit or reset count")
    return screens


def _case(qemu, folder, images, rom, directory, case, frames, expected_store):
    code = CASES[case]
    archive = case == "archive_format"
    damage = case if code in (21, 22, 23) and not archive else None
    fixture = user_fixture.build(folder, images.payload, damage=damage, archive=archive)
    initial = fixture.path.stat()
    path = folder / "ram"
    trace = folder / "trace"
    before = _seed(path, images, case)
    args = [qemu, "-machine", "amaro32,memory-backend=mem", "-accel", "tcg",
            "-object", "memory-backend-file,id=mem,size=1G,share=on,mem-path="
            + str(path).replace(",", ",,"), "-display", "none", "-nic", "none", "-nodefaults",
            "-bios", rom, "-S", "-no-shutdown", "-qmp", "stdio",
            "-trace", "enable=memory_region_ops_write,file=" + str(trace).replace(",", ",,"),
            *book_image.drive(fixture.path)]
    if case != "wrong_capacity":
        args += ["-global", storage_trial.GEOMETRY]
    if case == "cut_copy":
        args += ["-action", "watchdog=reset", "-global", "amaro-boot-deadline.once=on",
                 "-global", "amaro-boot-deadline.timeout-ns=5000000000"]
    else:
        args += ["-no-reboot"]
    with cold_store.open_store(directory, images.shelf) as store:
        args += store.qemu_args()
        if cold_trial._image(store, images.shelf, expected_store) != (0 if case == "accepted" else 3):
            raise RuntimeError("Unexpected progress at boot")
        uart, peer = socket.socketpair()
        with uart, peer, path.open("rb") as stream, mmap.mmap(
                stream.fileno(), 0, access=mmap.ACCESS_READ) as ram:
            args.extend(["-chardev", f"socket,id=uart,fd={peer.fileno()}", "-serial", "chardev:uart"])
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  pass_fds=(*store.fds, peer.fileno()), bufsize=0) as vm:
                peer.close()
                try:
                    screens = _observe(vm, uart, folder, ram, before, images, fixture, case, frames)
                finally:
                    if vm.poll() is None:
                        vm.kill()
                        vm.wait(timeout=5)
            _check(ram, before, images, case, "exit")
        if case == "accepted":
            blocks = retained_trial._blocks(cold_store.as_retained(images.shelf))
            expected_store = expected_store[:512] + blocks[2] + blocks[1] + expected_store[1536:]
        if cold_trial._image(store, images.shelf, expected_store) != 3:
            raise RuntimeError("Unexpected progress after exit")
    final = fixture.path.stat()
    with fixture.path.open("rb") as stream:
        if (not os.path.samestat(initial, final) or final.st_size != initial.st_size
                or final.st_mtime_ns != initial.st_mtime_ns or final.st_ctime_ns != initial.st_ctime_ns
                or os.pread(stream.fileno(), 8192, user_fixture.P10_LBA * 512) != user_fixture.GUARD):
            raise RuntimeError("Card source or reserved prefix changed")
    count, data = _trace(trace, fixture, case, screens, int.from_bytes(
        images.shelf[ram_shelf.HEADER+8:ram_shelf.HEADER+10], "little"))
    row = dict(decision=code, selected="trial" if code == 5 else "none" if code == 24 else "fallback",
               request_cleared=True, resets=int(case == "cut_copy"), screens=screens,
               sector_reads=count, payload_reads=data)
    if archive:
        row.update(model="5.20.3", header_check=fixture.archive_profile,
                   directory_policy_applied=False, physical_device_verified=False)
    return row, expected_store


def run(qemu, tree, iomem, shelf, work):
    images = Images.build(tree, iomem, shelf)
    _, store = cold_store.prepare(shelf)
    cases, frames = {}, {}
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        root = Path(tmp).absolute()
        normal = images.rom(root)
        interrupt = images.rom(root, interrupt=True)
        originals = {rom: rom.read_bytes() for rom in (normal, interrupt)}
        if len(set(originals.values())) != 2:
            raise RuntimeError("Missing interrupted-copy diagnostic")
        for name in CASES:
            rom = interrupt if name == "cut_copy" else normal
            with tempfile.TemporaryDirectory(dir=root) as folder:
                try:
                    cases[name], store = _case(qemu, Path(folder), images, rom, root / "journal",
                                               name, frames, store)
                except Exception as exc:
                    exc.add_note("Simulated user-store boot " + name)
                    raise
            if rom.read_bytes() != originals[rom]:
                raise RuntimeError("ROM changed during storage rehearsal")
    if (set(frames) != {"home", "page", "second", "marked", "resume", "sleep", "rescue_sleep"}
            or len({frames[key]["panel_y4"] for key in ("home", "page", "second", "marked", "sleep")}) != 5):
        raise RuntimeError("Missing reader display evidence")
    return dict(simulation="passed", hardware_ready=False, physical_recovery_verified=False,
                physical_filesystem_verified=False, gpt_verified_on_device=False,
                card_sectors=layout.CAPACITY, p10_start=user_fixture.P10_LBA,
                filesystem_start=user_fixture.FS_LBA, filesystem_blocks=user_fixture.BLOCKS,
                protected_prefix_bytes=len(user_fixture.GUARD), card_write_commands=0,
                partition_1_to_9_reads=0, source_unchanged=True, snapshot_write_bytes=0,
                reader_sha256=images.candidate_sha256, fallback_sha256=images.fallback_sha256,
                payload_bytes=len(images.payload), records=images.records, cases=cases,
                recovered_page=2, recovered_bookmarks=1, wake_restored=True)


if __name__ == "__main__":
    import amaro
    _, metrics = amaro.room.fonts(amaro.OUT)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        root = Path(tmp)
        payload = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF, metrics, root))
        print(json.dumps(run(amaro.QEMU, amaro.LIVE_DTB.read_bytes(),
                             amaro.LIVE_DTB.with_name("iomem.txt").read_text(), payload, root),
                         indent=2))
