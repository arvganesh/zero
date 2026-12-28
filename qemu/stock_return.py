"""Stop a temporary high-RAM Zero trial and start stock in a fresh Bellatrix4 VM.

Only host-controlled cold restarts on disposable synthetic storage. No imported
disk images, physical target, installer, or persistent boot selector.
"""
import argparse
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import socket
import stat
import struct
import subprocess
import tempfile
import time

from . import (compare_bellatrix, cross_display, entry_audit, handoff_trial,
               high_trial as high, idle_card, ram_map, ram_shelf, stock_geometry as stock)

CASES = ("refused", "stalled", "reading")
OUTPUT = 0x47400000
ENTRY_SPIN = struct.pack("<I", 0xeafffffe)  # ARM branch to self, test RAM only
LOW_SIZE = high.LOW_END - high.RAM


def _variant(case, layout, kernel, tree, iomem, size, *, boot_watch=False):
    if case not in CASES:
        raise ValueError("Unknown cold restart test")
    if case == "refused":
        # Reserve the last MDP page to challenge the end of the new slot.
        altered = high._reserved(tree, OUTPUT + (4 << 20) - 4096)
        try:
            ram_map.validate(altered, kernel, size, iomem=iomem, high=True, bellatrix=True,
                             stock_return=boot_watch, boot_watch=boot_watch)
        except ValueError as error:
            if "overlaps" not in str(error):
                raise
        else:
            raise RuntimeError("Host missed a conflict with the MDP output")
        return kernel, altered
    if case == "stalled":
        entry = layout["segments"][0]
        start = entry["offset"]
        if (entry["start"] != high.ENTRY or entry["file_size"] < 4 or start < 0
                or start + 4 > len(kernel) or kernel[start:start+4] == ENTRY_SPIN):
            raise ValueError("Invalid stall fixture entry")
        return kernel[:start] + ENTRY_SPIN + kernel[start+4:], tree
    return kernel, tree


def _preload(memory, seed):
    # The model itself installs boot arguments and a 64-byte CPU handoff
    # in low RAM before ever running the test. Bound these exceptions to
    # prelaunch only. After launch compare the entire bank without exclusions.
    if (struct.unpack_from("<II", memory, 0x100) != (0x504c504c, 1 << 30)
            or struct.unpack_from("<QQ", memory, 0x1030) != (0x40000100, 0x44e00000)):
        raise RuntimeError("Unexpected virtual reset handoff")
    masked = hashlib.sha256()
    pos = 0
    for first, last in ((0, 0x100), (0x3dc, 0x1000), (0x1040, LOW_SIZE)):
        masked.update(b"\xa5" * (first - pos))
        masked.update(memory[first:last])
        pos = last
    if masked.digest() != seed:
        raise RuntimeError("Unexpected preload in first RAM bank")
    return high._digest(memory, high.RAM, high.LOW_END)


def _check_dma(trace, frames, *, expected=7):
    panel = [(high.IMG, OUTPUT), (0x15007f00, high.STAGING), (0x1500af00, OUTPUT)]
    writes = cross_display.register_writes(trace, tuple(addr for addr, _ in panel))
    if frames != expected or writes != panel * frames:
        raise RuntimeError("Wrong high display transfer sequence")
    touch = cross_display.register_writes(trace, (high.TX, high.RX))
    pairs = len(touch) // 2
    if pairs <= 2 or touch != [(high.TX, 0x47a01000), (high.RX, 0x47a01040)] * pairs:
        raise RuntimeError("Wrong high touch transfers")
    return pairs


def _stopped(monitor, case):
    # Observe a specific CPU state, never infer rejection from silence.
    if case == "refused":
        while f"r12={handoff_trial.ZERR:08x}" not in monitor.regs().lower():
            time.sleep(.01)
        monitor.command("stop")
        handoff_trial.verify_stop(monitor.regs(), 7, high=True)
        return dict(rejection=7)
    if case != "stalled":
        raise ValueError("Expected an early stop case")
    pc = re.compile(r"\bR15=46008000\b")
    while not pc.search(monitor.regs()):
        time.sleep(.01)
    for _ in range(3):
        time.sleep(.05)
        if not monitor.command("query-status")["running"] or not pc.search(monitor.regs()):
            raise RuntimeError("Early stall was not reproducible")
    monitor.command("stop")
    if not pc.search(monitor.regs()):
        raise RuntimeError("CPU advanced past the stall")
    return dict(stall_pc=high.ENTRY, running_samples=3)


