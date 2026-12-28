"""Exercise single-use ARM32 trial selection and autonomous reset in amaro32."""
import hashlib
import json
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import time
import zlib

from . import (battery, entry_audit, fault_record, native_image, ram_map, ram_shelf,
               readiness, return_elf, return_map, return_trial)

BASE, LENGTH = 0x45800000, 0x14000
OFFSET = 0x7000
MAGIC = int.from_bytes(b"TRY1", "little")
BUDGET = 31_000_000_000
STALL_BUDGET = 1_000_000_000
# variant, first ROM decision, expected autonomous resets
CASES = {
    "empty": ("return_reader", 1, 0),
    "torn": ("return_reader", 2, 0),
    "damaged": ("return_reader", 4, 0),
    "accepted": ("return_reader", 5, 0),
    "idle_entry": ("trial_sleep", 5, 1),
    "stalled_after_check": ("trial_spin", 5, 1),
    "late_expiry": ("return_reader", 5, 1),
}


class Monitor(entry_audit.Monitor):
    def __init__(self, vm):
        self.expirations = 0
        super().__init__(vm, seconds=15)

    def event(self, answer):
        event, data = answer.get("event"), answer.get("data", {})
        if event == "WATCHDOG":
            if self.expirations or self.resets or data.get("action") != "reset":
                raise RuntimeError("Unexpected boot expiry")
            self.expirations += 1
        elif event == "RESET":
            if (self.expirations != 1 or self.resets or data.get("guest") is not True
                    or data.get("reason") != "guest-reset"):
                raise RuntimeError("Unexpected reset source or repeated boot")
            self.resets += 1

    def verify(self, expected):
        count = self.command("qom-get", path="/machine/boot-deadline", property="expirations")
        if (count, self.expirations, self.resets) != (expected,) * 3:
            raise RuntimeError(f"Expected {expected} expirations, got {count}, events {self.expirations}, resets {self.resets}")


def _rom(folder):
    code = Path(__file__).with_name("boot_once_rom.rs")
    binary = folder / "selector.bin"
    subprocess.run(["rustc", "--edition", "2024", "--target", "aarch64-unknown-none",
                    "-C", "panic=abort", "-C", "link-arg=-T" + str(code.with_name("reset.ld")),
                    "-C", "link-arg=--oformat=binary", "-C", "opt-level=s", "-Dwarnings",
                    code, "-o", binary], check=True, timeout=30)
    if not 0 < binary.stat().st_size <= 65536:
        raise ValueError("Invalid trial ROM size")
    return binary


def _flat(binary):
    path, image = binary
    data = path.read_bytes()
    if return_elf.audit(data, BASE) != image:
        raise RuntimeError("Trial changed since validation")
    raw = bytearray(LENGTH)
    for seg in image["segments"]:
        if seg["file_size"]:
            start = seg["start"] - BASE
            off, size = seg["offset"], seg["file_size"]
            if not 0 <= start < start + size <= LENGTH:
                raise ValueError("Trial outside checked window")
            raw[start:start+size] = data[off:off+size]
    return bytes(raw)


def _inputs(name, raw):
    crc = zlib.crc32(raw)
    ticket = struct.pack("<4I", MAGIC, crc, ~crc & 0xffffffff, ~MAGIC & 0xffffffff)
    if name == "empty":
        ticket = bytes(16)
    elif name == "torn":
        ticket = ticket[:12] + bytes(4)
    elif name == "damaged":
        raw = bytes([raw[0] ^ 1]) + raw[1:]
    return raw, ticket


def _record(name, words, stack):
    _, reason, resets = CASES[name]
    if words != (0, 0, 0, 0, 1 + resets, reason, 1 if resets else reason):
        raise RuntimeError(f"Invalid trial consumption or selection in {name}")
    expected = (struct.pack("<4I", 0, 4, 10, return_trial.RETURNED)
                if name in ("accepted", "stalled_after_check", "late_expiry") else bytes(16))
    if stack != expected:
        raise RuntimeError(f"Unexpected ARM32 diagnostic result in {name}")


def _observe_stall(monitor, name, flat):
    """Confirm the precise wait site before a reset, without issuing stop or reset."""
    limit = time.monotonic() + 0.8
    while time.monotonic() < limit:
        regs = return_trial._regs(monitor.regs())
        pc = regs.get(15, 0)
        if name == "idle_entry":
            # On WFI the architectural PC points to the instruction after it.
            stalled = pc == BASE + 4 and flat[:4] == struct.pack("<I", 0xe320f003)
        else:
            stalled = (BASE <= pc <= BASE + len(flat) - 4 and pc % 4 == 0
                       and regs.get(12) == return_trial.RETURNED
                       and flat[pc-BASE:pc-BASE+4] == struct.pack("<I", 0xeafffffe))
        if stalled:
            monitor.verify(0)
            return
        time.sleep(.002)
    raise RuntimeError("Candidate did not reach its expected stall before expiry")


