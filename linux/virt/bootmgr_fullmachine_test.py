#!/usr/bin/env python3
"""Full-machine QEMU harness for the production p1 boot manager (Part A).

This script verifies the pinned host inputs and built p1 FITs, constructs
small sparse GPT+ext4 disk fixtures under /tmp, boots them with the PW7
full-machine QEMU model and checks the serial event stream, immutable disk
regions and user-store state after each boot.

Module import is side-effect free; the sibling `bootmgr_fit_verify` module is
imported lazily only when verification is actually performed.
"""
import argparse
from dataclasses import dataclass
import hashlib
import lzma
import os
from pathlib import Path
import re
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import uuid
import zlib


ROOT = Path(__file__).resolve().parents[2]

QEMU_DEFAULT = Path("/private/tmp/inklab-ao5.mgs0c0/build/qemu-system-aarch64")
QEMU_SHA256 = "a3f3073cae86ab7a01a29ce35c7dfb1eb52194843572f669112227c638c1780a"

STOCK_UBOOT = (
    ROOT.parent / "tests/fixtures/qemu_pw7_fullmachine_cve2026/stock-uboot.itb")
STOCK_UBOOT_SHA256 = (
    "2dfde148a4a6eba36ca4b272e38a8573f26a9336edb80505521ae04103c2105d")

GPT_TEMPLATE = (
    ROOT.parent / "tests/fixtures/qemu_pw7_stockfit_cve2026/"
    "emmc-gpt-template.img")
GPT_TEMPLATE_SHA256 = (
    "16d949755b2785d107db5d656de32426bb20b8a66eed0d6eded1769321d99d9e")

STOCK_FIT_DEFAULT = Path("/tmp/inklab-fit/fit-stock-dev.itb")
STOCK_FIT_SHA256 = (
    "e7a242494d6fb271037b98e64bce287a410e279844ef1e01abd9a55c9255bccb")

PROD_FIT_DEFAULT = ROOT / "target/gpl-virt/bootmgr-prod/bootmgr.itb"
PROD_P1_DEFAULT = ROOT / "target/gpl-virt/bootmgr-prod/p1-bootmgr.img"
LOCKED_FIT_DEFAULT = (
    ROOT / "target/gpl-virt/bootmgr-prod/selftest-locked/selftest-locked.itb")

BUSYBOX_CANDIDATES = (
    ROOT / "target/gpl-virt/bootmgr-assets/busybox",
    Path("/private/tmp/inklab-busybox"),
    Path("/private/tmp/inklab-busybox/bin/busybox"),
)
BUSYBOX_SHA256 = (
    "9b89dbebc390b4b9174a449df18b422892387bf35717a63cf1e0aef5b4e8dcfe")

TARGET_INIT = ROOT / "linux/virt/bootmgr/target-store-init"
TARGET_INIT_SHA256 = (
    "c764356fec3921d09405bc1cae3c02c288fb68e06f30c11fee6af787ff1b286d")
TARGET_INIT_SIZE = 11022

# Exact locked-wrapper /init text (121 bytes); verified by the FIT verifier.
LOCKED_WRAPPER_INIT = (
    b"#!/bin/busybox sh\n"
    b"if [ ! -e /dev/ttyS0 ]; then\n"
    b"    mknod /dev/ttyS0 c 4 64 || exit 1\n"
    b"fi\n"
    b"exec /real-init >/dev/ttyS0 2>&1\n"
)
LOCKED_WRAPPER_INIT_SHA256 = (
    "d324ffd365f8632171b2957cb9b07af0d6258c8c8f442ed0fa64ae7f3d061b21")

OUT = ROOT / "target/gpl-virt/bootmgr-fullmachine-test"

MACHINE_UNLOCKED = "mt8113-bellatrix4,board=amaro,device-profile=production"
MACHINE_LOCKED = (
    "mt8113-bellatrix4,board=amaro,device-profile=production,"
    "efuse-production=on,efuse-secure-cpu=on")

KERNEL_RELEASE = "5.15.41-lab126"
STATE_MAGIC = "INKLAB-BOOTMGR-2"
LIMIT = 3

CAPTURE = (
    (2048, 28672, "kernel"),
    (28672, 45056, "wfm"),
    (45056, 47104, "reserved0"),
    (47104, 49152, "reserved1"),
    (49152, 1097728, "persist"),
    (1097728, 1130496, "miscdata"),
    (1130496, 3227648, "snapshot"),
    (3227648, 5849088, "system"),
    (5849088, 6897664, "cache"),
    (6897664, 30777311, "userdata"),
)
TOTAL = 30777344
P1_OFFSET = 1048576
P1_BYTES = 13631488
P1_SECTORS = 26624
P10_START = 6897664
FS_LBA = P10_START + 16
FS_BLOCKS = 8192
FS_BYTES = FS_BLOCKS * 4096
STORE_OFFSET = 8192
PREFIX = bytes((i * 37 + 11) & 0xFF for i in range(STORE_OFFSET))
TYPE_GUID = bytes.fromhex("af3dc60f838472478e793d69d8477de4")
DISK_GUID = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
NAMESPACE_URL = uuid.NAMESPACE_URL

IMMUTABLE_SLICES = (
    ("primary_gpt", 0, 35 * 512),
    ("backup_gpt", (TOTAL - 34) * 512, 34 * 512),
    ("p1", P1_OFFSET, P1_BYTES),
    ("p10_prefix", P10_START * 512, 8192),
)

BAD_KERNEL = b"INKLAB-BAD-KERNEL " * 4096

STOCK_UPDATE_PHRASE = "INFO:No update*.bin found; no update needed."
STOCK_UPDATE_TEXT = STOCK_UPDATE_PHRASE.encode("ascii")
TARGET_DONE_TEXT = b"BOOTMGR_TARGET_DONE"
TARGET_FAILED_TEXT = b"BOOTMGR_TARGET_FAILED"
LOCKED_STOCK_EXEC_TEXT = b"BOOTMGR_KEXEC_EXEC role=stock"
STOP_LINE_MARKERS_BASE = (
    STOCK_UPDATE_TEXT,
    TARGET_DONE_TEXT,
    TARGET_FAILED_TEXT,
)
STOP_PLAIN_MARKERS = (
    b"BOOTMGR_FATAL no_bootable_payload",
    b"BOOTMGR_FATAL",
    b"Kernel panic",
)
STOP_REGEX_PATTERN = rb"BOOTMGR_KEXEC_(?:LOAD|EXEC) role=\S+ failed"
STOP_REGEX = re.compile(STOP_REGEX_PATTERN)

FORBIDDEN_LOCKED_STOCK_SUFFIX = (
    b"BOOTMGR_KEXEC_EXEC role=stock failed",
    b"BOOTMGR_KEXEC_LOAD",
    b"BOOTMGR_FATAL",
    b"U-Boot 2019",
    b"Kernel panic",
)

KERNEL_FAULT_TOKENS = (
    "Kernel panic",
    "Oops",
    "Internal error:",
    "BUG:",
    "Call trace:",
    "Call Trace:",
    "WARNING: CPU:",
    "Unable to handle kernel",
    "EXT4-fs error",
    "Aborting journal",
    "Backtrace:",
    "I/O error",
)

TARGET_FAULT_LINE = "BOOTMGR_FATAL no_bootable_payload"


