"""Interrupt archived Linux at two different mounts after Zero returns to it.

Each case uses one private, generated stock disk in one Bellatrix4 process.
One guest restart leaves Zero, then one QMP reset interrupts stock Linux.
Only temporary simulator inputs are accepted. No device access.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from stock.arm32 import user_superblock
from . import (guest_return as guest, recovery_stage, remount_trace as trace, stock_geometry as stock,
               stock_return as cold, user_fixture, warm_return as warm, warm_trace)


ROOT = Path(__file__).resolve().parents[1]
COMPLETE = b"EXT4-fs (loop0): recovery complete"
USER = b"INFO:Mounted /mnt-us (/dev/loop0) fs_type=ext4"
CASES = ("user_mount", "system_mount")


class Monitor(guest.Monitor):
    interrupting = False

    def event(self, answer):
        if self.interrupting and answer.get("event") == "RESET":
            if self.resets != 1 or answer.get("data") != {"guest": False, "reason": "host-qmp-system-reset"}:
                raise RuntimeError("Expected a single host interruption of stock Linux")
            self.resets += 1
            self.interrupting = False
        else:
            super().event(answer)

    def interrupt(self, overlay):
        # Only this operation permits a host reset. The reader must already
        # have requested and completed its own restart on this virtual card.
        if (self.resets != 1 or self.interrupting or self.finished
                or self.checkpoint("paused") != overlay):
            raise RuntimeError("Wrong boot phase or virtual disk before interruption")
        self.interrupting = True
        warm.Monitor.command(self, "system_reset")
        while self.interrupting:
            self.event(self.message())
        if self.checkpoint("prelaunch") != overlay:
            raise RuntimeError("Overlay changed during stock reset")


def _fixture(folder, disk):
    """Map the generated journal through e2fsprogs before starting either CPU."""
    info = user_fixture._archive(disk).archive_profile
    if (not info["internal_journal"] or info["recovery_indicated"] or info["issues"]
            or info["metadata_checksum"] != "matched" or info["block_bytes"] != 4096):
        raise RuntimeError("Expected a clean, journaled ext4 fixture")
    fields = user_fixture._run(folder, "dumpe2fs", "-h", "volume")
    if (not re.search(r"^Filesystem state: +clean$", fields, re.M)
            or not re.search(r"^Journal start: +0$", fields, re.M)):
        raise RuntimeError("Expected an empty internal journal")
    inode = re.findall(r"^Journal inode: +([0-9]+)$", fields, re.M)
    if len(inode) != 1 or not 0 < int(inode[0]) <= info["inodes"]:
        raise RuntimeError("Invalid journal inode")
    block = int(user_fixture._run(folder, "debugfs", "-R", f"bmap <{inode[0]}> 0", "volume"))
    if not 0 < block < info["blocks"]:
        raise RuntimeError("Invalid journal start")
    offset = block * user_fixture.BLOCK
    with (folder / "volume").open("rb") as volume, disk.open("rb") as card:
        data = os.pread(volume.fileno(), user_fixture.BLOCK, offset)
        if (len(data) != user_fixture.BLOCK or not any(data)
                or os.pread(card.fileno(), len(data), user_fixture.FS_START + offset) != data):
            raise RuntimeError("The generated virtual card lacks its journal header")
        witness = int(user_fixture._run(folder, "debugfs", "-R", "bmap /edata/ZERO.BIN 0", "volume"))
        if not 0 < witness < info["blocks"] or witness == block:
            raise RuntimeError("Unusable sample block")
        original = os.pread(card.fileno(), 4096, user_fixture.FS_START)
        sample = os.pread(card.fileno(), 4096, user_fixture.FS_START + witness*4096)
        if sample != b"Zero simulation only\n".ljust(4096, b"\0") or len(original) != 4096:
            raise RuntimeError("Invalid sample contents")
    return block, witness, original, sample


def _read_block(folder, index):
    # The read-only endpoint exists only in this run's private directory.
    # Limit the client to an exact 4 KiB slice of the generated node.
    if type(index) is not int or not 0 <= index < user_fixture.BLOCKS:
        raise ValueError("Invalid filesystem block")
    offset = user_fixture.FS_START + index * user_fixture.BLOCK
    source = (f"driver=raw,offset={offset},size=4096,file.driver=nbd,"
              "file.server.type=unix,file.server.path=inspection.sock,file.export=card")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / "block"
        subprocess.run(["qemu-img", "convert", "--image-opts", "-O", "raw", source, str(path)],
                       cwd=folder, check=True, timeout=8, stdin=subprocess.DEVNULL)
        if path.stat().st_size != 4096:
            raise RuntimeError("Incomplete inspection")
        return path.read_bytes()


def _state(original, current, sample, observed):
    if (len(original) != 4096 or len(current) != 4096 or len(sample) != 4096 or sample != observed
            or original[:1024] != current[:1024] or original[2048:] != current[2048:]):
        raise RuntimeError("Unexpected change outside the ext4 header")
    identity, _, _ = user_superblock._header(original[1024:2048], 0)
    now, info, issues = user_superblock._header(current[1024:2048], 0)
    if (identity != now or not info["archive_settings_match"] or not info["internal_journal"]
            or info["metadata_checksum"] != "matched"
            or issues != (["journal recovery indicated"] if info["recovery_indicated"] else [])):
        raise RuntimeError("Unexpected filesystem identity, features or errors")
    return info["recovery_indicated"]


def _inspect(mon, folder, overlay, fixture, state):
    _, witness, original, sample = fixture
    if mon.checkpoint(state) != overlay:
        raise RuntimeError("Wrong overlay for inspection")
    mon.command("nbd-server-start", addr={"type": "unix", "data": {"path": "inspection.sock"}})
    try:
        mon.command("block-export-add", **{"type": "nbd", "id": "view", "node-name": overlay[0],
                                           "name": "card", "writable": False})
        header = _read_block(folder, 0)
        observed = _read_block(folder, witness)
    finally:
        mon.command("nbd-server-stop")
    if mon.checkpoint(state) != overlay:
        raise RuntimeError("Overlay changed during inspection")
    return header, _state(original, header, sample, observed)


def _serial(data, *, first, early):
    stop_at_loop = first and early
    if first:
        row = guest._serial(data, boot_mib=4, stop_at_loop=stop_at_loop)
        linux = data.split(guest.CONFIRMED)[1]
    else:
        linux = data
        if any(x in linux for x in (b"ROOM ", b"PASS ARM32", b"RETURN ", b"POWER standby", b"DONE micro")):
            raise RuntimeError("Zero ran again during the second Linux boot")
        row = stock._serial(linux, True, boot_mib=4)
    if row.pop("linux_boot_areas") != [4 << 20]*2:
        raise RuntimeError("Wrong reported boot area size")
    lines = [re.sub(rb"^\[ *[0-9]+\.[0-9]+\] +", b"", line.strip()) for line in linux.splitlines()]
    recovery = early and not first
    observed = [line for line in lines if line.startswith(b"EXT4-fs (loop0):") and b"recover" in line.lower()]
    if observed != ([COMPLETE] if recovery else []):
        raise RuntimeError("Unexpected loop0 recovery sequence")
    if recovery:
        resize = f"loop0: detected capacity change from {stock.P10.size // 512} to {stock.user_mount.LOOP_SECTORS}".encode()
        if not linux.index(resize) < linux.index(COMPLETE) < linux.index(stock.LOOP):
            raise RuntimeError("Recovery outside loop0 mount window")
    if not stop_at_loop and (lines.count(USER) != 1 or not
                            linux.index(stock.LOOP) < linux.index(USER) < linux.index(stock.MOUNT)):
        raise RuntimeError("Missing stock user mount confirmation")
    return row


def _observe(vm, uart, memory, folder, inputs, early, fixture):
    mon, wire, overlay, reader = guest._start(vm, uart, folder, memory, *inputs, monitor=Monitor)
    model = stock._boot_model(mon.command, 4)
    guest._confirm(mon, reader, folder)
    first = warm._wait_stock(mon, wire, folder, overlay, stop_at_loop=early)
    before = _serial(first, first=True, early=early)
    prompts = [recovery_stage.after_init(first.split(guest.CONFIRMED)[1])]
    header, dirty = _inspect(mon, folder, overlay, fixture, "paused")
    if dirty is not early:
        raise RuntimeError("Unexpected recovery flag at interruption")
    mon.interrupt(overlay)
    if _inspect(mon, folder, overlay, fixture, "prelaunch") != (header, dirty):
        raise RuntimeError("Disk contents changed across the reset")
    warm._firmware(folder, memory)
    if wire.drain() != first or stock._boot_model(mon.command, 4) != model:
        raise RuntimeError("Unexpected activity between stock boots")
    wire.data.clear()
    mon.deadline = time.monotonic() + 60
    mon.command("cont")
    second = warm._wait_stock(mon, wire, folder, overlay, resets=2)
    after = _serial(second, first=False, early=early)
    prompts.append(recovery_stage.after_init(second))
    _, still_dirty = _inspect(mon, folder, overlay, fixture, "paused")
    if still_dirty:
        raise RuntimeError("Unexpected pending recovery after the second system mount")
    mon.finished = True
    mon.command("quit")
    if vm.wait(timeout=5) or mon.resets != 2 or mon.interrupting:
        raise RuntimeError("Unexpected emulator exit or reset history")
    return before, after, model, reader.frames + 1, [dirty, dirty, still_dirty], prompts


def _case(qemu, inputs, early):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        fixture = _fixture(folder, disk)
        with warm._machine(qemu, folder, disk, *inputs, extra=("-trace", "enable=arm_psci_call")) as vm:
            before, after, model, frames, flags, prompts = _observe(*vm, folder, inputs, early, fixture)
        path = folder / "trace"
        if not 0 < path.stat().st_size <= warm_trace.TRACE_LIMIT:
            raise RuntimeError("Missing or oversized remount trace")
        result = trace.validate(path.read_bytes(), frames, stop_at_loop=early,
                                journal_block=fixture[0], witness_block=fixture[1])
        if cold._identity(disk) != identity or stock._digest(disk) != digest:
            raise RuntimeError("Read-only base changed")
        result["first"].update(before, base_unchanged=True)
        result["second"].update(after, base_unchanged=True)
        return dict(**result, frames=frames, boot_model=model, guest_resets=1, host_resets=1,
                    same_overlay=True, initial_journal_clean=True, recovery_completed=[False, early],
                    recovery_flags=flags, same_header_across_reset=True, sample_block_unchanged=True,
                    menu_after_init=prompts)


def run(qemu):
    stock.layout.audit(stock_report=None, partition_report=None)
    binary = Path(qemu).resolve(strict=True)
    layout, image, tree, _, shelf = cold._reader(guest_return=True)
    menu = recovery_stage.archived()
    inputs = layout, image, tree, shelf
    cases = {name: _case(binary, inputs, name == "user_mount") for name in CASES}
    result = dict(simulation="passed", synthetic=True, hardware_ready=False, verified_backup_bytes=0,
                  temporary_boot="unverified", recovery="unverified", physical_power_loss_verified=False,
                  transaction_replay_verified=False, firmware="5.20.3", profile="sim-stock-return",
                  reader_sha256=hashlib.sha256(image).hexdigest(), user_area_bytes=stock.SIZE, cases=cases, menu=menu)
    previous = json.loads((ROOT / "docs/guest-return.json").read_bytes())
    control = json.loads((ROOT / "docs/zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
    check_result(result, previous, control)
    return result


def check_result(report, previous, control):
    """Compare both interrupted startups with the original guest and stock trials."""
    if (report["simulation"] != "passed" or report["synthetic"] is not True
            or report["hardware_ready"] is not False or report["recovery"] != "unverified"
            or report["temporary_boot"] != "unverified" or report["verified_backup_bytes"] != 0
            or report["physical_power_loss_verified"] is not False
            or report["transaction_replay_verified"] is not False
            or report["firmware"] != "5.20.3" or report["user_area_bytes"] != stock.SIZE
            or report["profile"] != "sim-stock-return" or set(report["cases"]) != set(CASES)
            or report["reader_sha256"] != previous["reader_sha256"]
            or not re.fullmatch("[0-9a-f]{64}", report["reader_sha256"])):
        raise RuntimeError("Wrong simulator scope or reader identity")
    if report["menu"] != dict(init_link="/bin/recovery-util", prompt_in_initrd=True,
                               requires_running_linux=True, independent_restore_verified=False):
        raise RuntimeError("Unexpected recovery menu scope")
    if (previous["stock"] != control or control["base_unchanged"] is not True
            or control["dm0_mounted"] is not True or control["user_store"] != "mounted"
            or control["overlay_write_partitions"] != [10] or control["partitions"] != 10):
        raise RuntimeError("Incomplete independent stock control")
    for name, row in report["cases"].items():
        early = name == "user_mount"
        before = (dict(control, p8_read_after_entry=False, dm0_mounted=False, waveform_warning=False)
                  if early else control)
        if (row["io"] != previous["io"] or row["frames"] != 14 or row["guest_resets"] != 1
                or row["host_resets"] != 1 or row["same_overlay"] is not True
                or row["boot_model"] != dict(boot_area_bytes=4 << 20, in_memory=True)
                or row["first"] != before or row["second"] != control
                or row["io"]["guest_block_reads"] or row["io"]["guest_block_writes"] or row["io"]["msdc_mmio"]
                or row["io"]["snapshot_setup_writes"] != 2 or row["io"]["touch_transfers"] != 22):
            raise RuntimeError("Unexpected reader, reset, card or stock boot in " + name)
        if (row["menu_after_init"] != [True, True] or row["initial_journal_clean"] is not True or row["same_header_across_reset"] is not True
                or row["host_inspection_reads"] != 6 or row["host_inspection_bytes"] != 24576
                or row["sample_block_unchanged"] is not True
                or row["recovery_flags"] != [early, early, False]
                or row["recovery_completed"] != [False, early]
                or row["journal_header_reads"] != [1, 1]
                or row["superblock_writes"] != ([1, 2] if early else [2, 2])
                or row["journal_header_writes"] != ([0, 3] if early else [3, 0])):
            raise RuntimeError("Unexpected filesystem recovery evidence in " + name)
        # Consecutive 4 KiB requests may merge. Check bytes independently.
        if (row["write_bytes"] != ([4096, 36864] if early else [36864, 8192])
                or len(row["writes"]) != 2 or any(type(n) is not int for n in row["writes"])
                or row["writes"][int(early)] not in (8, 9)
                or row["writes"][int(not early)] != (1 if early else 2)):
            raise RuntimeError("Unexpected ext4 initialization activity in " + name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", required=True, type=Path)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
