"""Check the relocated reader's PMIC and touch traffic before a stock reset.

The register and wire traces must agree. Leave all MMIO, block and reset
records intact for the independent journal and stock verifiers.
"""
import io
import re

from . import guest_trace, save_trace, warm_trace, watch_trace
from .pmic_trial import DMA1, DMA2, I2C1, I2C2, _writes, transaction

TX, RX = 0x47a02000, 0x47a02040
TOUCH_TX, TOUCH_RX = 0x47a01000, 0x47a01040
PMIC_IDLE = (("read", DMA1 + 8, 0), ("read", I2C1 + 0x24, 0), ("read", I2C1 + 12, 0))
TOUCH_IDLE = (("read", DMA2 + 8, 0), ("read", I2C2 + 12, 0))
REPORT_BYTE = re.compile(r"i2c_recv recv\(addr:0x38\) data:0x[0-9a-f]{2}")
WIRE = re.compile(rb"i2c_(?:event (?:start|start_async|finish|nack)\(addr:0x[0-9a-f]{2}\)"
                  rb"|(send|send_async|recv) \1\(addr:0x[0-9a-f]{2}\) data:0x[0-9a-f]{2})")
WINDOWS = ((I2C1, 256), (I2C2, 256), (DMA1, 128), (DMA2, 128))


def _events(raw, boundary, keep):
    """Interleave controller operations with actual bus callbacks in trace order."""
    started = stock = False
    regions = {}
    for line in io.BytesIO(raw):
        if len(line) > 512 or not line.endswith(b"\n"):
            raise RuntimeError("Oversized or partial input trace row")
        if line == warm_trace.START:
            if started:
                raise RuntimeError("Duplicate reader start")
            started = True
        if line == boundary:
            if not started or stock:
                raise RuntimeError("Wrong order of reader and stock startup")
            stock = True
        if line.startswith(b"i2c_"):
            if not started or not WIRE.fullmatch(line[:-1]):
                raise RuntimeError("Malformed or premature I2C callback")
            # Disabling tracing via QMP races with early stock device activity.
            # These rows cannot complete a pending reader transaction.
            if not stock:
                yield line[:-1].decode("ascii")
            continue
        keep.extend(line)
        if stock or not line.startswith(b"memory_region_ops_"):
            continue
        m = save_trace.MMIO.fullmatch(line[:-1])
        if not m:
            raise RuntimeError("Malformed MMIO access")
        mr, addr, size = int(m[3], 16), int(m[4], 16), int(m[6])
        base = next((base for base, span in WINDOWS if base <= addr < base + span), None)
        if (base is None and mr not in regions.values() and b"mtk-i2c" not in m[7]
                and all(addr + size <= page or addr >= page + 4096
                        for page in (I2C1, I2C2, 0x11000000, 0x11007000))):
            continue
        dma = base in (DMA1, DMA2)
        if (not started or base is None or not mr or m[2] != b"0" or size != (4 if dma else 2)
                or m[7] != (b"mtk-i2c.dma" if dma else b"mtk-i2c")
                or (base not in regions and mr in regions.values()) or regions.setdefault(base, mr) != mr):
            raise RuntimeError("Unexpected reader I2C register window, mapping, width or CPU")
        yield m[1].decode("ascii"), addr, int(m[5], 16)
    if not stock:
        raise RuntimeError("Missing reader reset")


def _touch(pointer, identity=None):
    length = 21 if identity is None else 1
    yield from TOUCH_IDLE
    yield from _writes(I2C2, (0x10, 0x33e), (4, 0x70), (0x38, 1), (8, 15),
                       (0x14, 1), (0x6c, length), (0x18, 2))
    yield from _writes(DMA2, (0, 0), (0x18, 0), (0x54, 0), (0x58, 0),
                       (0x1c, TOUCH_TX), (0x20, TOUCH_RX), (0x24, 1), (0x28, length), (8, 1))
    yield "write", I2C2 + 0x24, 1
    if identity is None:
        # Only the bytes of a contact report depend on where the user taps.
        start, send, restart, finish = transaction(0x38, pointer)
        yield from (start, send, restart)
        yield from (REPORT_BYTE,) * length
        yield finish
    else:
        yield from transaction(0x38, pointer, identity)
    yield "read", I2C2 + 12, 1
    yield from _writes(I2C2, (8, 0), (12, 1))
    yield "write", DMA2 + 8, 0
    yield from reversed(TOUCH_IDLE)