class StopMatch:
    """Result of a stop-marker scan: offset is the cut point in the buffer."""

    __slots__ = ("start", "end", "offset", "label")

    def __init__(self, start, end, label):
        self.start = start
        self.end = end
        self.offset = end
        self.label = label

    def __repr__(self):
        return (f"StopMatch(start={self.start!r}, end={self.end!r}, "
                f"label={self.label!r})")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def digest_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def get_verifier():
    """Lazily import the sibling verification module from this directory."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    from bootmgr_fit_verify import (
        _expected_conf_text, stock_payloads, verify_fit, verify_p1_image)
    return verify_fit, stock_payloads, verify_p1_image, _expected_conf_text


# ---------------------------------------------------------------------------
# Pure fixture builders/helpers (no host FITs or QEMU required)
# ---------------------------------------------------------------------------

def build_gpt_entries(partitions=CAPTURE):
    """Build the 128 x 128-byte GPT partition entry array."""
    entries = bytearray(128 * 128)
    if len(partitions) > 128:
        raise ValueError("too many GPT partitions")
    for index, (start, end, name) in enumerate(partitions):
        if start <= 0 or end <= start:
            raise ValueError(f"invalid partition range for {name!r}: {start}..{end}")
        if not name or "\0" in name:
            raise ValueError(f"invalid partition name: {name!r}")
        encoded_name = name.encode("utf-16le")
        if len(encoded_name) > 72:
            raise ValueError(f"partition name too long: {name!r}")
        offset = index * 128
        entries[offset:offset + 16] = TYPE_GUID
        entries[offset + 16:offset + 32] = uuid.uuid5(
            NAMESPACE_URL, f"inklab-pw7-{name}").bytes_le
        struct.pack_into("<QQQ", entries, offset + 32, start, end - 1, 0)
        entries[offset + 56:offset + 56 + len(encoded_name)] = encoded_name
    return bytes(entries)


def build_gpt_header(current_lba, backup_lba, entries_lba, entries_crc, *,
                     first_usable=34, last_usable=TOTAL - 34,
                     disk_guid=DISK_GUID, entries_count=128,
                     entry_size=128):
    """Build a 92-byte GPT header with a valid header CRC32."""
    if isinstance(disk_guid, uuid.UUID):
        guid_bytes = disk_guid.bytes_le
    else:
        guid_bytes = bytes(disk_guid)
    if len(guid_bytes) != 16:
        raise ValueError("disk GUID must be 16 bytes")
    header = bytearray(92)
    struct.pack_into(
        "<8sIIIIQQQQ16sQIII", header, 0,
        b"EFI PART", 0x10000, 92, 0, 0,
        current_lba, backup_lba, first_usable, last_usable,
        guid_bytes, entries_lba, entries_count, entry_size,
        entries_crc & 0xFFFFFFFF,
    )
    # Header CRC is computed with the header CRC field zeroed (it is zero
    # above, at offset 16..20).
    struct.pack_into("<I", header, 16, zlib.crc32(bytes(header)) & 0xFFFFFFFF)
    return bytes(header)


def encode_newc(entries):
    """Deterministic newc CPIO writer.

    Each entry is a mapping with `name`, `mode` and optional `data`, `nlink`,
    `rdevmaj` and `rdevmin`. uid/gid/mtime/check are zero; dev is 3/1.
    """
    out = bytearray()
    names = set()
    for ino, entry in enumerate(entries, 1):
        name = entry["name"]
        if not isinstance(name, str):
            raise ValueError("newc entry name must be str")
        try:
            name_bytes = name.encode("ascii")
        except UnicodeEncodeError:
            raise ValueError(f"non-ascii newc entry name {name!r}") from None
        if "\0" in name:
            raise ValueError(f"embedded NUL in newc entry name {name!r}")
        if name == "TRAILER!!!":
            raise ValueError("entry may not use trailer name")
        if not name or name.startswith("/") or ".." in name.split("/"):
            raise ValueError(f"invalid newc entry name {name!r}")
        if name in names:
            raise ValueError(f"duplicate newc entry {name!r}")
        names.add(name)
        data = bytes(entry.get("data", b""))
        mode = int(entry["mode"])
        if "nlink" in entry:
            nlink = int(entry["nlink"])
        else:
            nlink = 2 if (mode & 0o170000) == 0o040000 else 1
        rdevmaj = int(entry.get("rdevmaj", 0))
        rdevmin = int(entry.get("rdevmin", 0))
        fields = (
            ino, mode, 0, 0, nlink, 0, len(data), 3, 1,
            rdevmaj, rdevmin, len(name_bytes) + 1, 0,
        )
        for value in fields:
            if value < 0 or value > 0xFFFFFFFF:
                raise ValueError(f"newc field out of range: {value}")
        header = b"070701" + b"".join(
            f"{value:08x}".encode("ascii") for value in fields)
        if len(header) != 110:
            raise AssertionError("internal newc header length error")
        out += header
        out += name_bytes + b"\0"
        while len(out) % 4:
            out.append(0)
        out += data
        while len(out) % 4:
            out.append(0)

    trailer_name = b"TRAILER!!!\0"
    trailer_fields = (0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(trailer_name), 0)
    out += b"070701" + b"".join(
        f"{value:08x}".encode("ascii") for value in trailer_fields)
    out += trailer_name
    while len(out) % 4:
        out.append(0)
    return bytes(out)


def parse_newc(raw):
    """Mirror the FIT verifier's strict newc parser exactly."""
    pos = 0
    records = []
    names = set()
    trailer_seen = False
    while True:
        if pos + 110 > len(raw):
            raise ValueError("truncated newc header")
        hdr = raw[pos:pos + 110]
        if hdr[:6] != b"070701":
            raise ValueError(f"bad newc magic at {pos}: {hdr[:6]!r}")
        fields = []
        for i in range(13):
            token = hdr[6 + 8 * i:6 + 8 * (i + 1)]
            try:
                fields.append(int(token, 16))
            except ValueError:
                raise ValueError(f"bad newc hex field at {pos}") from None
        (ino, mode, uid, gid, nlink, mtime, fsize, devmaj, devmin,
         rdevmaj, rdevmin, namesize, check) = fields
        if namesize < 1:
            raise ValueError("newc namesize < 1")
        name_start = pos + 110
        name_end = name_start + namesize
        if name_end > len(raw):
            raise ValueError("newc name overruns archive")
        name_raw = raw[name_start:name_end]
        if name_raw[-1] != 0:
            raise ValueError("newc name not NUL terminated")
        if b"\0" in name_raw[:-1]:
            raise ValueError("embedded NUL in newc name")
        try:
            name = name_raw[:-1].decode("ascii")
        except UnicodeDecodeError:
            raise ValueError("non-ascii newc name") from None
        if name != "TRAILER!!!":
            if not name or name.startswith("/") or ".." in name.split("/"):
                raise ValueError(f"invalid newc entry name {name!r}")
            if name in names:
                raise ValueError(f"duplicate newc entry {name!r}")
            names.add(name)
        data_start = (name_end + 3) & ~3
        if data_start > len(raw):
            raise ValueError("newc name padding overruns archive")
        if raw[name_end:data_start] != b"\0" * (data_start - name_end):
            raise ValueError("non-zero newc name padding")
        data_end = data_start + fsize
        if data_end > len(raw):
            raise ValueError("newc data overruns archive")
        next_pos = (data_end + 3) & ~3
        if next_pos > len(raw):
            raise ValueError("newc data padding overruns archive")
        if raw[data_end:next_pos] != b"\0" * (next_pos - data_end):
            raise ValueError("non-zero newc data padding")
        records.append({
            "name": name, "ino": ino, "mode": mode, "uid": uid, "gid": gid,
            "nlink": nlink, "mtime": mtime, "size": fsize, "devmaj": devmaj,
            "devmin": devmin, "rdevmaj": rdevmaj, "rdevmin": rdevmin,
            "check": check, "data": raw[data_start:data_end],
        })
        pos = next_pos
        if name == "TRAILER!!!":
            trailer_seen = True
            break
    if not trailer_seen:
        raise ValueError("newc archive missing TRAILER!!!")
    if any(b != 0 for b in raw[pos:]):
        raise ValueError("non-zero bytes after newc trailer")
    return records


