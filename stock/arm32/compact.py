"""Plan or inspect a partial AO5 backup. Only explicit --receive opens MTP.

The five-file set has exactly four receipted regions. Never interpret a
successful transport, byte check or content screen as a recovery test.
"""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from . import compare_backup, private_file, user_area


REGIONS = compare_backup.COMPACT
SIZES = compare_backup.COMPACT_SIZES
PAYLOAD = sum(piece.size for piece in REGIONS)
BATCH = sum(SIZES.values())
REMOTE = re.compile(r"Zero-AO5-[A-Za-z0-9]{6}")
TOOL = Path(__file__).resolve().parents[2] / "target/mtp-pull"
ERRORS = (OSError, ValueError, TypeError, RuntimeError, OverflowError, subprocess.SubprocessError)


def _result(status, **fields):
    return dict(status=status, scope="head-p1-p2-tail", expected_bytes=PAYLOAD,
                complete_user_area=False, source_verified=False, recovery="unverified",
                hardware_ready=False, **fields)


def plan():
    return _result("plan", verified_bytes=0, batch_bytes=BATCH, mtp_payload_bytes=2 * BATCH,
                   outside_scope_bytes=user_area.TOTAL - PAYLOAD,
                   pieces=[dict(name=p.name, offset=p.start, bytes=p.size) for p in REGIONS],
                   receipt_bytes=SIZES["SHA256SUMS"])


def _audit(folder):
    with ExitStack() as stack:
        compare_backup._directory(stack, folder, compact=True)
        evidence = user_area.audit(folder)
    if (evidence["integrity"] != "partial" or evidence["format"] != "regions"
            or evidence["partitions_verified"] != [1, 2] or evidence["verified_bytes"] != PAYLOAD
            or evidence["complete"] or evidence["gpt"] != "matched"):
        raise ValueError("Incomplete or inconsistent evidence")
    return _result("review" if evidence["content_warnings"] else "matched",
                   verified_bytes=PAYLOAD, evidence=evidence)


def audit(folder):
    try:
        return _audit(Path(folder))
    except ERRORS:
        return _result("unverified", verified_bytes=0, error="Check files, privacy, GPT and receipts")


def _receive(remote, parent):
    if not REMOTE.fullmatch(remote):
        raise ValueError("Unexpected shared folder")
    parent = Path(parent)
    stats = private_file.destination_stats(parent)
    unit = stats.f_frsize or stats.f_bsize
    # The C helper caps the batch at 32 MiB, including malformed metadata.
    if (unit <= 0 or stats.f_flag & os.ST_RDONLY or stats.f_bavail * unit < (32 << 20) + 8 * unit):
        raise ValueError("Private local space unavailable")
    info = TOOL.lstat()
    if (TOOL.resolve() != TOOL or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o022 or not info.st_mode & 0o100):
        raise ValueError("Build the local MTP reader first")
    with ExitStack() as stack:
        directory, ancestry = private_file._walk(stack, private_file._parts(parent))
        private_file._private(os.fstat(directory), (0o700,))
        if any(name.casefold() == remote.casefold() for name in os.listdir(directory)):
            raise ValueError("Use a fresh destination")
        # One process, no preflight MTP probe. The helper creates and
        # publishes a transport copy with exclusive rename after both reads.
        # Leave it private and unverified if the later content checks fail.
        cmd = [TOOL, "--pull", remote, *(f"{remote}/{name}" for name in SIZES)]
        subprocess.run(cmd, cwd=parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True, timeout=180)
        private_file._check_ancestry(ancestry)
        result = audit(parent / remote)
        private_file._check_ancestry(ancestry)
        return dict(result, transport="two reads matched")


def receive(remote, parent):
    try:
        return _receive(remote, parent)
    except ERRORS:
        return _result("unverified", verified_bytes=0, transport="unconfirmed",
                       error="Check local prerequisites, destination and transfer")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="List the four ranges locally")
    mode.add_argument("--audit", type=Path, help="Check a local five-file directory")
    mode.add_argument("--receive", metavar="FOLDER", help="Read a previously exported folder over MTP")
    parser.add_argument("--into", type=Path, help="Existing private local parent for --receive")
    args = parser.parse_args()
    if (args.receive is not None) != (args.into is not None):
        parser.error("--receive and --into must be supplied together")
    if args.receive is not None:
        result = receive(args.receive, args.into)
    elif args.audit is not None:
        result = audit(args.audit)
    else:
        result = plan()
    print(json.dumps(result, indent=2))
    return {"plan": 0, "matched": 0, "review": 2, "unverified": 1}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