def _sample(external, charger, thermistor):
    for pointer, *reply in ((0x67, 0x30), (0x68, external), (0x65, charger), (0x6c, thermistor),
                            (0x8c, 0x0f, 0xa0), (0xa1, 0x0a, 0xf0)):
        yield from PMIC_IDLE
        yield from _writes(I2C1, (8, 0), (0x38, 1), (0x10, 0x33e), (4, 0x96),
                           (0x14, 1), (0x6c, len(reply)), (0x18, 2))
        yield from _writes(DMA1, (0x18, 0), (0x54, 0), (0x58, 0),
                           (0x1c, TX), (0x20, RX), (0x24, 1), (0x28, len(reply)))
        yield from PMIC_IDLE
        yield "write", DMA1 + 8, 1
        yield "read", DMA1 + 8, 1
        yield "write", I2C1 + 0x24, 1
        yield from transaction(0x4b, pointer, *reply)
        yield "read", I2C1 + 12, 1
        yield "read", I2C1 + 0x24, 1
        yield "read", DMA1 + 8, 1
        yield "write", I2C1 + 0x24, 0
        yield "write", DMA1 + 8, 0
        yield "write", I2C1 + 12, 1
        yield from PMIC_IDLE


def _match(events, expected):
    for want in expected:
        got = next(events, None)
        if want is REPORT_BYTE:
            if not isinstance(got, str) or not REPORT_BYTE.fullmatch(got):
                raise RuntimeError("Missing touch report byte")
        elif want != got:
            raise RuntimeError(f"Unexpected I2C operation, expected {want!r}, received {got!r}")


def validate(raw, frames, *, watchdog, ops, initial, writes, external, samples=None, loss=None):
    """Check full six-register samples interleaved with complete touch transactions."""
    if (type(watchdog) is not bool or not isinstance(external, (list, tuple)) or not external
            or any(type(bit) is not int or bit not in (0, 1) for bit in external)):
        raise ValueError("Expected a reset mode and an ordered binary input history")
    if samples is None:
        samples = [(0, 0)] * len(external)
    if (not isinstance(samples, (list, tuple)) or len(samples) != len(external)
            or any(not isinstance(row, (list, tuple)) or len(row) != 2
                   or any(type(byte) is not int or not 0 <= byte < 255 for byte in row)
                   for row in samples)):
        raise ValueError("Expected a charger and thermistor status for every sample")
    if not raw or len(raw) > warm_trace.TRACE_LIMIT or not raw.endswith(warm_trace.STOP):
        raise RuntimeError("Incomplete or oversized power trace")
    boundary = watch_trace.EXPIRED if watchdog else guest_trace.RESET
    keep = bytearray()
    events = _events(raw, boundary, keep)
    _match(events, PMIC_IDLE)
    _match(events, [("write", I2C2 + 8, 0)])
    _match(events, _touch(0xa3, 0x54))
    _match(events, _touch(0x9f, 0x52))
    count, transfers = 0, 2
    for first in events:
        if first == TOUCH_IDLE[0]:
            expected = _touch(1)
            transfers += 1
        elif first == PMIC_IDLE[0] and count < len(external):
            expected = _sample(external[count], *samples[count])
            count += 1
        else:
            raise RuntimeError("Unexpected transaction between input samples")
        next(expected)  # first idle check was consumed above
        _match(events, expected)
    if count != len(external):
        raise RuntimeError("Missing battery sample")
    activity, boot = save_trace.validate(bytes(keep), frames, watchdog=watchdog,
                                         ops=ops, initial=initial, writes=writes, loss=loss)
    if activity["touch_transfers"] != transfers:
        raise RuntimeError("Touch DMA count differs from I2C transaction count")
    activity.update(pmic_reads=count * 6, pmic_samples=count, pmic_tx=TX, pmic_rx=RX,
                    pmic_rx_bytes=count * 8, pmic_writes=0, input_history=list(external),
                    charger_history=[row[0] for row in samples], thermistor_history=[row[1] for row in samples])
    return activity, boot