def deterministic_xz(data):
    """Deterministic XZ stream: crc32, 1 MiB dict, preset 9e, no BCJ."""
    return lzma.compress(
        bytes(data),
        format=lzma.FORMAT_XZ,
        check=lzma.CHECK_CRC32,
        filters=[{
            "id": lzma.FILTER_LZMA2,
            "preset": 9 | lzma.PRESET_EXTREME,
            "dict_size": 1 << 20,
        }],
    )


BASE_DIR_NAMES = (
    "bin", "dev", "etc", "lib", "mnt", "proc", "sbin", "sys", "tmp",
    "usr", "usr/sbin", "usr/lib",
)


def target_fixture_entries(busybox_bytes, target_init_bytes, conf_text,
                           target_fail=False):
    """Entries for the wrapped target-store-init fixture initramfs."""
    if isinstance(conf_text, str):
        conf_text = conf_text.encode("utf-8")
    entries = [
        {"name": name, "mode": 0o040755, "nlink": 2}
        for name in BASE_DIR_NAMES
    ]
    entries.extend([
        {"name": "dev/console", "mode": 0o020600, "nlink": 1,
         "rdevmaj": 5, "rdevmin": 1},
        {"name": "dev/null", "mode": 0o020666, "nlink": 1,
         "rdevmaj": 1, "rdevmin": 3},
        {"name": "init", "mode": 0o100755, "nlink": 1,
         "data": bytes(LOCKED_WRAPPER_INIT)},
        {"name": "real-init", "mode": 0o100755, "nlink": 1,
         "data": bytes(target_init_bytes)},
        {"name": "bin/busybox", "mode": 0o100755, "nlink": 1,
         "data": bytes(busybox_bytes)},
        {"name": "etc/bootmgr.conf", "mode": 0o100644, "nlink": 1,
         "data": bytes(conf_text)},
    ])
    if target_fail:
        entries.append({
            "name": "etc/target-fail", "mode": 0o100644, "nlink": 1,
            "data": b"",
        })
    return entries


def build_fixture_initrd(busybox_bytes, target_init_bytes, conf_text,
                         target_fail=False):
    """Build the deterministic XZ-compressed target fixture initramfs."""
    return deterministic_xz(encode_newc(target_fixture_entries(
        busybox_bytes, target_init_bytes, conf_text, target_fail=target_fail)))


def state_bytes(mode, attempts):
    return f"magic={STATE_MAGIC}\nmode={mode}\nattempts={attempts}\n".encode()


def target_conf(kernel_bytes, initrd_bytes, kernel_sha=None, initrd_sha=None,
                kernel_path="/inklab/astra/zImage",
                initrd_path="/inklab/astra/initrd"):
    return (
        f"TARGET_KERNEL={kernel_path}\n"
        f"TARGET_KERNEL_SIZE={len(kernel_bytes)}\n"
        f"TARGET_KERNEL_SHA256={kernel_sha or digest(kernel_bytes)}\n"
        f"TARGET_INITRD={initrd_path}\n"
        f"TARGET_INITRD_SIZE={len(initrd_bytes)}\n"
        f"TARGET_INITRD_SHA256={initrd_sha or digest(initrd_bytes)}\n"
    )


# ---------------------------------------------------------------------------
# Sidecar, serial/event parser, fault scanner and stop-marker finder
# ---------------------------------------------------------------------------

_HEX_LOWER = set("0123456789abcdef")


def parse_sidecar(data, fit_name=None):
    """Strictly parse the four-line bootmgr-fit.sha256 sidecar."""
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("sidecar data must be bytes")
    data = bytes(data)
    if not data.endswith(b"\n"):
        raise ValueError("sidecar missing trailing newline")
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise ValueError("sidecar is not ASCII") from None
    lines = text[:-1].split("\n")
    if len(lines) != 4:
        raise ValueError(f"sidecar must have 4 lines, got {len(lines)}")
    parsed = {}
    expected_names = ("kernel", "ramdisk", "stock-fit")
    for index, line in enumerate(lines):
        if line.count("  ") != 1:
            raise ValueError(
                f"sidecar line {index + 1} must use exactly one two-space separator")
        sha, name = line.split("  ")
        if len(sha) != 64 or any(ch not in _HEX_LOWER for ch in sha):
            raise ValueError(f"sidecar line {index + 1} has invalid sha256")
        if index == 0:
            if (not name or "/" in name or "\\" in name or
                    name in (".", "..")):
                raise ValueError("sidecar line 1 has invalid FIT basename")
            if fit_name is not None and name != fit_name:
                raise ValueError(
                    f"sidecar FIT basename {name!r} != {fit_name!r}")
            parsed["fit"] = sha
        else:
            expected_name = expected_names[index - 1]
            if name != expected_name:
                raise ValueError(
                    f"sidecar line {index + 1} name {name!r} != "
                    f"{expected_name!r}")
            parsed[expected_name.replace("-", "_")] = sha
    return parsed


def parse_events(serial):
    """Map serial text into ordered boot-manager/kernel event strings."""
    events = []
    text = serial.decode("utf-8", "replace")
    for raw_line in text.split("\n"):
        line = raw_line.replace("\r", "")
        if STOCK_UPDATE_PHRASE in line:
            events.append("STOCK_UPDATE_MARKER")
        marker_index = line.find("BOOTMGR_")
        if marker_index != -1:
            event = line[marker_index:]
            if not event.startswith("BOOTMGR_KEXEC_OUT "):
                events.append(event)
        if "Linux version " in line:
            rest = line.split("Linux version ", 1)[1]
            parts = rest.split()
            if parts:
                events.append("Linux version " + parts[0] + " ")
    return events


def scan_faults(prefix, allow_fatal=False):
    """Scan only the serial prefix before the stop offset for faults."""
    faults = []
    text = prefix.decode("utf-8", "replace")
    for line in text.replace("\r", "").split("\n"):
        index = line.find("BOOTMGR_FATAL")
        if index != -1:
            fragment = line[index:]
            if not (allow_fatal and fragment == TARGET_FAULT_LINE):
                faults.append("BOOTMGR_FATAL")
    if STOP_REGEX.search(prefix):
        faults.append("BOOTMGR_KEXEC_FAILED")
    for token in KERNEL_FAULT_TOKENS:
        if token in text:
            faults.append(token)
    return faults


def _find_all_positions(buffer, needle):
    positions = []
    start = 0
    while True:
        index = buffer.find(needle, start)
        if index < 0:
            break
        positions.append(index)
        start = index + 1
    return positions


def _regex_suffix_pending(rest):
    """True when `rest` is an extendable partial match for the failed regex."""
    specs = (b"LOAD role=", b"EXEC role=")
    literal_tail = b" failed"
    whitespace = b" \t\r\n\v\f"
    for needed in specs:
        if needed.startswith(rest):
            return True
        if rest.startswith(needed):
            tail = rest[len(needed):]
            if not tail:
                return True
            first_ws = None
            for i, ch in enumerate(tail):
                if ch in whitespace:
                    first_ws = i
                    break
            if first_ws is None:
                return True
            if first_ws == 0:
                continue
            after_role = tail[first_ws:]
            if literal_tail.startswith(after_role):
                if len(after_role) < len(literal_tail):
                    return True
                continue
            # A complete match with trailing bytes is not pending; any other
            # suffix cannot be an extension of a valid match.
            continue
    return False


