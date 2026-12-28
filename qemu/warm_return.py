"""One host-requested QEMU system reset from Zero to archived Linux.

One Bellatrix4 process, one overlay and one temporary RAM file per trial.
QEMU performs a cold device reset. There is no physical warm reset claim,
persistent selector, imported disk, firmware edit or access to hardware.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import select
import socket
import struct
import subprocess
import tempfile
import time

from . import (compare_bellatrix, cross_display, entry_audit, high_trial as high, idle_card,
               ram_map, stock_geometry as stock, stock_return as cold, warm_trace)

RESET_PC = 0x40001000
MODEL_SLOT = RESET_PC - high.RAM + 56
STOCK_ADDR = 0x44e00000
PANEL = "/machine/soc/hwtcon"
TRACE_LIMIT = warm_trace.TRACE_LIMIT


class Monitor(entry_audit.Monitor):
    def event(self, answer):
        if answer.get("event") == "RESET" and (self.resets or answer.get("data") !=
                                                {"guest": False, "reason": "host-qmp-system-reset"}):
            raise RuntimeError("Unexpected reset source or count")
        super().event(answer)

    def checkpoint(self, state):
        status = self.command("query-status")
        if status["running"] is not False or status["status"] != state:
            raise RuntimeError("Expected a stopped virtual CPU")
        if state == "prelaunch":
            registers = self.regs()
            if (not re.search(r"\bPC=0*40001000\b", registers)
                    or not re.search(r"\bX12=0+\b", registers)):
                raise RuntimeError("Did not reach the model reset vector")
        return self._media(self.command("query-block"))

    def _media(self, devices):
        idle_card.check_drive(devices)
        drive = devices[0]["inserted"]
        return drive["node-name"], drive["file"], drive["backing_file"]

    def reset(self):
        if self.resets:
            raise RuntimeError("Reset before request")
        self.command("trace-event-set-state", name="memory_region_ops_*", enable=False)
        self.command("system_reset")
        while not self.resets:
            self.command("query-status")
        return self.checkpoint("prelaunch")


class Wire:
    """Retain UART read-ahead across the last Zero screen and reset."""
    def __init__(self, uart):
        self.fileno = uart.fileno
        self.sendall = uart.sendall
        self.uart = uart
        self.data = bytearray()

    def recv(self, size):
        data = self.uart.recv(size)
        if not data or len(self.data) + len(data) > 1 << 20:
            raise RuntimeError("Unexpected UART closure or output size")
        self.data.extend(data)
        return data

    def drain(self):
        while select.select([self.uart], [], [], 0)[0]:
            self.recv(16384)
        return bytes(self.data)


def _serial(zero, linux, case):
    if case not in cold.CASES or (case == "reading" and (
            zero.count(b"PASS ARM32 SVC") != 1 or zero.count(b"ROOM ") != 5
            or zero.count(b"POWER resumed") != 1)):
        raise RuntimeError("Missing or repeated reader session")
    if ((case != "reading" and zero) or any(key in zero for key in
        (b"U-Boot", b"Linux version", b"Starting kernel", stock.LOOP, stock.MOUNT))
            or any(key in linux for key in (b"PASS ARM32", b"ROOM ", b"PASS RAM shelf"))
            or linux.count(stock.MOUNT) != 1 or linux.count(stock.LOOP) != 1):
        raise RuntimeError("Mixed or repeated serial evidence")
    return stock._serial(linux, True)


def _command(qemu, folder, disk, fd):
    args = stock._command(qemu, folder, disk)
    args.remove("-no-reboot")
    args[args.index("-M")+1] += ",memory-backend=memory"
    args[args.index("file:uart")] = "chardev:uart"
    args += ["-S", "-qmp", "stdio", "-chardev", f"socket,id=uart,fd={fd}",
             "-object", "memory-backend-file,id=memory,size=1G,mem-path=ram,share=on"]
    for event in ("runstate_set", "qmp_enter_system_reset", "memory_region_ops_*"):
        args += ["-trace", "enable=" + event]
    return args


def _firmware(folder, memory):
    # Match each archived payload exactly, including the TEE image which
    # starts 40 KiB inside the end of the first simulated bank.
    for name, key, addr in (("u-boot.bin", "kernel", STOCK_ADDR),
                            ("tee.img", "tee", 0x42ff6000), ("tee.img", "trustedos", 0x43030000)):
        props = ram_map._nodes((folder / name).read_bytes())["/images/" + key]
        data = props["data"]
        if (props["load"] != struct.pack(">I", addr) or not data
                or memory[addr-high.RAM:addr-high.RAM+len(data)] != data):
            raise RuntimeError("Unexpected firmware mapping in virtual memory")


def _stage(folder, memory, layout, image, tree, shelf):
    # Write only the fresh VM's unloaded, high-RAM test slots before launch.
    compare_bellatrix.launcher(folder / "launcher.dtb", high=True)
    launcher = ram_map._nodes((folder / "launcher.dtb").read_bytes())["/images/kernel"]["data"]
    if len(launcher) != 20 or struct.unpack_from("<I", launcher, 16)[0] != high.ENTRY:
        raise RuntimeError("Unexpected high test launcher")
    items = [(high.BASE, launcher), (ram_map.DTB, tree), (ram_map.SHELF_START, shelf)]
    for seg in layout["segments"]:
        start, size = seg["offset"], seg["file_size"]
        items.append((seg["start"], image[start:start + size]))
    for addr, data in items:
        pos = addr - high.RAM
        if pos < cold.LOW_SIZE or pos + len(data) > len(memory) or any(memory[pos:pos+len(data)]):
            raise RuntimeError("Invalid test RAM placement")
        memory[pos:pos+len(data)] = data


def _select_once(memory, *, dispatch=False):
    # Bellatrix4 creates the 64-byte handoff in the virtual RAM file.
    # Select the test launcher only in its initial, paused instance. The
    # model's ROM reset must restore its original data without our help.
    if (struct.unpack_from("<QQ", memory, MODEL_SLOT - 8) != (0x40000100, STOCK_ADDR)
            or struct.unpack_from("<II", memory, 0x100) != (0x504c504c, 1 << 30)):
        raise RuntimeError("Unexpected initial emulator state")
    original = high._digest(memory, high.RAM, high.LOW_END)
    struct.pack_into("<Q", memory, MODEL_SLOT, 0x45800000 if dispatch else high.BASE)
    return original


def _panel(qmp, folder, frames, name):
    for key, count in (("mdp-writebacks", frames), ("mdp-writeback-failures", 0),
                       ("scanout-read-failures", 0)):
        if qmp("qom-get", path=PANEL, property=key) != count:
            raise RuntimeError("Unexpected display state at " + name + " for " + key)
    path = folder / (name + ".ppm")
    qmp("screendump", filename=str(path), format="ppm")
    return cross_display.luminance(path.read_bytes())


def _boot_stock(mon, wire, folder, overlay):
    wire.data.clear()
    mon.deadline = time.monotonic() + 60
    mon.command("cont")
    return _wait_stock(mon, wire, folder, overlay)


def _wait_stock(mon, wire, folder, overlay, *, resets=1, stop_at_loop=False):
    target = stock.LOOP if stop_at_loop else stock.MOUNT
    while target not in wire.data:
        left = mon.deadline - time.monotonic()
        if left <= 0 or (folder / "trace").stat().st_size > TRACE_LIMIT:
            raise RuntimeError("No bounded stock boot after reset")
        if select.select([wire.uart], [], [], min(left, .2))[0]:
            wire.recv(16384)
        if b"Kernel panic" in wire.data:
            raise RuntimeError("Stock kernel panic after reset")
    mon.command("stop")
    if mon.checkpoint("paused") != overlay or mon.resets != resets:
        raise RuntimeError("Unexpected overlay or guest reset during stock boot")
    return wire.drain()


def _observe(vm, uart, folder, memory, layout, image, tree, shelf, case):
    mon = Monitor(vm, seconds=40)
    wire = Wire(uart)
    overlay = mon.checkpoint("prelaunch")
    _firmware(folder, memory)
    original = _select_once(memory)
    seed = high._digest(memory, high.RAM, high.LOW_END)
    before = high._loaded(memory, seed, layout, image, tree, shelf)
    zero = cold._read_and_pause(mon, wire, folder, memory, before, shelf, case)
    if mon.checkpoint("paused") != overlay:
        raise RuntimeError("Overlay changed during Zero")
    _firmware(folder, memory)
    screen = _panel(mon.command, folder, zero.get("frames", 0), "before")
    uart_zero = wire.drain()
    if mon.reset() != overlay or wire.drain() != uart_zero:
        raise RuntimeError("Reset changed storage or emitted unexpected output")
    if high._digest(memory, high.RAM, high.LOW_END) != original:
        raise RuntimeError("Reset did not restore the initial first RAM bank")
    _firmware(folder, memory)
    high._check(memory, (original, *before[1:]))
    if screen != _panel(mon.command, folder, 0, "after"):
        raise RuntimeError("Unexpected panel image after reset")
    if wire.drain() != uart_zero:
        raise RuntimeError("Unexpected serial activity before stock launch")
    linux = _boot_stock(mon, wire, folder, overlay)
    serial = _serial(uart_zero, linux, case)
    mon.command("quit")
    if vm.wait(timeout=5) or mon.resets != 1:
        raise RuntimeError("Unexpected VM exit or reset count")
    return zero, serial


@contextmanager
def _machine(qemu, folder, disk, layout, image, tree, shelf, *, extra=(), journal=None,
             dispatch=None, clock_shift=None, panel_peer=None, single_thread=False, invalid_mem=False):
    uart, peer = socket.socketpair()
    with uart, peer, (folder / "ram").open("x+b") as ram:
        ram.truncate(1 << 30)
        with mmap.mmap(ram.fileno(), 0) as memory:
            if dispatch is None:
                _stage(folder, memory, layout, image, tree, shelf)
            else:
                dispatch.stage(memory)
            fd = peer.fileno()
            args = [*_command(qemu, folder, disk, fd), *extra]
            if invalid_mem:
                args[args.index("-d") + 1] = "cpu,invalid_mem"
            if single_thread:
                if clock_shift is not None:
                    raise ValueError("Counted runs already set their CPU scheduling mode")
                args[args.index("tcg,thread=multi")] = "tcg,thread=single"
            if clock_shift is not None:
                if dispatch is None:
                    raise ValueError("Counted startup requires the ARM loader")
                args = stock._counted(args, clock_shift)
            inherited = (fd,)
            if panel_peer is not None:
                args += ["-chardev", f"socket,id=panel,fd={panel_peer.fileno()}",
                         "-qtest", "chardev:panel", "-qtest-log", "/dev/null"]
                inherited += (panel_peer.fileno(),)
            if journal is not None:
                args.extend(journal.qemu_args())
                inherited += journal.fds
            with subprocess.Popen(args, cwd=folder, env=dict(os.environ, TMPDIR=str(folder)),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  pass_fds=inherited, bufsize=0) as vm:
                peer.close()
                try:
                    yield vm, uart, memory
                finally:
                    if vm.poll() is None:
                        vm.kill()
                        vm.wait(timeout=5)


def _trial(qemu, folder, disk, case, layout, image, tree, shelf):
    with _machine(qemu, folder, disk, layout, image, tree, shelf) as (vm, uart, memory):
        zero, serial = _observe(vm, uart, folder, memory, layout, image, tree, shelf, case)
    trace = folder / "trace"
    if not 0 < trace.stat().st_size <= TRACE_LIMIT:
        raise RuntimeError("Missing or oversized trace")
    io, linux = warm_trace.validate(trace.read_bytes(), case)
    zero.update(io=io, trial_sha256=hashlib.sha256(image).hexdigest())
    return dict(zero=zero, stock=dict(**serial, **linux),
                same_overlay=True, host_resets=1, reset_pc=RESET_PC, first_bank_restored=True,
                firmware_unchanged=True, panel_retained=True, writebacks_after_reset=0)


def _pair(qemu, case, layout, image, tree, shelf):
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        result = _trial(qemu, folder, disk, case, layout, image, tree, shelf)
        if cold._identity(disk) != identity or stock._digest(disk) != digest:
            raise RuntimeError("Base disk changed during reset rehearsal")
        result["stock"]["base_unchanged"] = True
        return result


def run(qemu):
    stock.layout.audit(stock_report=None, partition_report=None)
    qemu = Path(qemu).resolve(strict=True)
    layout, kernel, tree, iomem, shelf = cold._reader()
    cases = {}
    for case in cold.CASES:
        image, trial = cold._variant(case, layout, kernel, tree, iomem, len(shelf))
        cases[case] = _pair(qemu, case, layout, image, trial, shelf)
    result = dict(simulation="passed", synthetic=True, hardware_ready=False, recovery="unverified",
                  temporary_boot="unverified", verified_backup_bytes=0, firmware="5.20.3",
                  user_area_bytes=stock.SIZE, reader_sha256=hashlib.sha256(kernel).hexdigest(),
                  reset="host-qmp-system-reset", fresh_vm_between_stages=False,
                  automatic_fallback_verified=False, cases=cases)
    check_result(result)
    return result


def check_result(result, reference=None):
    if (result["simulation"] != "passed" or result["synthetic"] is not True
            or result["hardware_ready"] is not False or result["temporary_boot"] != "unverified"
            or result["recovery"] != "unverified" or result["verified_backup_bytes"] != 0
            or result["fresh_vm_between_stages"] is not False or result["automatic_fallback_verified"] is not False
            or result["reset"] != "host-qmp-system-reset" or set(result["cases"]) != set(cold.CASES)
            or result["user_area_bytes"] != stock.SIZE or result["firmware"] != "5.20.3"):
        raise RuntimeError("Inconsistent same-process reset evidence")
    if reference is None:
        reference = result["cases"]["reading"]["stock"]
    if (not reference["dm0_mounted"] or not reference["init_started"] or reference["partitions"] != 10
            or reference["user_store"] != "mounted" or reference["overlay_write_partitions"] != [10]
            or not reference["base_unchanged"] or not reference["stock_arm32_entry"]
            or reference["kernel_read_bytes"] != stock.INPUTS["boot.img"][0]
            or not reference["p8_read_after_entry"] or not reference["p10_header_read"]):
        raise RuntimeError("Incomplete stock restart")
    for case, pair in result["cases"].items():
        zero = pair["zero"]
        io = zero["io"]
        if (pair["stock"] != reference or pair["host_resets"] != 1 or pair["reset_pc"] != RESET_PC
                or not pair["same_overlay"] or not pair["first_bank_restored"] or not pair["firmware_unchanged"]
                or not pair["panel_retained"] or pair["writebacks_after_reset"] != 0
                or io["snapshot_setup_writes"] != 2 or io["guest_block_reads"] or io["guest_block_writes"]
                or io["msdc_mmio"] or io["hardware_ready"] is not False
                or (zero["trial_sha256"] == result["reader_sha256"]) != (case != "stalled")):
            raise RuntimeError("Reset differs from expected behavior")
        if case == "reading":
            if (zero["frames"] != 7 or zero["last_page"] != 2 or zero["marks"] != 1
                    or not zero["wake_matched"] or io["touch_transfers"] <= 2):
                raise RuntimeError("Missing reading activity")
        elif (not zero["writable_image_unchanged"] or (case == "refused" and zero["rejection"] != 7)
              or (case == "stalled" and (zero["stall_pc"] != high.ENTRY or zero["running_samples"] != 3))):
            raise RuntimeError("Unexpected stop condition")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