def _observe(vm, uart, folder, memory, seed, layout, image, tree, shelf, case):
    mon = entry_audit.Monitor(vm, seconds=35)
    qmp = mon.command
    if qmp("query-status")["running"]:
        raise RuntimeError("CPU ran before memory inspection")
    idle_card.check_drive(qmp("query-block"))
    before = high._loaded(memory, _preload(memory, seed), layout, image, tree, shelf)
    outcome = _read_and_pause(mon, uart, folder, memory, before, shelf, case)
    qmp("quit")
    if vm.wait(timeout=5) or mon.resets:
        raise RuntimeError("Unexpected guest exit or reset")
    high._check(memory, before)
    return outcome


def _read_and_pause(mon, uart, folder, memory, before, shelf, case):
    qmp = mon.command
    writable = high._digest(memory, 0x46200000, 0x46300000)
    qmp("cont")
    if case == "reading":
        count = (len(shelf) - ram_shelf.HEADER) // ram_shelf.PAGE
        frames = high._read(qmp, uart, memory, before, folder, count, mdp=True, finish=False)
        if not qmp("query-status")["running"]:
            raise RuntimeError("Reader stopped before host intervention")
        qmp("stop")
        outcome = dict(frames=frames, last_page=2, marks=1, wake_matched=True)
    else:
        outcome = _stopped(mon, case)
        if high._digest(memory, 0x46200000, 0x46300000) != writable:
            raise RuntimeError("Early stop modified the writable image")
        outcome["writable_image_unchanged"] = True
    if qmp("query-status")["running"]:
        raise RuntimeError("Could not stop simulated CPU")
    idle_card.check_drive(qmp("query-block"))
    high._check(memory, before)
    return outcome


def _try_reader(qemu, folder, disk, case, layout, image, tree, shelf):
    trace = folder / "zero.trace"
    compare_bellatrix.launcher(folder / "test.dtb", high=True)
    # Use the identical raw disk and overlay mode for both VM launches.
    stock_args = stock._command(qemu, folder, disk)
    drive = stock_args[stock_args.index("-drive") + 1]
    args = [qemu, "-no-user-config", "-nodefaults", "-display", "none", "-nic", "none",
            "-no-reboot", "-no-shutdown", "-S", "-m", "1G", "-accel", "tcg,thread=multi",
            "-M", "mt8113-bellatrix4,board=amaro,device-profile=production,memory-backend=memory",
            "-object", "memory-backend-file,id=memory,size=1G,mem-path=ram,share=on",
            "-bios", "test.dtb", "-drive", drive, "-qmp", "stdio", *idle_card.trace_args(trace)]
    for name, contents, address in (("reader.elf", image, None), ("tree.dtb", tree, ram_map.DTB),
                                    ("shelf.bin", shelf, ram_map.SHELF_START)):
        with (folder / name).open("xb") as out:
            out.write(contents)
        args.extend(ram_shelf._loader(name, address))
    uart, peer = socket.socketpair()
    with uart, peer, (folder / "ram").open("x+b") as ram:
        ram.truncate(1 << 30)
        with mmap.mmap(ram.fileno(), 0) as memory:
            seed = high._seed(memory)
            fd = peer.fileno()
            args += ["-chardev", f"socket,id=uart,fd={fd}", "-serial", "chardev:uart"]
            with subprocess.Popen(args, cwd=folder, env=dict(os.environ, TMPDIR=str(folder)),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  pass_fds=(fd,), bufsize=0) as vm:
                peer.close()
                try:
                    outcome = _observe(vm, uart, folder, memory, seed, layout, image, tree, shelf, case)
                finally:
                    if vm.poll() is None:
                        vm.kill()
                        vm.wait(timeout=5)
    if not 0 < trace.stat().st_size <= 16 << 20:
        raise RuntimeError("Missing or oversized Zero I/O trace")
    raw = trace.read_bytes()
    io = idle_card.validate(raw, rejected=case != "reading")
    if case == "reading":
        outcome["touch_transfers"] = _check_dma(raw, outcome["frames"])
    return dict(**outcome, io=io, trial_sha256=hashlib.sha256(image).hexdigest(),
                first_bank_unchanged_after_load=True, resets=0, host_stopped=True)


def _identity(disk):
    info = disk.lstat()
    if (disk.name != "synthetic.raw" or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1 or info.st_size != stock.SIZE
            or stat.S_IMODE(info.st_mode) != 0o400):
        raise ValueError("Expected the private read-only generated disk")
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns


def _pair(qemu, case, layout, image, tree, shelf):
    # Each pair gets an independent blank directory and a freshly generated
    # disk. The two VM processes see the same base with independent overlays.
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        disk = stock._base(folder, True)
        identity, digest = _identity(disk), stock._digest(disk)
        zero = _try_reader(qemu, folder, disk, case, layout, image, tree, shelf)
        if _identity(disk) != identity or stock._digest(disk) != digest:
            raise RuntimeError("Synthetic disk changed before stock launch")
        linux = stock._start_stock(qemu, folder, disk, True, digest)
        if _identity(disk) != identity:
            raise RuntimeError("Synthetic disk was replaced during stock startup")
        return dict(zero=zero, stock=linux, same_base=True, checked_before_stock=True)


