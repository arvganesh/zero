"""Reassemble a generated PW7 user area after discarding the original.

No path to a backup or destination is accepted. All media are temporary,
including the simulated stock disk and its readback receipts.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from stock.arm32 import pack_split, private_file, reassemble, receipt_check, user_area as area
from . import stock_geometry as stock, stock_return


ZERO = bytes(private_file.MAX_READ)
MARKED = (2, 3, 4, 5, 6, 7, 9)


def _mark(disk):
    # Distinguish even the normally empty synthetic partitions. Leave the
    # archived system, boot kernel and generated ext4 partition untouched.
    stock_return._identity(disk)
    disk.chmod(0o600)
    with disk.open("r+b") as stream:
        for n in MARKED:
            piece = area.PARTS[n - 1]
            for pos in (piece.start, piece.end - 512):
                stream.seek(pos)
                if stream.read(512) != bytes(512):
                    raise RuntimeError("Expected unused simulated sector")
                stream.seek(pos)
                stream.write(pos.to_bytes(8, "little") * 64)
    disk.chmod(0o400)


def _bytes(disk, piece):
    with disk.open("rb") as stream:
        stream.seek(piece.start)
        for pos in range(0, piece.size, len(ZERO)):
            size = min(len(ZERO), piece.size - pos)
            data = stream.read(size)
            if len(data) != size:
                raise RuntimeError("Short simulated image")
            yield data


def _receipts(disk, pieces):
    rows = []
    for piece in pieces:
        digest = hashlib.sha256()
        for data in _bytes(disk, piece):
            digest.update(data)
        rows.append(f"{digest.hexdigest()}  {piece.name}\n")
    return "".join(reversed(rows)).encode("ascii")


def _save(folder, name, data):
    with (folder / name).open("xb") as out:
        os.fchmod(out.fileno(), 0o600)
        if out.write(data) != len(data):
            raise OSError("Short synthetic receipt")


def _sparse(out, blocks, size):
    # Always a new file. Truncation supplies zeroes for skipped byte ranges.
    os.fchmod(out.fileno(), 0o600)
    out.truncate(size)
    pos = 0
    for data in blocks:
        if not data or pos + len(data) > size:
            raise RuntimeError("Unexpected simulated range")
        if not ZERO.startswith(data):
            out.seek(pos)
            if out.write(data) != len(data):
                raise OSError("Short output")
        pos += len(data)
    if pos != size:
        raise RuntimeError("Incomplete simulated range")
    out.flush()
    os.fsync(out.fileno())


def _pack(disk, folder):
    initial = stock_return._identity(disk)
    digest = stock._digest(disk)
    receipts = _receipts(disk, area.SPLIT)
    # Receive the tail first, then the other pieces. Each source disappears
    # before the next arrives. Only the final set can get full byte credit.
    order = [len(area.SPLIT) - 1, *range(len(area.SPLIT) - 1)]
    for count, index in enumerate(order, 1):
        piece = area.SPLIT[index]
        with tempfile.TemporaryDirectory(dir=disk.parent) as temp:
            source = Path(temp)
            _save(source, "SHA256SUMS", receipts)
            with (source / piece.name).open("xb") as out:
                _sparse(out, _bytes(disk, piece), piece.size)
            result = pack_split.pack(source, folder, index)
            final = count == len(order)
            if (result["status"] != ("review" if final else "partial")
                    or result["complete"] is not final or result["pieces_present"] != count
                    or result["checked_this_call"] != 1 or result["new_pieces"] != 1
                    or result["verified_bytes"] != (stock.SIZE if final else 0)
                    or result["hardware_ready"] is not False):
                raise RuntimeError(f"Unexpected simulated archive verdict at piece {index}")
    if (stock_return._identity(disk) != initial
            or "generated test disk identifier" not in result["content_warnings"]):
        raise RuntimeError("Unexpected source identity")
    return digest


def _rebuild(folder, destination, expected):
    # Use only the compressed set as the source for the full user area.
    result = reassemble.rebuild(folder, destination)
    if (result["status"] != "review" or not result["known_fixture_detected"]
            or result["source_format"] != "split-gzip" or result["verified_bytes"] != stock.SIZE
            or result["pieces_rechecked"] != 15 or result["verified_backup_bytes"]
            or result["hardware_ready"] or result["independent_readback_verified"]):
        raise RuntimeError("Unexpected synthetic rebuild verdict")
    disk = destination / "synthetic.raw"
    os.link(destination / reassemble.NAME, disk)
    (destination / reassemble.NAME).unlink()
    stock_return._identity(disk)
    if stock._digest(disk) != expected:
        raise RuntimeError("Full disk differs from original")
    with private_file.open_checked(disk, exact_size=stock.SIZE) as read:
        if not area._table(read)["known_fixture_id"]:
            raise RuntimeError("Missing generated disk identity")
    stock.user_fixture._archive(disk)
    return disk


def _compare(folder, disk, receipts):
    # Recompute a different catalog layout by rereading the entire rebuilt
    # disk. Compare against the split backup before any simulated startup.
    _save(receipts, "SHA256SUMS", _receipts(disk, area.REGIONS))
    result = receipt_check.check(folder, receipts)
    if (result["comparison"] != "matched" or result["different_pieces"] != []
            or result["before_format"] != "split-gzip" or result["readback_format"] != "regions"
            or not result["known_fixture_detected"] or result["before_hashed_bytes"] != stock.SIZE
            or result["readback_verified_bytes"] or result["compared_bytes"] or result["hardware_ready"]):
        raise RuntimeError("Readback receipts failed")


def check_result(report, control):
    stock_result = report["stock"].copy()
    sizes = stock_result.pop("linux_boot_areas")
    if (report["simulation"] != "passed" or report["synthetic"] is not True
            or report["host_rebuilt"] is not True or report["hardware_ready"] is not False
            or report["physical_boot_image_used"] is not False or report["verified_backup_bytes"] != 0
            or report["recovery"] != "unverified" or report["temporary_boot"] != "unverified"
            or report["firmware"] != "5.20.3" or report["user_area_bytes"] != stock.SIZE
            or report["original_removed_before_rebuild"] is not True or report["partial_sets"] != 14
            or report["gzip_pieces"] != 15 or report["raw_pieces_present_at_once"] != 1
            or report["synthetic_marked_partitions"] != list(MARKED)
            or not 0 < report["compressed_payload_bytes"] < stock.SIZE
            or report["whole_digest_matched"] is not True or report["gpt_copies_checked"] != 2
            or report["region_receipts_matched"] != 12 or sizes != [4 << 20] * 2
            or stock_result != control or not control["base_unchanged"] or not control["dm0_mounted"]
            or control["user_store"] != "mounted" or control["overlay_write_partitions"] != [10]):
        raise RuntimeError("Incomplete synthetic archive or stock startup evidence")


def run(qemu):
    qemu = Path(qemu).resolve(strict=True)
    stock.layout.audit(stock_report=None, partition_report=None)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        if shutil.disk_usage(root).free < 4 << 30:
            raise OSError("Require 4 GiB free for temporary files")
        packed, restored, receipts = [root / name for name in ("packed", "restored", "receipts")]
        for entry in packed, restored, receipts:
            entry.mkdir(mode=0o700)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            original = stock._base(Path(tmp), True)
            _mark(original)
            expected = _pack(original, packed)
            packed_bytes = sum(p.stat().st_size for p in packed.glob("*.gz"))
        if original.exists() or original.parent.exists():
            raise RuntimeError("Original still present")
        disk = _rebuild(packed, restored, expected)
        _compare(packed, disk, receipts)
        # The emulator still needs the archived early firmware separately.
        for name in ("bl2.img", "u-boot.bin", "tee.img"):
            with (restored / name).open("xb") as out:
                stock._copy(name, out)
        identity = stock_return._identity(disk)
        observed = stock._start_stock(qemu, restored, disk, True, expected, boot_mib=4)
        if identity != stock_return._identity(disk):
            raise RuntimeError("Rebuilt disk changed during startup")
    result = dict(simulation="passed", synthetic=True, host_rebuilt=True, hardware_ready=False,
                recovery="unverified", temporary_boot="unverified", verified_backup_bytes=0,
                firmware="5.20.3", original_removed_before_rebuild=True, partial_sets=14,
                gzip_pieces=len(area.SPLIT), compressed_payload_bytes=packed_bytes,
                raw_pieces_present_at_once=1, synthetic_marked_partitions=list(MARKED),
                user_area_bytes=stock.SIZE, whole_digest_matched=True, gpt_copies_checked=2,
                region_receipts_matched=len(area.REGIONS), physical_boot_image_used=False, stock=observed)
    docs = Path(__file__).resolve().parents[1] / "docs"
    control = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
    check_result(result, control)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
