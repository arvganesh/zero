"""Separate a private, fixed-size reader journal from the virtual stock disk.

The caller supplies the original 65-sector image and all *attempted* 512-byte
writes, even if the device will persist only the first 64 bytes. QMP must
independently verify the two drives, flush counters and resulting image.
"""
import io
import re
import struct

from . import cold_store, guest_trace, idle_card, stock_geometry, warm_trace, watch_trace

BASE = 0x110ff000
NAME = b"amaro-journal"
MMIO = re.compile(
    rb"memory_region_ops_(read|write) cpu (-?\d+) mr (0x[0-9a-f]+) "
    rb"addr (0x[0-9a-f]+) value (0x[0-9a-f]+) size (1|2|4|8) name '([^'\r\n]+)'"
)
PAIR = [(0, 1), (1, 1)]


def _check_image(initial):
    if (not isinstance(initial, (bytes, bytearray)) or len(initial) != cold_store.SIZE
            or initial[:8] != cold_store.IMAGE_MAGIC or not any(initial[8:40]) or any(initial[40:512])):
        raise ValueError("Invalid initial journal image")


def _plan(ops, initial, writes):
    """Check the same read-pair / commit / verify order as room_nvm.rs."""
    _check_image(initial)
    if (not ops or any(not isinstance(op, tuple) or len(op) != 2 or
                       any(type(x) is not int for x in op) for op in ops)
            or any(not isinstance(b, (bytes, bytearray)) or len(b) != 512 for b in writes)):
        raise ValueError("Expected indexed commands and complete attempted sectors")
    torn = ops[-1][1] == 2
    # Each commit in these trials targets book zero. Only the final commit
    # may be interrupted, in which case both readback commands are absent.
    copies = len(ops) - 5 * len(writes) + (2 if torn else 0)
    if not 2 <= copies <= 64 or copies % 2:
        raise ValueError("Invalid journal startup extent")
    plan = [(i, 1) for i in range(copies)]
    for block in writes:
        generation = int.from_bytes(block[8:16], "little")
        if not generation:
            raise ValueError("Invalid generation")
        plan.extend([*PAIR, ((generation - 1) % 2, 2), *PAIR])
    if torn:
        del plan[-2:]
    if plan != list(ops):
        raise ValueError("Unexpected sector selection or readback order")
    return torn


def _words(op, start, data):
    for i, (word,) in enumerate(struct.iter_unpack("<I", data)):
        yield op, start + 4 * i, word


def _expected(ops, initial, writes, torn, *, denied=False):
    """MMIO writes are traced before the device callback, reads afterwards."""
    image = bytearray(initial)
    payloads = iter(writes)
    for pos, (slot, command) in enumerate(ops):
        if command == 1 and slot % 2 == 0:
            yield b"read", 0, 0x314d564e
            yield from _words(b"read", 0x20, image[8:40])
        yield b"write", 4, slot
        yield b"read", 4, slot
        offset = (slot + 1) * 512
        if command == 1:
            yield b"write", 8, 1
            yield b"preadv", offset, 512
            yield b"read", 12, 1
            yield from _words(b"read", 0x200, image[offset:offset + 512])
        else:
            block = next(payloads)
            cut = torn and pos == len(ops) - 1
            length = 64 if cut else 512
            yield from _words(b"write", 0x200, block)
            yield b"write", 8, 2
            if denied:
                # The controller counts the attempt and rejects the entire
                # sector before calling the backend or flushing it.
                yield b"read", 12, 2
                return
            yield b"pwritev", offset, length
            yield b"read", 12, 2 if cut else 1
            image[offset:offset + length] = block[:length]


def _loss_plan(loss, watchdog, ops, initial, writes):
    """Specify exactly what the three-book reader may access before returning."""
    if (watchdog or loss not in ("absent", "unbound", "foreign", "denied")
            or not isinstance(ops, (list, tuple)) or not isinstance(writes, (list, tuple))):
        raise ValueError("Expected a known journal loss case with a guest reset")
    if loss == "denied":
        # Six startup reads, one recheck pair, one rejected write, no readback.
        if (len(ops) != 9 or len(writes) != 1 or not _plan(ops, initial, writes)
                or int.from_bytes(writes[0][8:16], "little") != 4):
            raise ValueError("Expected a denied fourth generation on the three-book shelf")
        return _expected(ops, initial, writes, False, denied=True)
    if ops or writes:
        raise ValueError("No sector commands permitted without a matching journal")
    if loss == "absent":
        if initial is not None:
            raise ValueError("An absent journal cannot have an image")
    else:
        _check_image(initial)
        if loss == "foreign":
            # The first word differs, so each edition stops at this word.
            probe = [(b"read", 0, 0x314d564e), (b"read", 0x20, int.from_bytes(initial[8:12], "little"))]
            return iter(probe * 3)
    return iter(())