def _reader(vm, uart, name, count, flat):
    """Observe only. The Mac never initiates a reset or selects a destination."""
    resets = CASES[name][2]
    monitor = Monitor(vm)
    if monitor.command("query-block"):
        raise RuntimeError("Unexpected storage at trial entry")
    monitor.verify(0)
    monitor.command("cont")
    if name in ("idle_entry", "stalled_after_check"):
        _observe_stall(monitor, name, flat)
    uart.settimeout(12)
    with uart.makefile("rb") as stream:
        def expect(prefix):
            line = stream.readline(1024)
            if not line.startswith(prefix) or not line.endswith(b"\n"):
                raise RuntimeError(f"Missing reader step {prefix!r}")

        def home():
            for prefix in (b"PASS EL0 ", b"PASS ARM32 ", b"PASS AO5 ",
                           f"PASS RAM shelf records={count}\n".encode(),
                           b"ROOM Home page=1 "):
                expect(prefix)

        home()
        if name == "late_expiry":
            monitor.verify(0)
            uart.sendall(b"rn")
            expect(b"ROOM Read page=1 ")
            expect(b"ROOM Read page=2 ")
            # The active reader has configured GIC, timer, touch and display.
            # Withhold further input and let the independent timer expire.
            home()
        monitor.verify(resets)
        uart.sendall(b"rznq")
        for prefix in (b"ROOM Read page=1 ", b"POWER standby key", b"POWER resumed"):
            expect(prefix)
        # Wake can include a redraw. Accept only a known reader event.
        line = stream.readline(1024)
        if line.startswith(b"ROOM Read page=1 "):
            line = stream.readline(1024)
        if line != b"DONE micro\n" or vm.wait(timeout=4):
            raise RuntimeError("Reader did not exit after wake")


def _case(qemu, folder, reader, rom, name, flat, count):
    folder.mkdir(mode=0o700)
    trial, ram, trace = (folder / item for item in ("trial", "ram", "trace"))
    raw, request = _inputs(name, flat)
    trial.write_bytes(raw)
    with ram.open("x+b") as out:
        out.truncate(1 << 30)
        out.seek(OFFSET)
        out.write(request)
    _, reason, resets = CASES[name]
    budget = 3_000_000_000 if name == "late_expiry" else STALL_BUDGET if resets else BUDGET
    uart, guest = socket.socketpair()
    with uart, guest, fault_record.watch(ram):
        fd = guest.fileno()
        args = [qemu, "-M", "amaro32,memory-backend=memory", "-accel", "tcg",
                "-nodefaults", "-display", "none", "-nic", "none", "-S", "-bios", rom,
                "-action", "watchdog=reset",
                "-global", f"amaro-boot-deadline.timeout-ns={budget}",
                "-global", "amaro-boot-deadline.once=on",
                "-object", "memory-backend-file,id=memory,size=1G,mem-path="
                + str(ram).replace(",", ",,") + ",share=on",
                "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,"),
                "-qmp", "stdio", "-chardev", f"socket,id=uart,fd={fd}", "-serial", "chardev:uart",
                *ram_shelf._loader(trial, BASE), *ram_shelf._loader(reader / "reader.elf"),
                *ram_shelf._loader(reader / "tree.dtb", ram_map.DTB),
                *ram_shelf._loader(reader / "shelf.bin", ram_map.SHELF_START), *battery.loader()]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              pass_fds=(fd,), bufsize=0) as vm:
            guest.close()
            try:
                _reader(vm, uart, name, count, raw)
            except Exception as error:
                error.add_note(f"Boot trial {name}")
                raise
            finally:
                if vm.poll() is None:
                    vm.kill()
                    vm.wait(timeout=2)
    if readiness.trace_counts(trace)["mmc"]:
        raise RuntimeError("Unexpected storage during trial")
    with ram.open("rb") as f:
        f.seek(OFFSET)
        words = struct.unpack("<7I", f.read(28))
        f.seek(BASE - ram_map.DRAM[0] + 0x1c000 - 16)
        _record(name, words, f.read(16))
    return dict(first_decision=reason, last_decision=words[6], boots=words[4], resets=resets,
                virtual_budget_ns=budget, request_cleared=True, outcome="read, sleep, wake, exit")


def run(qemu, reader):
    reader = Path(reader).absolute()
    kernel, dtb, shelf = (reader / name for name in ("reader.elf", "tree.dtb", "shelf.bin"))
    data, tree, size = kernel.read_bytes(), dtb.read_bytes(), shelf.stat().st_size
    identity = native_image.audit(data, ram_shelf=True)
    ram_map.validate(tree, data, size)
    if (return_elf.BASES[0] != BASE or BASE + return_map.SIZE > ram_map.SHELF_START
            or native_image.ENTRY != 0x40008000 or ram_map.DTB != 0x44000000):
        raise ValueError("Boot selector addresses disagree with reader layout")
    reserved, _ = ram_map._tree(tree)
    ram_map._disjoint([*reserved, (BASE, BASE + return_map.SIZE, "trial"),
                       (ram_map.DRAM[0], native_image.ENTRY, "trial scratch")])
    payload = shelf.read_bytes()
    count = (size - ram_shelf.HEADER) // ram_shelf.PAGE
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        rom = _rom(root)
        flats = {cfg: _flat(return_trial._build(root, BASE, cfg))
                 for cfg in sorted({v[0] for v in CASES.values()})}
        if len(set(flats.values())) != 3 or flats["trial_sleep"][:4] != struct.pack("<I", 0xe320f003):
            raise RuntimeError("Missing distinct trials or ARM WFI entry")
        cases = {name: _case(qemu, root / name, reader, rom, name, flats[variant], count)
                 for name, (variant, _, _) in CASES.items()}
        if kernel.read_bytes() != data or dtb.read_bytes() != tree or shelf.read_bytes() != payload:
            raise RuntimeError("Diskless reader changed during trial")
        return dict(reader_sha256=identity["sha256"], rom_sha256=hashlib.sha256(rom.read_bytes()).hexdigest(),
                    trial_sha256={v: hashlib.sha256(b).hexdigest() for v, b in flats.items()},
                    cases=cases, hardware_ready=False, simulation="passed", mmc_events=0,
                    recovery_target="QEMU RAM reader", physical_recovery_verified=False)


if __name__ == "__main__":
    import amaro
    amaro.OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as root:
        amaro.reading_room(Path(root), amaro.LIVE_DTB, amaro.DEMO_SHELF, ram_shelf=True)
        print(json.dumps(run(amaro.QEMU, root), indent=2))
