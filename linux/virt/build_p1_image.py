#!/usr/bin/env python3
"""Build the raw PW7 p1 partition image from a verified boot-manager FIT.

The p1 partition is 13,631,488 bytes (26,624 512-byte sectors). The stock
and old-wrapper partition dumps are a FIT starting at offset 0 followed by
zeros to the end of the partition. This script writes that layout
deterministically: the FIT bytes followed by zero padding.

Only local files are read and written; no device is accessed.
"""
import argparse
import hashlib
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = Path("target/gpl-virt")
DEFAULT_FIT = WORK / "bootmgr-prod/bootmgr.itb"
DEFAULT_OUT = WORK / "bootmgr-prod/p1-bootmgr.img"
P1_BYTES = 13631488
FDT_MAGIC = 0xD00DFEED


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def check_sidecar(fit_path, fit_bytes, sidecar_path):
    """Validate the FIT hash line of the adjacent four-line sidecar."""
    if not sidecar_path.is_file():
        raise SystemExit(f"missing FIT sidecar: {sidecar_path}")
    lines = sidecar_path.read_text().splitlines()
    if len(lines) != 4:
        raise SystemExit(f"unexpected sidecar line count: {sidecar_path}")
    parts = lines[0].split("  ")
    if len(parts) != 2 or parts[1] != fit_path.name:
        raise SystemExit(f"bad sidecar FIT line: {sidecar_path}")
    if parts[0] != sha256(fit_bytes):
        raise SystemExit(
            f"sidecar FIT hash mismatch: {sidecar_path} ({parts[0]})")


def build(fit_path, out_path, partition_bytes, sidecar_path=None):
    fit_path = Path(fit_path)
    out_path = Path(out_path)
    data = fit_path.read_bytes()
    if len(data) < 40:
        raise SystemExit(f"FIT too short: {fit_path}")
    magic, totalsize = struct.unpack(">II", data[:8])
    if magic != FDT_MAGIC:
        raise SystemExit(f"bad FIT magic {magic:#x}: {fit_path}")
    if totalsize != len(data):
        raise SystemExit(
            f"FIT totalsize {totalsize} != file size {len(data)}")
    if len(data) > partition_bytes:
        raise SystemExit(
            f"FIT {len(data)} exceeds p1 partition {partition_bytes}")
    if sidecar_path is not None:
        check_sidecar(fit_path, data, Path(sidecar_path))

    image = data + bytes(partition_bytes - len(data))
    assert len(image) == partition_bytes
    assert image[:len(data)] == data
    assert not any(image[len(data):])

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(image)
    image_sha = sha256(image)
    out_path.with_name(out_path.name + ".sha256").write_text(
        f"{image_sha}  {out_path.name}\n")
    return {
        "image_sha256": image_sha,
        "image_size": len(image),
        "fit_sha256": sha256(data),
        "fit_size": len(data),
        "padding": partition_bytes - len(data),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fit", type=Path, default=ROOT / DEFAULT_FIT)
    parser.add_argument("--out", type=Path, default=ROOT / DEFAULT_OUT)
    parser.add_argument("--partition-bytes", type=int, default=P1_BYTES)
    parser.add_argument(
        "--sidecar", type=Path, default=None,
        help="FIT sidecar to check (default: adjacent bootmgr-fit.sha256)")
    parser.add_argument(
        "--no-sidecar", action="store_true",
        help="skip sidecar validation")
    args = parser.parse_args()

    sidecar = args.sidecar
    if sidecar is None and not args.no_sidecar:
        sidecar = args.fit.parent / "bootmgr-fit.sha256"
    result = build(args.fit, args.out, args.partition_bytes, sidecar)
    print(f"p1 image: {args.out}")
    print(f"  size={result['image_size']} sha256={result['image_sha256']}")
    print(f"  FIT size={result['fit_size']} sha256={result['fit_sha256']}")
    print(f"  zero padding={result['padding']} bytes")
    result_path = args.out.with_name(args.out.name + ".sha256")
    print(f"  checksum file: {result_path}")


if __name__ == "__main__":
    main()