def _handle(match):
    return int(match[2], 16), int(match[3], 16)


def validate(raw, frames, *, watchdog, ops, initial, writes, loss=None):
    """Validate the journal and preserve all other rows for the reset checks.

    ops is the list of (slot, command) pairs from cold_trial._ops. The last
    command is a write only for the cut-write or denied-write experiments.
    Loss cases use a guest reset and never persist any part of a sector.
    """
    if type(watchdog) is not bool or type(frames) is not int or frames <= 0:
        raise ValueError("Expected a reset mode and a positive frame count")
    if len(raw) > warm_trace.TRACE_LIMIT or not raw.endswith(warm_trace.STOP):
        raise RuntimeError("Incomplete or oversized save trace")
    if loss is None:
        torn = _plan(ops, initial, writes)
        expected = _expected(ops, initial, writes, torn)
    else:
        torn = False
        expected = _loss_plan(loss, watchdog, ops, initial, writes)
    boundary = watch_trace.EXPIRED if watchdog else guest_trace.RESET
    stream = io.BytesIO(raw)
    # Preserve the exact two temporary snapshot writes for both existing
    # verifiers. The journal header is read once during device realization.
    setup = stream.readline(512) + stream.readline(512)
    journal = None
    if loss != "absent":
        header = stream.readline(512)
        block = idle_card.BLOCK.fullmatch(header[:-1])
        if (not header.endswith(b"\n") or not block or block[1] != b"preadv"
                or (block[4], block[5]) != (b"0", b"512") or not all(_handle(block))):
            raise RuntimeError("Expected a single prelaunch journal header read")
        journal = _handle(block)
    if stream.readline(512) != warm_trace.START:
        raise RuntimeError("Unexpected reader prelaunch activity")
    remaining = bytearray(setup + warm_trace.START)
    region = None
    probes = 0
    stock = False
    for line in stream:
        if len(line) > 512 or not line.endswith(b"\n"):
            raise RuntimeError("Invalid trace record")
        if line == boundary:
            if stock or next(expected, None) is not None:
                raise RuntimeError("Unexpected restart or missing journal transactions")
            stock = True
        # The stock verifier accepts additional block flags. Check the
        # backend even for those rows, regardless of how the flags print.
        if m := stock_geometry.IO.fullmatch(line[:-1]):
            handle = _handle(m)
            if stock:
                if journal is not None and (handle[0] == journal[0] or handle[1] == journal[1]):
                    raise RuntimeError("Journal handle used in stock phase")
            else:
                event = m[1], int(m[4]), int(m[5])
                if (not line.endswith(b" flags 0x0\n") or handle != journal
                        or event != next(expected, None)):
                    raise RuntimeError("Unexpected reader block operation")
                continue
        elif m := MMIO.fullmatch(line[:-1]):
            mr, addr, width = int(m[3], 16), int(m[4], 16), int(m[6])
            if (m[7].startswith(NAME) or mr == region
                    or addr < BASE + 4096 and addr + width > BASE):
                if (stock or m[7] != NAME or m[2] != b"0" or not mr or width != 4
                        or region not in (None, mr) or not BASE <= addr < BASE + 4096):
                    raise RuntimeError("Unexpected journal register access")
                region = mr
                value = int(m[5], 16)
                # journal_read returns ldl_le_p through a uint64_t callback.
                # This build traces sign-extended high-bit data before QEMU
                # masks the read to its 32-bit width. Writes stay unsigned.
                if len(m[5]) > 10:
                    if (m[1] != b"read" or len(m[5]) != 18
                            or not 0xffffffff80000000 <= value <= 0xffffffffffffffff):
                        raise RuntimeError("Invalid high bits on 32-bit journal word")
                    value &= 0xffffffff
                event = m[1], addr - BASE, value
                if event != next(expected, None):
                    raise RuntimeError("Wrong journal register order, data or status")
                if addr == BASE:
                    probes += 1
                continue
        remaining.extend(line)
    if not stock:
        raise RuntimeError("Missing reader reset")
    verifier = watch_trace if watchdog else guest_trace
    activity, boot = verifier.validate(bytes(remaining), frames)
    activity.update(journal_header_reads=int(journal is not None), journal_reads=len(ops) - len(writes),
                    journal_writes=len(writes), journal_torn=torn,
                    journal_write_bytes=0 if loss else len(writes) * 512 - (448 if torn else 0))
    if loss is not None:
        activity["journal_identity_probes"] = probes
    return activity, boot
