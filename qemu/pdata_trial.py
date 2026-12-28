"""Isolate version-record lookup on a generated persistent volume in QEMU.

Both synthetic control disks are identical except for one directory-entry
byte in a freshly generated ext3 volume. No user-supplied media are accepted.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import struct
import tempfile

from . import (idle_card, stock_geometry as stock, toprgu_return as trial,
               toprgu_trace as trace, user_fixture, warm_return as warm)

P5, P7 = trace.PARTS[5], trace.PARTS[7]
BLOCK = 4096
SITES = (P7.start, P7.start + P7.size // 2, P7.end - BLOCK)
SAMPLES = tuple(bytes([i]) * BLOCK for i in (73, 141, 212))
FILENAME = b"v_h.txt"
MARK = b"qmp_enter_query_name {}\n"


def _volume(folder):
    # _base has already checked the archived release bytes. The old stock
    # init job uses this exact comparison as a version marker.
    version = user_fixture._run(folder, "debugfs", "-R", "cat /etc/version.txt",
                                str(stock.SOURCE / "rootfs.img")).encode()
    if len(version) != 117:
        raise RuntimeError("Unknown version record")
    value = hashlib.md5(version, usedforsecurity=False).hexdigest().encode() + b"\n"
    directory = folder / "seed" / "system" / "pst"
    directory.mkdir(parents=True, mode=0o700)
    with (directory / FILENAME.decode()).open("xb") as stream:
        stream.write(value)
    image = folder / "pdata"
    with image.open("xb") as stream:
        stream.truncate(P5.size)
    user_fixture._run(folder, "mke2fs", "-q", "-F", "-t", "ext3", "-L", "pdata", "-b", str(BLOCK),
                      "-E", "nodiscard,lazy_journal_init=1", "-d", "seed", "pdata", str(P5.size // BLOCK))
    user_fixture._run(folder, "e2fsck", "-fn", "pdata")
    number = int(user_fixture._run(folder, "debugfs", "-R", "bmap /system/pst 0", "pdata"))
    if not 0 < number < P5.size // BLOCK:
        raise RuntimeError("Unexpected directory block")
    with image.open("rb") as stream:
        block = os.pread(stream.fileno(), BLOCK, number * BLOCK)
    if block.count(FILENAME) != 1:
        raise RuntimeError("Ambiguous generated directory")
    return image, number * BLOCK + block.index(FILENAME), value


def _seed(folder):
    disk = stock._base(folder, True)
    image, name_pos, value = _volume(folder)
    # Only the newly allocated simulator file is opened for preparation.
    disk.chmod(0o600)
    with image.open("rb") as volume, disk.open("r+b") as out:
        for offset in range(0, P5.size, 1 << 20):
            chunk = volume.read(1 << 20)
            if len(chunk) != 1 << 20:
                raise RuntimeError("Incomplete generated volume")
            if chunk.count(0) != len(chunk):
                out.seek(P5.start + offset)
                out.write(chunk)
        for pos, data in zip(SITES, SAMPLES):
            out.seek(pos)
            out.write(data)
    disk.chmod(0o400)
    return disk, image, name_pos, value


def _alternate(folder, disk, image, pos):
    # Rename only a regular sample in an unmounted, generated linear
    # directory. Verify the second filesystem before either boot uses it.
    for path, offset in ((image, pos), (disk, P5.start + pos)):
        if path.parent != folder or path.resolve() != path or path.name not in ("pdata", "synthetic.raw"):
            raise ValueError("Expected a private generated file")
        path.chmod(0o600)
        with path.open("r+b") as stream:
            if os.pread(stream.fileno(), len(FILENAME), offset) != FILENAME:
                raise RuntimeError("Wrong sample directory entry")
            if os.pwrite(stream.fileno(), b"x", offset) != 1:
                raise RuntimeError("Failed to change generated filename")
        path.chmod(0o400)
    user_fixture._run(folder, "e2fsck", "-fn", image.name)


def _read_samples(channel):
    # Fixed newstyle, no padding, simple replies. With structured replies
    # QEMU can return OFFSET_HOLE without issuing a backend read. The trace
    # must contain all three reads even when every sample was discarded.
    def receive(size):
        data = bytearray()
        while len(data) < size:
            piece = channel.recv(size - len(data))
            if not piece:
                raise RuntimeError("Truncated inspection reply")
            data.extend(piece)
        return bytes(data)

    if receive(18) != b"NBDMAGICIHAVEOPT" + struct.pack(">H", 3):
        raise RuntimeError("Unexpected local NBD handshake")
    channel.sendall(struct.pack(">I8sII4s", 3, b"IHAVEOPT", 1, 4, b"card"))
    size, flags = struct.unpack(">QH", receive(10))
    if size != stock.SIZE or flags & 3 != 3:  # HAS_FLAGS | READ_ONLY
        raise RuntimeError("Expected a read-only synthetic disk")
    results = []
    for cookie, (pos, expected) in enumerate(zip(SITES, SAMPLES), 1):
        channel.sendall(struct.pack(">IHHQQI", 0x25609513, 0, 0, cookie, pos, BLOCK))
        if struct.unpack(">IIQ", receive(16)) != (0x67446698, 0, cookie):
            raise RuntimeError("Failed or mismatched local read")
        data = receive(BLOCK)
        if data not in (expected, bytes(BLOCK)):
            raise RuntimeError("Unexpected snapshot sample")
        results.append("unchanged" if data == expected else "zero")
    channel.sendall(struct.pack(">IHHQQI", 0x25609513, 0, 2, 0, 0, 0))  # DISC
    return results


def _view(mon, folder, overlay):
    if mon.checkpoint("paused") != overlay:
        raise RuntimeError("Wrong stopped overlay")
    mon.command("nbd-server-start", addr={"type": "unix", "data": {"path": "inspection.sock"}})
    try:
        mon.command("block-export-add", **{"type": "nbd", "id": "view", "node-name": overlay[0],
                                           "name": "card", "writable": False})
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            channel.settimeout(8)
            channel.connect(str(folder / "inspection.sock"))
            results = _read_samples(channel)
    finally:
        mon.command("nbd-server-stop")
    if mon.checkpoint("paused") != overlay:
        raise RuntimeError("Unexpected snapshot replacement")
    return results


def _observe(binary, folder, disk, single_thread):
    inputs = (None,)*4
    extra = ("-trace", "enable=qmp_enter_query_name", "-trace", "enable=arm_psci_call", "-trace", "enable=watchdog_perform_action")
    with warm._machine(binary, folder, disk, *inputs, extra=extra, dispatch=trial.Empty(), single_thread=single_thread) as vm:
        mon, wire, overlay, row = trial._start(*vm[:2], folder, vm[2], inputs, "control")
        boot = trial._boot(mon, wire, folder, overlay, vm[2], continuous=True)
        row["snapshot_samples"] = _view(mon, folder, overlay)
        mon.finished = True
        mon.command("quit")
        if vm[0].wait(timeout=5) or mon.resets or mon.watchdogs:
            raise RuntimeError("Unexpected reset")
    path = folder / "trace"
    if not 0 < path.stat().st_size <= warm.TRACE_LIMIT:
        raise RuntimeError("Unexpected synthetic persistence trace size")
    return row, boot, path.read_bytes()


def _normalized(disk, pos):
    digest = hashlib.sha256()
    if not 0 <= pos <= P5.size - len(FILENAME):
        raise RuntimeError("Version record outside the generated volume")
    with disk.open("rb") as stream:
        start = 0
        while block := stream.read(4 << 20):
            index = P5.start + pos - start
            if 0 <= index < len(block):
                if block[index] != ord("x"):
                    raise RuntimeError("Missing inert directory sample")
                block = block[:index] + b"v" + block[index+1:]
            digest.update(block)
            start += len(block)
    if start < P5.start + pos + len(FILENAME):
        raise RuntimeError("Truncated version record")
    return digest.digest()


def _pair(binary, *, single_thread=False):
    stock.layout.audit(stock_report=None, partition_report=None)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        disk, image, pos, value = _seed(folder)
        original = stock._digest(disk)
        cases = {}
        for name, filename in (("present", "v_h.txt"), ("absent", "x_h.txt")):
            if name == "absent":
                _alternate(folder, disk, image, pos)
                if _normalized(disk, pos) != original:
                    raise RuntimeError("Control disks differ outside one filename byte")
            content = user_fixture._run(folder, "debugfs", "-R", "cat /system/pst/" + filename, image.name)
            if content.encode() != value:
                raise RuntimeError("Unconfirmed sample file")
            work = folder / name
            work.mkdir(mode=0o700)
            for item in ("bl2.img", "u-boot.bin", "tee.img", disk.name):
                os.link(folder / item, work / item)
            before = original if name == "present" else stock._digest(disk)
            cases[name] = _observe(binary, work, work / disk.name, single_thread)
            if stock._digest(disk) != before:
                raise RuntimeError("Trial changed generated base")
        return cases


def _inspect_trace(raw):
    if len(raw) > trace.warm.TRACE_LIMIT or raw.count(trace.warm.STOP) != 1:
        raise RuntimeError("Unexpected inspection boundaries")
    stream, checks = raw.rsplit(trace.warm.STOP, 1)
    head, phase = stream.split(trace.warm.START)
    reset, setup = trace._registers(head)
    if reset != [(b"reset", 1, 0, 0, 0, 0)] or len(setup.splitlines()) != 2:
        raise RuntimeError("Unexpected stock preparation")
    card = stock.IO.search(phase)
    if card is None or not checks.endswith(b"\n") or len(checks.splitlines()) != len(SITES):
        raise RuntimeError("Incomplete host inspection")
    inspection_handle = None
    for pos, line in zip(SITES, checks.splitlines()):
        hit = idle_card.BLOCK.fullmatch(line)
        if (hit is None or hit[1] != b"preadv" or hit[2] == card[2] or hit[3] != card[3]
                or inspection_handle not in (None, hit[2]) or int(hit[4]) != pos or int(hit[5]) != BLOCK):
            raise RuntimeError("Unexpected command while paused")
        inspection_handle = hit[2]
    if phase.count(MARK) != 1 or trace.RESUME in phase:
        raise RuntimeError("Missing continuous stock checkpoint")
    return setup, phase


def _result(row, boot, raw, tree):
    setup, phase = _inspect_trace(raw)
    sample, data, slot = boot
    observed = dict(sample, reset_ns=0)
    trace._one(setup, phase, observed, data, slot, tree, "control", 1, None, boundary=MARK)
    return dict(row, boot=observed, base_unchanged=True)


def check_result(report):
    control = json.loads((trial.ROOT / "docs/zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
    if (report["continuous"] is not True or report["tcg_mode"] not in ("multi", "single") or report["simulation"] != "passed" or report["synthetic"] is not True
            or report["hardware_ready"] is not False or report["verified_backup_bytes"] != 0
            or report["home_verified"] is not False or report["firmware"] != "5.20.3"
            or report["recovery"] != "unverified" or report["temporary_boot"] != "unverified"
            or report["user_area_bytes"] != stock.SIZE or report["disk_difference_bytes"] != 1
            or report["reader_launched"] is not False or set(report["cases"]) != {"present", "absent"}):
        raise RuntimeError("Unexpected version-record scope")
    for name, case in report["cases"].items():
        boot = case["boot"]
        outcome = "zero" if name == "absent" else "unchanged"
        if (case["frames"] or case["base_unchanged"] is not True or boot["reset_ns"]
                or case["initial"] != dict(now=0, due=0, expired=0, trim_commands=0, trim_bytes=0)
                or case["model"] != dict(boot_area_bytes=4 << 20, in_memory=True)
                or case["snapshot_samples"] != [outcome]*len(SITES)
                or boot["mounted"]["trim_commands"] or boot["mounted"]["trim_bytes"]):
            raise RuntimeError("Unexpected snapshot readback or initial state")
        trial._check_boot(boot, control, False, False, prepared=name)


def _report(cases, *, single_thread=False):
    report = dict(continuous=True, tcg_mode="single" if single_thread else "multi", simulation="passed", synthetic=True, firmware="5.20.3", reader_launched=False,
                  hardware_ready=False, home_verified=False, temporary_boot="unverified",
                  recovery="unverified", verified_backup_bytes=0, user_area_bytes=stock.SIZE,
                  disk_difference_bytes=1, cases=cases)
    check_result(report)
    return report


def run(qemu, *, single_thread=False):
    import amaro
    tree = amaro.LIVE_DTB.read_bytes()
    results = _pair(Path(qemu).resolve(strict=True), single_thread=single_thread)
    return _report({name: _result(*data, tree) for name, data in results.items()},
                   single_thread=single_thread)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    parser.add_argument("--single-thread", action="store_true", help="Diagnostic scheduling control")
    print(json.dumps(run(**vars(parser.parse_args())), indent=2))