def _regex_pending_starts(buffer):
    prefix = b"BOOTMGR_KEXEC_"
    starts = set()
    for p in range(max(0, len(buffer) - len(prefix) + 1), len(buffer)):
        suffix = buffer[p:]
        if suffix and len(suffix) < len(prefix) and prefix.startswith(suffix):
            starts.add(p)
    start = 0
    while True:
        index = buffer.find(prefix, start)
        if index < 0:
            break
        rest = buffer[index + len(prefix):]
        if _regex_suffix_pending(rest):
            starts.add(index)
        start = index + 1
    return starts


def find_stop(buffer, line_markers=STOP_LINE_MARKERS_BASE,
              plain_markers=STOP_PLAIN_MARKERS, regex=STOP_REGEX):
    """Find the earliest stop marker; defer while a longer/prefix match is open."""
    complete = []
    pending = set()

    for marker in line_markers:
        for p in _find_all_positions(buffer, marker):
            after = p + len(marker)
            if after == len(buffer):
                pending.add(p)
            elif buffer[after:after + 1] == b"\n":
                complete.append((p, after, marker))
            elif buffer[after:after + 1] == b"\r":
                if after + 1 == len(buffer):
                    pending.add(p)
                elif buffer[after + 1:after + 2] == b"\n":
                    complete.append((p, after, marker))

    for marker in plain_markers:
        for p in _find_all_positions(buffer, marker):
            complete.append((p, p + len(marker), marker))

    if regex is not None:
        for match in regex.finditer(buffer):
            complete.append((match.start(), match.end(), match.group(0)))
        pending.update(_regex_pending_starts(buffer))

    all_markers = tuple(line_markers) + tuple(plain_markers)
    max_len = max((len(marker) for marker in all_markers), default=0)
    for p in range(max(0, len(buffer) - max_len + 1), len(buffer)):
        suffix = buffer[p:]
        if not suffix:
            continue
        for marker in all_markers:
            if len(suffix) < len(marker) and marker.startswith(suffix):
                pending.add(p)
                break

    if not complete:
        return None
    earliest_start = min(item[0] for item in complete)
    if any(p <= earliest_start for p in pending):
        return None
    same_start = [item for item in complete if item[0] == earliest_start]
    chosen = max(same_start, key=lambda item: item[1])
    return StopMatch(chosen[0], chosen[1], chosen[2])


# ---------------------------------------------------------------------------
# Scenario expectations
# ---------------------------------------------------------------------------

def header_events(locked, state_source, mode, attempts, request):
    events = []
    if not locked:
        events.append(f"Linux version {KERNEL_RELEASE} ")
    events.extend([
        "BOOTMGR_STORE_MOUNT mode=ro ok",
        f"BOOTMGR_REQUEST content={request}",
        f"BOOTMGR_START kernel={KERNEL_RELEASE} state_source={state_source} "
        f"mode={mode} attempts={attempts} limit={LIMIT}",
    ])
    return events


@dataclass(frozen=True)
class BootExpectation:
    expected_events: tuple
    final_state: object = None
    final_request: object = None
    allow_fatal: bool = False
    forbidden_suffix: tuple = ()
    settle: float = 0.0


@dataclass(frozen=True)
class ScenarioSpec:
    name: str
    locked: bool
    initial_state: object
    initial_request: object
    corrupt_stock: bool
    target: str
    boots: tuple
    locked_stock_stop: bool = False


def _expectation(locked, state_source, mode, attempts, request, tail, *,
                 final_state=None, final_request=None, allow_fatal=False,
                 forbidden_suffix=(), settle=0.0):
    events = tuple(header_events(locked, state_source, mode, attempts, request) + list(tail))
    return BootExpectation(
        expected_events=events,
        final_state=final_state,
        final_request=final_request,
        allow_fatal=allow_fatal,
        forbidden_suffix=tuple(forbidden_suffix),
        settle=settle,
    )


SCENARIOS = {
    "unlocked_default_stock": ScenarioSpec(
        name="unlocked_default_stock", locked=False,
        initial_state=None, initial_request=None, corrupt_stock=False,
        target="none",
        boots=(
            _expectation(
                False, "default", "normal", 0, "none",
                [
                    "BOOTMGR_DECISION select=stock reason=no_request",
                    "BOOTMGR_KEXEC_LOAD role=stock ok",
                    "BOOTMGR_KEXEC_EXEC role=stock",
                    f"Linux version {KERNEL_RELEASE} ",
                    "STOCK_UPDATE_MARKER",
                ],
            ),
        ),
    ),
    "unlocked_target_success": ScenarioSpec(
        name="unlocked_target_success", locked=False,
        initial_state=("normal", 2), initial_request=b"target",
        corrupt_stock=False, target="ok",
        boots=(
            _expectation(
                False, "disk", "normal", 2, "target",
                [
                    "BOOTMGR_STATE_SAVE mode=normal attempts=3 limit=3",
                    "BOOTMGR_REQUEST_CONSUME ok",
                    "BOOTMGR_DECISION select=target reason=request_target",
                    "BOOTMGR_KEXEC_LOAD role=target ok",
                    "BOOTMGR_KEXEC_EXEC role=target",
                    f"Linux version {KERNEL_RELEASE} ",
                    "BOOTMGR_TARGET_STATE stage=before mode=normal attempts=3 limit=3",
                    "BOOTMGR_TARGET_STATE stage=after mode=normal attempts=0 limit=3",
                    "BOOTMGR_TARGET_SAVED",
                    "BOOTMGR_TARGET role=target mark=ok",
                    "BOOTMGR_TARGET_DONE",
                ],
                final_state=("normal", 0), final_request=None,
            ),
        ),
    ),
    "unlocked_target_invalid_fallback": ScenarioSpec(
        name="unlocked_target_invalid_fallback", locked=False,
        initial_state=None, initial_request=b"target",
        corrupt_stock=False, target="bad_sha",
        boots=(
            _expectation(
                False, "default", "normal", 0, "target",
                [
                    "BOOTMGR_TARGET_INVALID part=kernel",
                    "BOOTMGR_REQUEST_CONSUME ok",
                    "BOOTMGR_FALLBACK select=stock reason=target_invalid",
                    "BOOTMGR_DECISION select=stock reason=target_invalid",
                    "BOOTMGR_KEXEC_LOAD role=stock ok",
                    "BOOTMGR_KEXEC_EXEC role=stock",
                    f"Linux version {KERNEL_RELEASE} ",
                    "STOCK_UPDATE_MARKER",
                ],
            ),
        ),
    ),
    "unlocked_target_fail_then_safe_mode": ScenarioSpec(
        name="unlocked_target_fail_then_safe_mode", locked=False,
        initial_state=("normal", 2), initial_request=b"target",
        corrupt_stock=False, target="fail",
        boots=(
            _expectation(
                False, "disk", "normal", 2, "target",
                [
                    "BOOTMGR_STATE_SAVE mode=normal attempts=3 limit=3",
                    "BOOTMGR_REQUEST_CONSUME ok",
                    "BOOTMGR_DECISION select=target reason=request_target",
                    "BOOTMGR_KEXEC_LOAD role=target ok",
                    "BOOTMGR_KEXEC_EXEC role=target",
                    f"Linux version {KERNEL_RELEASE} ",
                    "BOOTMGR_TARGET_STATE stage=before mode=normal attempts=3 limit=3",
                    "BOOTMGR_TARGET role=target mark=fail",
                    "BOOTMGR_TARGET_FAILED",
                ],
                final_state=("normal", 3), final_request=None,
            ),
            _expectation(
                False, "disk", "normal", 3, "none",
                [
                    "BOOTMGR_STATE_SAVE mode=safe attempts=3 limit=3",
                    "BOOTMGR_SAFE_MODE attempts=3 limit=3",
                    "BOOTMGR_DECISION select=stock reason=safe_mode",
                    "BOOTMGR_KEXEC_LOAD role=stock ok",
                    "BOOTMGR_KEXEC_EXEC role=stock",
                    f"Linux version {KERNEL_RELEASE} ",
                    "STOCK_UPDATE_MARKER",
                ],
                final_state=("safe", 3), final_request=None,
            ),
        ),
    ),
    "unlocked_stock_invalid_fatal": ScenarioSpec(
        name="unlocked_stock_invalid_fatal", locked=False,
        initial_state=None, initial_request=None, corrupt_stock=True,
        target="none",
        boots=(
            _expectation(
                False, "default", "normal", 0, "none",
                [
                    "BOOTMGR_DECISION select=stock reason=no_request",
                    "BOOTMGR_STOCK_INVALID part=kernel",
                    "BOOTMGR_FATAL no_bootable_payload",
                ],
                allow_fatal=True,
            ),
        ),
    ),
    "unlocked_request_invalid_consumed": ScenarioSpec(
        name="unlocked_request_invalid_consumed", locked=False,
        initial_state=None, initial_request=b"target\n",
        corrupt_stock=False, target="none",
        boots=(
            _expectation(
                False, "default", "normal", 0, "invalid",
                [
                    "BOOTMGR_REQUEST_INVALID",
                    "BOOTMGR_REQUEST_CONSUME ok",
                    "BOOTMGR_FALLBACK select=stock reason=request_invalid",
                    "BOOTMGR_DECISION select=stock reason=request_invalid",
                    "BOOTMGR_KEXEC_LOAD role=stock ok",
                    "BOOTMGR_KEXEC_EXEC role=stock",
                    f"Linux version {KERNEL_RELEASE} ",
                    "STOCK_UPDATE_MARKER",
                ],
            ),
        ),
    ),
    "locked_default_stock": ScenarioSpec(
        name="locked_default_stock", locked=True,
        initial_state=None, initial_request=None, corrupt_stock=False,
        target="none", locked_stock_stop=True,
        boots=(
            _expectation(
                True, "default", "normal", 0, "none",
                [
                    "BOOTMGR_DECISION select=stock reason=no_request",
                    "BOOTMGR_KEXEC_LOAD role=stock ok",
                    "BOOTMGR_KEXEC_EXEC role=stock",
                ],
                forbidden_suffix=FORBIDDEN_LOCKED_STOCK_SUFFIX,
                settle=1.5,
            ),
        ),
    ),
    "locked_target_success": ScenarioSpec(
        name="locked_target_success", locked=True,
        initial_state=("normal", 2), initial_request=b"target",
        corrupt_stock=False, target="ok",
        boots=(
            _expectation(
                True, "disk", "normal", 2, "target",
                [
                    "BOOTMGR_STATE_SAVE mode=normal attempts=3 limit=3",
                    "BOOTMGR_REQUEST_CONSUME ok",
                    "BOOTMGR_DECISION select=target reason=request_target",
                    "BOOTMGR_KEXEC_LOAD role=target ok",
                    "BOOTMGR_KEXEC_EXEC role=target",
                    "BOOTMGR_TARGET_STATE stage=before mode=normal attempts=3 limit=3",
                    "BOOTMGR_TARGET_STATE stage=after mode=normal attempts=0 limit=3",
                    "BOOTMGR_TARGET_SAVED",
                    "BOOTMGR_TARGET role=target mark=ok",
                    "BOOTMGR_TARGET_DONE",
                ],
                final_state=("normal", 0), final_request=None,
            ),
        ),
    ),
}
SCENARIO_ORDER = tuple(SCENARIOS)