def _reader(*, guest_return=False, boot_watch=False, live_watch=False, live_journal=False,
            live_power=False, toprgu=False):
    live_journal = live_journal or live_power
    live_watch = live_watch or live_journal
    boot_watch = boot_watch or live_watch
    import amaro
    amaro.OUT.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        atlas, metrics = amaro.room.fonts(amaro.OUT)
        shelf = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF, metrics, Path(tmp)))
        features = ("sim-toprgu" if toprgu else "sim-live-power" if live_power else "sim-live-journal" if live_journal else
                    "sim-live-watch" if live_watch else "sim-boot-watch" if boot_watch else
                    "sim-stock-return" if guest_return else "high-ram,bellatrix-mdp")
        kernel = amaro.compile_micro(features, atlas=atlas, offline=True)
    tree = amaro.LIVE_DTB.read_bytes()
    iomem = amaro.LIVE_DTB.with_name("iomem.txt").read_text()
    layout = ram_map.validate(tree, kernel, len(shelf), iomem=iomem, high=True,
                              bellatrix=True, stock_return=guest_return or boot_watch or toprgu, toprgu=toprgu, boot_watch=boot_watch,
                              live_watch=live_watch, live_journal=live_journal, store=live_journal,
                              live_power=live_power, power=live_power)
    if (layout["segments"][0]["start"] != high.ENTRY or not layout["stock_linux"]
            or layout["stock_linux"]["kernel_overlaps"]):
        raise RuntimeError("Expected a relocated image outside the named Linux kernel ranges")
    return layout, kernel, tree, iomem, shelf


def run(qemu):
    """Use only the saved metadata, generated samples and checked release inputs."""
    stock.layout.audit(stock_report=None, partition_report=None)
    qemu = Path(qemu).resolve(strict=True)
    controls = idle_card.controls(qemu)
    layout, kernel, tree, iomem, shelf = _reader()
    cases = {}
    for case in CASES:
        image, trial = _variant(case, layout, kernel, tree, iomem, len(shelf))
        cases[case] = _pair(qemu, case, layout, image, trial, shelf)
    result = dict(simulation="passed", hardware_ready=False, synthetic=True,
                temporary_boot="unverified", recovery="unverified", verified_backup_bytes=0,
                host_selected=True, fresh_vm=True, physical_ownership_verified=False,
                user_area_bytes=stock.SIZE, firmware="5.20.3", stop_stage="dm-0 mounted",
                entry=high.ENTRY, staging=high.STAGING, mdp_output=OUTPUT,
                reader_sha256=hashlib.sha256(kernel).hexdigest(), kernel_overlaps=[],
                dtb_shortfall=layout["dtb"]["shortfall"], protected_bank_bytes=LOW_SIZE,
                controls=controls, cases=cases)
    check_result(result)
    return result


def check_result(result, reference=None):
    """All three cold starts must agree with the same formatted control."""
    if (result["simulation"] != "passed" or result["hardware_ready"] is not False
            or result["synthetic"] is not True or result["verified_backup_bytes"] != 0
            or result["recovery"] != "unverified" or result["temporary_boot"] != "unverified"
            or result["physical_ownership_verified"] is not False
            or result["host_selected"] is not True or result["fresh_vm"] is not True
            or set(result["cases"]) != set(CASES) or result["kernel_overlaps"]):
        raise RuntimeError("Inconsistent virtual cold restart evidence")
    if reference is None:
        reference = result["cases"]["reading"]["stock"]
    if (not reference["dm0_mounted"] or reference["user_store"] != "mounted"
            or reference["overlay_write_partitions"] != [10] or not reference["base_unchanged"]):
        raise RuntimeError("Incomplete stock cold start")
    for case, pair in result["cases"].items():
        zero = pair["zero"]
        io = zero["io"]
        if (pair["stock"] != reference or not pair["same_base"] or not pair["checked_before_stock"]
                or not zero["first_bank_unchanged_after_load"] or not zero["host_stopped"]
                or zero["resets"] or io["guest_block_reads"] or io["guest_block_writes"]
                or io["msdc_mmio"] or io["snapshot_setup_writes"] != 2
                or (zero["trial_sha256"] == result["reader_sha256"]) != (case != "stalled")):
            raise RuntimeError("Cold restart differs from its control")
        if case == "reading":
            if zero["frames"] != 7 or not zero["wake_matched"] or zero["marks"] != 1:
                raise RuntimeError("Missing active reading state")
        elif (not zero["writable_image_unchanged"]
              or (case == "refused" and zero["rejection"] != 7)
              or (case == "stalled" and zero["stall_pc"] != high.ENTRY)):
            raise RuntimeError("Incorrect early stop observation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
