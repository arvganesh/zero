"""Match eMMC command ranges, host reads, guest DMA and RAM on the stock system volume."""
import hashlib
import io
import os
import re
import struct

from . import stock_geometry as stock, toprgu_trace as timer, warm_trace as warm

RAM = 0x40000000
BLOCK = 4096
CMD = re.compile(rb"zero_p8 cmd (17|18) ([0-9]{1,10}) ([0-9]{1,8})")
DMA = re.compile(rb"zero_p8 dma ([0-9]{1,10}) ([0-9]{1,10}) ([0-9]{1,8}) ([01]) ([a-f0-9]{64})")
INVALID = re.compile(rb"Invalid read at addr 0x([0-9A-F]+), size ([12]), region 'mt8113\.hwtcon\.cfa-mailbox', "
                     rb"reason: invalid size \(min:4 max:4\)")
OTHER = re.compile(rb"Invalid (?:read|write) at addr 0x[0-9A-F]+, size [1248], region '\(null\)', reason: rejected")
MARK = b"qmp_enter_query_name {}\n"


def _fields(page):
    """Map real ext directory field offsets to width and value, without exporting names."""
    pos, result = 0, {}
    while pos <= BLOCK - 8:
        inode, length, size, kind = struct.unpack_from("<IHBB", page, pos)
        if not inode or not size or kind > 7 or length % 4 or length < 8 + size or pos + length > BLOCK:
            return {}
        result[pos+4] = (2, length)
        result[pos+6] = (1, size)
        pos += length
    return result if pos == BLOCK else {}


def audit(raw, read, *, return_boot=False):
    if not raw or len(raw) > warm.TRACE_LIMIT or raw.count(warm.STOP) != (2 if return_boot else 1):
        raise RuntimeError("Unexpected bounds for the paused DMA trace")
    # runstate_set can precede the final vCPU stopping. A sole *new*
    # command after this marker has no host read or DMA to compare. Never
    # count it as completed, or allow it to hide an unfinished transfer.
    before, tail = raw.rsplit(warm.STOP, 1)
    pending = 0
    if tail:
        match = CMD.fullmatch(tail.removesuffix(b"\n"))
        if not tail.endswith(b"\n") or not match:
            raise RuntimeError("Unexpected activity after the pause marker")
        op, start, pending = map(int, match.groups())
        if (not stock.P8.start <= start < start + pending <= stock.P8.end or start % 512
                or pending % 512 or (op == 17 and pending != 512)):
            raise RuntimeError("Invalid pending command at stop")
    clean = bytearray()
    commands = segments = total = skipped = 0
    cursor = limit = 0
    backend = card = None
    low, rejected = [], []
    fields = {}
    for record in io.BytesIO(before + warm.STOP):
        if not record.endswith(b"\n") or len(record) > 512:
            raise RuntimeError("Malformed trace record")
        line = record[:-1]
        if match := CMD.fullmatch(line):
            opcode, pos, length = map(int, match.groups())
            if (cursor != limit or backend or not length or length % 512 or pos % 512
                    or not stock.P8.start <= pos < pos + length <= stock.P8.end
                    or (opcode == 17 and length != 512)):
                raise RuntimeError("Unexpected p8 command")
            cursor, limit = pos, pos + length
            commands += 1
        elif match := DMA.fullmatch(line):
            pos, dest, length, equal = map(int, match.groups()[:4])
            if (backend != (pos, length) or pos != cursor or not length or length % 512
                    or length > 1 << 20 or pos + length > limit or not equal
                    or not RAM <= dest < dest + length <= RAM + (1 << 30)):
                raise RuntimeError("Unexpected DMA offset, length, RAM readback or destination")
            data = read(pos - stock.P8.start, length)
            if len(data) != length or hashlib.sha256(data).hexdigest().encode() != match[5]:
                raise RuntimeError("p8 DMA bytes differ from the archived system image")
            if dest < RAM + BLOCK:
                if dest != RAM or length < BLOCK or (pos - stock.P8.start) % BLOCK:
                    raise RuntimeError("Partial destination in the first RAM page")
                low.append((pos - stock.P8.start) // BLOCK)
                fields = _fields(data[:BLOCK])
            cursor += length
            segments += 1
            total += length
            backend = None
        elif match := INVALID.fullmatch(line):
            off, width = 0xd0 + int(match[1], 16), int(match[2])
            if not low or not 0xd0 <= off < 0xf0:
                raise RuntimeError("Unattributed mailbox access")
            found = fields.get(off)
            value = found[1] if found and found[0] == width else None
            rejected.append((low[-1], off, width, value))
        elif OTHER.fullmatch(line):
            skipped += 1
        else:
            if line.startswith((b"Invalid ", b"zero_p8")) or b"cfa-mailbox" in line:
                raise RuntimeError("Unexpected memory diagnostic")
            if match := stock.IO.fullmatch(line):
                pos, length = int(match[4]), int(match[5])
                if pos < stock.P8.end and pos + length > stock.P8.start:
                    if (backend or match[1] != b"preadv" or not line.endswith(b" flags 0x0")
                            or cursor != pos or pos + length > limit or not length
                            or card not in (None, (match[2], match[3]))):
                        raise RuntimeError("Missing command or unexpected system volume I/O")
                    card, backend = (match[2], match[3]), (pos, length)
            clean.extend(record)
    if cursor != limit or backend or not commands or not segments:
        raise RuntimeError("Incomplete p8 access")
    errors = []
    for block, offset, width, value in sorted(set(rejected)):
        errors.append(dict(block=block, offset=offset, width=width, directory_value=value,
                           count=rejected.count((block, offset, width, value))))
    return dict(commands=commands, pending_bytes_at_pause=pending, segments=segments, bytes=total, page_zero=low,
                rejected_fields=errors, other_rejections=skipped, system_writes=0,
                dma_matches_archive=True, immediate_readback_matches=True), bytes(clean)


def validate(raw, *, return_boot=False):
    # The runner checked the full archived image while preparing the generated card.
    with (stock.SOURCE / "rootfs.img").open("rb") as source:
        return audit(raw, lambda pos, size: os.pread(source.fileno(), size, pos), return_boot=return_boot)


def full_boot(clean, info, data, slot, tree):
    head, phase = clean.removesuffix(warm.STOP).split(warm.START)
    regs, setup = timer._registers(head)
    if regs != [(b"reset", 1, 0, 0, 0, 0)] or phase.count(MARK) != 1:
        raise RuntimeError("Unexpected stock start or observation marker")
    boot = dict(info, reset_ns=0)
    timer._one(setup, phase, boot, data, slot, tree, "control", 1, None, boundary=MARK)
    return boot