# ---------------------------------------------------------------------------
# Host filesystem / QEMU helpers
# ---------------------------------------------------------------------------

def find_tools():
    tools = {}
    for name in ("mke2fs", "debugfs", "e2fsck"):
        for directory in ("/opt/homebrew/opt/e2fsprogs/sbin",
                          "/usr/local/opt/e2fsprogs/sbin"):
            candidate = Path(directory) / name
            if candidate.exists():
                tools[name] = str(candidate)
                break
        else:
            found = shutil.which(name)
            if not found:
                raise ValueError(f"missing e2fsprogs tool: {name}")
            tools[name] = found
    return tools


def verify_pin(path, expected_sha, label):
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"{label} missing: {path}")
    actual = digest_file(path)
    if actual != expected_sha:
        raise ValueError(f"{label} checksum mismatch: {path} ({actual})")
    return path


def load_pinned_busybox():
    for candidate in BUSYBOX_CANDIDATES:
        if candidate.is_file():
            data = candidate.read_bytes()
            actual = digest(data)
            if actual != BUSYBOX_SHA256:
                raise ValueError(
                    f"busybox checksum mismatch: {candidate} ({actual})")
            return data
    tried = ", ".join(str(path) for path in BUSYBOX_CANDIDATES)
    raise ValueError(f"busybox missing (tried {tried})")


def load_pinned_target_init():
    if not TARGET_INIT.is_file():
        raise ValueError(f"target fixture init missing: {TARGET_INIT}")
    data = TARGET_INIT.read_bytes()
    if len(data) != TARGET_INIT_SIZE:
        raise ValueError(
            f"target fixture init size mismatch: {len(data)} != {TARGET_INIT_SIZE}")
    actual = digest(data)
    if actual != TARGET_INIT_SHA256:
        raise ValueError(
            f"target fixture init checksum mismatch: {actual}")
    return data


def verify_fit_bundle(fit, stock_fit=None, *, locked_wrapper=False):
    """Strictly verify a built FIT plus its adjacent sidecars."""
    fit = Path(fit)
    if not fit.is_file():
        raise ValueError(f"FIT missing: {fit}")
    sidecar_path = fit.parent / "bootmgr-fit.sha256"
    if not sidecar_path.is_file():
        raise ValueError(f"FIT sidecar missing: {sidecar_path}")
    sidecar = parse_sidecar(sidecar_path.read_bytes(), fit.name)
    actual_fit_sha = digest_file(fit)
    if sidecar["fit"] != actual_fit_sha:
        raise ValueError(
            f"FIT sidecar checksum mismatch for {fit}: "
            f"{sidecar['fit']} != {actual_fit_sha}")
    if sidecar["stock_fit"] != STOCK_FIT_SHA256:
        raise ValueError(
            f"FIT sidecar stock-fit pin mismatch: {sidecar['stock_fit']}")
    if stock_fit is None:
        stock_fit = STOCK_FIT_DEFAULT
    stock_fit = Path(stock_fit)
    if not stock_fit.is_file():
        raise ValueError(f"stock FIT missing: {stock_fit}")
    actual_stock_sha = digest_file(stock_fit)
    if actual_stock_sha != sidecar["stock_fit"]:
        raise ValueError(
            f"stock FIT checksum mismatch: {actual_stock_sha} != "
            f"{sidecar['stock_fit']}")

    verify_fit, _, _, _ = get_verifier()
    summary = verify_fit(
        fit, stock_fit=stock_fit,
        expected_kernel_sha256=sidecar["kernel"],
        expected_ramdisk_sha256=sidecar["ramdisk"],
        locked_wrapper=locked_wrapper,
    )
    required = (
        "sha256", "size", "kernel_sha256", "kernel_size",
        "ramdisk_sha256", "ramdisk_size", "hashed_nodes_sha256",
    )
    for key in required:
        if key not in summary:
            raise ValueError(f"verify_fit summary missing {key}")
    if summary["sha256"] != sidecar["fit"] or summary["sha256"] != actual_fit_sha:
        raise ValueError("FIT summary sha256 mismatch")
    if summary["size"] != fit.stat().st_size:
        raise ValueError("FIT summary size does not match file size")
    if summary["kernel_sha256"] != sidecar["kernel"]:
        raise ValueError("FIT summary kernel hash mismatch")
    if summary["ramdisk_sha256"] != sidecar["ramdisk"]:
        raise ValueError("FIT summary ramdisk hash mismatch")
    if not (isinstance(summary["size"], int) and 0 < summary["size"] <= P1_BYTES):
        raise ValueError(f"FIT size out of range: {summary['size']}")
    if not (isinstance(summary["kernel_size"], int) and
            0 < summary["kernel_size"] <= 25165824):
        raise ValueError(f"FIT kernel size out of range: {summary['kernel_size']}")
    if not (isinstance(summary["ramdisk_size"], int) and
            0 < summary["ramdisk_size"] <= 25165824):
        raise ValueError(
            f"FIT ramdisk size out of range: {summary['ramdisk_size']}")
    hn_sha = summary["hashed_nodes_sha256"]
    if not isinstance(hn_sha, str) or len(hn_sha) != 64 or any(
            ch not in _HEX_LOWER for ch in hn_sha):
        raise ValueError("FIT summary hashed_nodes_sha256 is not a sha256 hex")
    hn_sidecar = fit.parent / (fit.name + ".hashed-nodes")
    if not hn_sidecar.is_file():
        raise ValueError(f"FIT hashed-nodes sidecar missing: {hn_sidecar}")
    if digest_file(hn_sidecar) != hn_sha:
        raise ValueError("FIT hashed_nodes_sha256 sidecar mismatch")
    return summary


def read_slice(path, offset, length):
    with open(path, "rb") as handle:
        handle.seek(offset)
        data = handle.read(length)
    if len(data) != length:
        raise ValueError(
            f"short read at {offset}+{length} from {path}: got {len(data)}")
    return data


def write_slice(path, offset, data):
    with open(path, "r+b") as handle:
        handle.seek(offset)
        handle.write(data)


def immutable_digests(disk):
    return {
        name: digest(read_slice(disk, offset, length))
        for name, offset, length in IMMUTABLE_SLICES
    }


def make_disk(disk_path, p1_bytes, template_bytes, root_files, tools):
    """Create a sparse PW7 GPT+ext4 disk fixture under /tmp."""
    if len(p1_bytes) != P1_BYTES:
        raise ValueError(
            f"p1 image size {len(p1_bytes)} != {P1_BYTES}")
    if len(template_bytes) < 512:
        raise ValueError("GPT template too short")

    entries = build_gpt_entries()
    entries_crc = zlib.crc32(entries) & 0xFFFFFFFF
    pe_lba = 2
    bak_lba = TOTAL - 1
    bak_pe_lba = TOTAL - 1 - 32
    primary_header = build_gpt_header(1, bak_lba, pe_lba, entries_crc)
    backup_header = build_gpt_header(bak_lba, 1, bak_pe_lba, entries_crc)

    fs_tmp = Path(tempfile.mkdtemp(prefix="inklab-fs-", dir="/tmp"))
    try:
        root = fs_tmp / "root"
        root.mkdir()
        for rel_path, content in root_files.items():
            rel = Path(rel_path)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"invalid fixture path: {rel_path!r}")
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
        command = [
            tools["mke2fs"], "-q", "-F", "-t", "ext4", "-b", "4096",
            "-I", "256", "-i", "32768",
            "-U", "11111111-2222-3333-4444-555555555555",
            "-O", "^orphan_file,^metadata_csum_seed,^casefold",
            "-E", "root_owner=0:0", "-d", "root", "base.fs", str(FS_BLOCKS),
        ]
        result = subprocess.run(
            command, cwd=fs_tmp, capture_output=True)
        if result.returncode != 0:
            raise ValueError(
                f"mke2fs failed: {result.stderr.decode(errors='replace')}")
        fs_bytes = (fs_tmp / "base.fs").read_bytes()
        if len(fs_bytes) != FS_BYTES:
            raise ValueError(f"unexpected ext4 size: {len(fs_bytes)}")
    finally:
        shutil.rmtree(fs_tmp, ignore_errors=True)

    disk_path = Path(disk_path)
    with open(disk_path, "wb") as disk:
        disk.truncate(TOTAL * 512)
    write_slice(disk_path, 0, template_bytes[:512])
    write_slice(disk_path, 512, primary_header)
    write_slice(disk_path, pe_lba * 512, entries)
    write_slice(disk_path, bak_pe_lba * 512, entries)
    write_slice(disk_path, bak_lba * 512, backup_header)
    write_slice(disk_path, P1_OFFSET, p1_bytes)
    write_slice(disk_path, P10_START * 512, PREFIX)
    write_slice(disk_path, FS_LBA * 512, fs_bytes)
    return disk_path


def debugfs(tools, fs_img, command, *, write=False):
    args = [tools["debugfs"]] + (["-w"] if write else [])
    result = subprocess.run(
        args + ["-R", command, fs_img.name],
        cwd=fs_img.parent, capture_output=True)
    errors = [
        line for line in result.stderr.decode(errors="replace").splitlines()
        if line and not line.startswith("debugfs ")]
    if (not result.returncode and not write and len(errors) == 1 and
            "File not found by ext2_lookup" in errors[0]):
        return None
    if result.returncode or errors:
        raise ValueError(f"debugfs {command} failed: {errors!r}")
    return result.stdout


def debugfs_cat(tools, fs_img, path):
    return debugfs(tools, fs_img, f"cat {path}")


def run_e2fsck(tools, fs_img):
    result = subprocess.run(
        [tools["e2fsck"], "-fn", str(fs_img)], capture_output=True)
    if result.returncode != 0:
        raise ValueError(
            f"e2fsck failed rc={result.returncode}: "
            f"{result.stdout.decode(errors='replace')} "
            f"{result.stderr.decode(errors='replace')}")


def verify_disk_state(disk, tools, final_state, final_request):
    fs_bytes = read_slice(disk, FS_LBA * 512, FS_BYTES)
    check_tmp = Path(tempfile.mkdtemp(prefix="inklab-check-", dir="/tmp"))
    try:
        fs_img = check_tmp / "check.fs"
        fs_img.write_bytes(fs_bytes)
        run_e2fsck(tools, fs_img)
        state = debugfs_cat(tools, fs_img, "/inklab/bootmgr.state")
        expected_state = (
            None if final_state is None else state_bytes(*final_state))
        if state != expected_state:
            raise ValueError(
                f"state mismatch: expected {expected_state!r}, got {state!r}")
        request = debugfs_cat(tools, fs_img, "/inklab/request")
        if request != final_request:
            raise ValueError(
                f"request mismatch: expected {final_request!r}, got {request!r}")
        tmp = debugfs_cat(tools, fs_img, "/inklab/bootmgr.state.tmp")
        if tmp is not None:
            raise ValueError(f"stray state tmp file: {tmp!r}")
    finally:
        shutil.rmtree(check_tmp, ignore_errors=True)


def connect_unix(path, timeout, proc=None):
    end = time.time() + timeout
    last_error = None
    while time.time() < end:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(
                f"QEMU exited early (rc={proc.returncode}) before serial "
                f"socket {path} connected")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(str(path))
            return sock
        except OSError as error:
            last_error = error
            sock.close()
            time.sleep(0.05)
    raise RuntimeError(f"cannot connect to serial socket {path}: {last_error}")


def run_qemu(qemu, machine, uboot, disk, ser_sock, mon_sock, stderr_path,
             timeout, settle, line_markers, plain_markers=STOP_PLAIN_MARKERS,
             regex=STOP_REGEX):
    command = [
        str(qemu), "-M", machine, "-display", "none",
        "-monitor", f"unix:{mon_sock},server=on,wait=off",
        "-bios", str(uboot),
        "-drive", f"if=sd,format=raw,file={disk}",
        "-serial", f"unix:{ser_sock},server=on,wait=on",
    ]
    stderr_path = Path(stderr_path)
    stderr_path.parent.mkdir(parents=True, exist_ok=True)
    with stderr_path.open("wb") as err_file:
        proc = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=err_file)
    raw = bytearray()
    stop = None
    timed_out = False
    sock = None
    try:
        sock = connect_unix(
            ser_sock, timeout=min(10.0, max(1.0, timeout)), proc=proc)
        sock.setblocking(False)
        end = time.time() + timeout
        settle_end = None
        while True:
            now = time.time()
            if settle_end is not None:
                if now >= settle_end:
                    break
                wait = min(0.05, max(0.0, settle_end - now))
            else:
                if now >= end:
                    timed_out = stop is None
                    break
                wait = min(0.1, max(0.0, end - now))
            readable, _, _ = select.select([sock], [], [], wait)
            if not readable:
                if stop is None and proc.poll() is not None:
                    break
                continue
            try:
                data = sock.recv(4096)
            except BlockingIOError:
                continue
            except OSError:
                break
            if not data:
                break
            raw.extend(data)
            if stop is None:
                match = find_stop(
                    bytes(raw), line_markers=line_markers,
                    plain_markers=plain_markers, regex=regex)
                if match is not None:
                    stop = match
                    if settle > 0:
                        settle_end = time.time() + settle
                    else:
                        break
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
        else:
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        for path in (mon_sock, ser_sock):
            try:
                Path(path).unlink()
            except OSError:
                pass
    return bytes(raw), stop, timed_out


def build_scenario_root_files(spec, stock_kernel, stock_initrd, busybox_bytes,
                              target_init_bytes, conf_text):
    root_files = {}
    fixture_lines = [
        f"scenario={spec.name}",
        f"locked={spec.locked}",
        f"corrupt_stock={spec.corrupt_stock}",
        f"target={spec.target}",
        f"initial_state={spec.initial_state!r}",
        f"initial_request={spec.initial_request!r}",
        f"stock_kernel_size={len(stock_kernel)} sha256={digest(stock_kernel)}",
        f"stock_initrd_size={len(stock_initrd)} sha256={digest(stock_initrd)}",
        f"busybox_size={len(busybox_bytes)} sha256={digest(busybox_bytes)}",
        f"target_init_size={len(target_init_bytes)} "
        f"sha256={digest(target_init_bytes)}",
    ]
    if spec.target != "none":
        target_fail = spec.target == "fail"
        target_initrd = build_fixture_initrd(
            busybox_bytes, target_init_bytes, conf_text,
            target_fail=target_fail)
        if spec.target == "bad_sha":
            tconf = target_conf(
                stock_kernel, target_initrd, kernel_sha="0" * 64)
        else:
            tconf = target_conf(stock_kernel, target_initrd)
        root_files["inklab/astra/zImage"] = stock_kernel
        root_files["inklab/astra/initrd"] = target_initrd
        root_files["inklab/target.conf"] = tconf.encode("utf-8")
        fixture_lines.extend([
            f"target_initrd_size={len(target_initrd)} "
            f"sha256={digest(target_initrd)}",
            "target_conf:",
            *("  " + line for line in tconf.splitlines()),
        ])
    if spec.initial_state is not None:
        root_files["inklab/bootmgr.state"] = state_bytes(*spec.initial_state)
    if spec.initial_request is not None:
        root_files["inklab/request"] = spec.initial_request
    fixture_lines.extend([
        "production_conf:",
        *("  " + line for line in conf_text.splitlines()),
    ])
    return root_files, "\n".join(fixture_lines) + "\n"


def save_text(path, data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def run_scenario(spec, args, context, out, artifacts):
    stock_kernel = context["stock_kernel"]
    stock_initrd = context["stock_initrd"]
    busybox_bytes = context["busybox_bytes"]
    target_init_bytes = context["target_init_bytes"]
    conf_text = context["conf_text"]
    variant = "locked" if spec.locked else "unlocked"
    p1_base = context["p1_images"][variant]
    p1_layout = context["p1_layout"]
    tools = context["tools"]
    qemu = context["qemu"]
    uboot = context["uboot"]
    template_bytes = context["template_bytes"]

    scenario_dir = out / spec.name
    scenario_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="inklab-fullmachine-", dir="/tmp"))
    try:
        root_files, fixture_text = build_scenario_root_files(
            spec, stock_kernel, stock_initrd, busybox_bytes,
            target_init_bytes, conf_text)
        if args.keep:
            artifacts.append(save_text(
                scenario_dir / "fixture.txt", fixture_text))
        if spec.corrupt_stock:
            off_k = p1_layout["off_k"]
            ksize = p1_layout["stock_kernel_size"]
            pattern = (BAD_KERNEL * (ksize // len(BAD_KERNEL) + 1))[:ksize]
            corrupted = bytearray(p1_base)
            corrupted[off_k:off_k + ksize] = pattern
            p1_bytes = bytes(corrupted)
        else:
            p1_bytes = p1_base
        disk = work / "emmc.img"
        make_disk(disk, p1_bytes, template_bytes, root_files, tools)
        baseline = immutable_digests(disk)
        if args.keep:
            baseline_text = "".join(
                f"{name}={value}\n" for name, value in baseline.items())
            artifacts.append(save_text(
                scenario_dir / "immutable-baseline.txt", baseline_text))

        machine = MACHINE_LOCKED if spec.locked else MACHINE_UNLOCKED
        line_markers = STOP_LINE_MARKERS_BASE
        if spec.locked_stock_stop:
            line_markers = line_markers + (LOCKED_STOCK_EXEC_TEXT,)

        for boot_index, expect in enumerate(spec.boots, 1):
            if len(spec.boots) == 1:
                boot_dir = scenario_dir
                label = spec.name
            else:
                boot_dir = scenario_dir / f"boot-{boot_index}"
                label = f"{spec.name}-{boot_index}"
            boot_dir.mkdir(parents=True, exist_ok=True)
            before = immutable_digests(disk)
            if before != baseline:
                changed = [
                    name for name in baseline
                    if before.get(name) != baseline.get(name)]
                raise ValueError(
                    f"immutable regions changed before boot {boot_index}: "
                    f"{changed}")
            stderr_path = boot_dir / "qemu.stderr"
            ser_sock = work / f"ser-{boot_index}.sock"
            mon_sock = work / f"mon-{boot_index}.sock"
            raw, stop, timed_out = run_qemu(
                qemu, machine, uboot, disk, ser_sock, mon_sock,
                stderr_path, args.timeout, expect.settle, line_markers)
            if stderr_path.exists():
                artifacts.append(stderr_path)
            if stop is not None:
                prefix = raw[:stop.offset]
                suffix = raw[stop.offset:]
            else:
                prefix = raw
                suffix = b""
            artifacts.append(save_text(boot_dir / "serial.log", prefix))
            if suffix:
                artifacts.append(save_text(
                    boot_dir / "serial-suffix.log", suffix))
            events = parse_events(prefix)
            artifacts.append(save_text(
                boot_dir / "events.txt",
                "".join(f"{event}\n" for event in events)))

            if stop is None:
                detail = "timed out" if timed_out else "serial/QEMU ended"
                raise ValueError(
                    f"{label}: no stop marker matched ({detail}, "
                    f"{len(raw)} serial bytes)")
            faults = scan_faults(prefix, allow_fatal=expect.allow_fatal)
            if faults:
                raise ValueError(f"{label}: fault tokens in serial: {faults}")
            wanted = list(expect.expected_events)
            for index in range(max(len(wanted), len(events))):
                if wanted[index:index + 1] != events[index:index + 1]:
                    raise ValueError(
                        f"{label}: event mismatch at {index}: expected "
                        f"{wanted[index:index + 1]!r}, got "
                        f"{events[index:index + 1]!r}")
            for token in expect.forbidden_suffix:
                if token in suffix:
                    raise ValueError(
                        f"{label}: forbidden post-stop pattern present: "
                        f"{token!r}")
            after = immutable_digests(disk)
            if after != baseline:
                changed = [
                    name for name in baseline
                    if after.get(name) != baseline.get(name)]
                raise ValueError(
                    f"{label}: immutable regions changed after boot: {changed}")
            verify_disk_state(
                disk, tools, expect.final_state, expect.final_request)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario", default="all", choices=("all", *SCENARIO_ORDER),
        help="run one scenario or all (default: all)")
    parser.add_argument(
        "--keep", action="store_true",
        help="retain extra small fixture/check text files in the run directory")
    parser.add_argument(
        "--qemu", type=Path, default=QEMU_DEFAULT,
        help="QEMU binary (must match the pinned sha256)")
    parser.add_argument(
        "--stock-fit", type=Path, default=STOCK_FIT_DEFAULT,
        help="pinned stock FIT used as reference and payload source")
    parser.add_argument(
        "--p1-image", type=Path, default=PROD_P1_DEFAULT,
        help="unlocked production p1 image (default: %(default)s)")
    parser.add_argument(
        "--unlocked-fit", type=Path, default=PROD_FIT_DEFAULT,
        help="unlocked production p1 FIT (default: %(default)s)")
    parser.add_argument(
        "--locked-fit", type=Path, default=LOCKED_FIT_DEFAULT,
        help="locked p1 test FIT (default: %(default)s)")
    parser.add_argument(
        "--timeout", type=float, default=90.0,
        help="per-boot QEMU serial deadline in seconds (default: 90)")
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout must be positive")

    names = list(SCENARIO_ORDER) if args.scenario == "all" else [args.scenario]
    tools = find_tools()
    qemu = verify_pin(args.qemu, QEMU_SHA256, "QEMU")
    uboot = verify_pin(STOCK_UBOOT, STOCK_UBOOT_SHA256, "stock U-Boot FIT")
    verify_pin(GPT_TEMPLATE, GPT_TEMPLATE_SHA256, "GPT template")
    busybox_bytes = load_pinned_busybox()
    target_init_bytes = load_pinned_target_init()
    if digest(LOCKED_WRAPPER_INIT) != LOCKED_WRAPPER_INIT_SHA256:
        raise ValueError("internal locked wrapper init pin mismatch")

    stock_fit = verify_pin(args.stock_fit, STOCK_FIT_SHA256, "stock FIT")
    verify_fit, stock_payloads, verify_p1_image, expected_conf_text = (
        get_verifier())
    stock_kernel, stock_initrd = stock_payloads(stock_fit)
    template_bytes = GPT_TEMPLATE.read_bytes()

    p1_path = Path(args.p1_image)
    if not p1_path.is_file():
        raise ValueError(f"production p1 image missing: {p1_path}")
    p1_data = p1_path.read_bytes()
    p1_summary = verify_p1_image(
        p1_data, stock_fit=stock_fit, locked_wrapper=False)
    p1_sidecar = p1_path.parent / (p1_path.name + ".sha256")
    if not p1_sidecar.is_file():
        raise ValueError(f"p1 checksum sidecar missing: {p1_sidecar}")
    expected_sidecar = f"{p1_summary['sha256']}  {p1_path.name}\n".encode("ascii")
    if p1_sidecar.read_bytes() != expected_sidecar:
        raise ValueError(f"p1 checksum sidecar content mismatch: {p1_sidecar}")

    needed_unlocked = any(not SCENARIOS[name].locked for name in names)
    needed_locked = any(SCENARIOS[name].locked for name in names)
    fit_summaries = {}
    p1_images = {"unlocked": p1_data}
    p1_layout = {
        "off_k": p1_summary["off_k"],
        "off_r": p1_summary["off_r"],
        "stock_kernel_size": p1_summary["stock_kernel_size"],
        "stock_initrd_size": p1_summary["stock_initrd_size"],
    }
    if needed_unlocked:
        fit_path = Path(args.unlocked_fit)
        fit_summaries["unlocked"] = verify_fit_bundle(
            fit_path, stock_fit=stock_fit, locked_wrapper=False)
        unlocked_fit_bytes = fit_path.read_bytes()
        if unlocked_fit_bytes != p1_data[:p1_summary["fit_size"]]:
            raise ValueError(
                "production FIT does not match p1 image FIT prefix")
    if needed_locked:
        fit_path = Path(args.locked_fit)
        fit_summaries["locked"] = verify_fit_bundle(
            fit_path, stock_fit=stock_fit, locked_wrapper=True)
        locked_fit_path = Path(fit_path)
        locked_fit_bytes = locked_fit_path.read_bytes()
        off_k = p1_summary["off_k"]
        if len(locked_fit_bytes) > off_k:
            raise ValueError(
                f"locked FIT {len(locked_fit_bytes)} exceeds p1 "
                f"kernel offset {off_k}")
        locked_p1 = (
            locked_fit_bytes
            + b"\x00" * (off_k - len(locked_fit_bytes))
            + p1_data[off_k:])
        if len(locked_p1) != P1_BYTES:
            raise ValueError("locked p1 image size mismatch")
        locked_summary = verify_p1_image(
            locked_p1, stock_fit=stock_fit, locked_wrapper=True)
        for key in ("off_k", "off_r", "stock_kernel_size",
                    "stock_initrd_size"):
            if locked_summary[key] != p1_layout[key]:
                raise ValueError(
                    f"locked p1 layout mismatch for {key}: "
                    f"{locked_summary[key]} != {p1_layout[key]}")
        p1_images["locked"] = locked_p1

    OUT.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="run-", dir=str(OUT)))
    print(f"Artifacts: {out}", flush=True)
    print(
        f"Verified p1 image: sha256={p1_summary['sha256']} "
        f"size={p1_summary['size']} fit_size={p1_summary['fit_size']} "
        f"off_k={p1_summary['off_k']} off_r={p1_summary['off_r']} "
        f"slack={p1_summary['slack']}", flush=True)
    for key, summary in fit_summaries.items():
        print(
            f"Verified FIT {key}: sha256={summary['sha256']} "
            f"size={summary['size']}", flush=True)

    context = {
        "tools": tools,
        "qemu": qemu,
        "uboot": uboot,
        "template_bytes": template_bytes,
        "stock_kernel": stock_kernel,
        "stock_initrd": stock_initrd,
        "busybox_bytes": busybox_bytes,
        "target_init_bytes": target_init_bytes,
        "conf_text": expected_conf_text().decode("ascii"),
        "p1_images": p1_images,
        "p1_layout": p1_layout,
    }
    artifacts = []
    passed = 0
    for name in names:
        spec = SCENARIOS[name]
        try:
            run_scenario(spec, args, context, out, artifacts)
        except (OSError, ValueError, subprocess.SubprocessError,
                RuntimeError) as error:
            print(
                f"FAIL {name}: {error} (artifacts: {out / name})",
                file=sys.stderr)
        else:
            passed += 1
            print(f"PASS {name} (artifacts: {out / name})", flush=True)

    sums_path = out / "SHA256SUMS"
    seen = set()
    with sums_path.open("w") as sums:
        for path in artifacts:
            try:
                rel = path.resolve().relative_to(out.resolve())
            except ValueError:
                continue
            if rel in seen or not path.is_file():
                continue
            seen.add(rel)
            sums.write(f"{digest_file(path)}  {rel.as_posix()}\n")
    print(f"{passed}/{len(names)} scenarios passed")
    return 0 if passed == len(names) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError, RuntimeError) as error:
        sys.exit(f"bootmgr full-machine test setup failed: {error}")
