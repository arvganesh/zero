"""Check Bellatrix4 cable-trial I²C callbacks, without inspecting other MMIO.

Use -trace enable=i2c_*,file=... for this test. The callbacks name slave
addresses, not bus numbers. Controller mappings are checked separately.
"""
from itertools import chain
import re
import stat

from .pmic_trial import transaction


MAX_BYTES = 4 << 20
DET, PMIC, TOUCH = 0x35, 0x4b, 0x38
STATUS = {
    False: (0x02, 0x00, 0x00, 0x00, 0x80),
    True: (0x01, 0x00, 0x15, 0x20, 0x82),
}


def _events(path):
    """Accept one complete, bounded QEMU bus trace. Keep raw lines private."""
    try:
        info = path.lstat()
        size = info.st_size
        if not stat.S_ISREG(info.st_mode) or not 0 < size <= MAX_BYTES:
            raise RuntimeError("Invalid or oversized cable I2C trace")
        with path.open("rb") as stream:
            data = stream.read(size + 1)
    except OSError:
        raise RuntimeError("Missing or inaccessible cable I2C trace") from None
    if len(data) != size or not data.endswith(b"\n"):
        raise RuntimeError("Incomplete cable I2C trace")
    for line in data[:-1].split(b"\n"):
        if not line.startswith(b"i2c_") or len(line) > 96:
            raise RuntimeError("Expected a bus-only I2C trace")
        yield line.decode("ascii", errors="replace")


def _read(events, address, pointer, *reply):
    # The only outgoing byte allowed is the register pointer. Each
    # wildcard is a single incoming byte, never a control or pointer.
    rows = transaction(address, pointer, *(v or 0 for v in reply))
    for index, row in enumerate(rows):
        actual = next(events, None)
        if 3 <= index < 3 + len(reply) and reply[index - 3] is None:
            if actual and re.fullmatch(re.escape(row[:-2]) + "[0-9a-f]{2}", actual):
                continue
        elif actual == row:
            continue
        raise RuntimeError("Unexpected I2C read, data write or truncated transaction")


def _pmic(events):
    _read(events, PMIC, 0x67, 0x30)
    # The virtual PMIC supply and the detector input are independent.
    # The caller may deliberately set them to disagree.
    power = transaction(PMIC, 0x68, 0)
    alternate = transaction(PMIC, 0x68, 1)
    for a, b in zip(power, alternate, strict=True):
        if next(events, None) not in (a, b):
            raise RuntimeError("Unexpected PMIC external power read")
    _read(events, PMIC, 0x65, 0)
    _read(events, PMIC, 0x6c, 0)
    _read(events, PMIC, 0x8c, 0x0f, 0xa0)
    _read(events, PMIC, 0xa1, 0x0a, 0xf0)


def validate(path, expected):
    """Verify exact detector VBUS order and only the expected read protocols."""
    if not isinstance(expected, list) or not expected or any(type(b) is not bool for b in expected):
        raise ValueError("Expected a nonempty list of detector VBUS booleans")
    events = _events(path)
    _read(events, TOUCH, 0xa3, 0x54)
    _read(events, TOUCH, 0x9f, 0x52)
    samples = pmic_reads = reports = 0
    while (start := next(events, None)) is not None:
        # Match each group including the start event used for dispatch.
        group = chain((start,), events)
        if start == "i2c_event start(addr:0x35)" and samples < len(expected):
            # Separate reads avoid 0x01..0x06, which clear IRQ latches.
            _read(group, DET, 0x00, 0x01)
            _read(group, DET, 0x07, *STATUS[expected[samples]])
            samples += 1
        elif start == "i2c_event start(addr:0x4b)":
            _pmic(group)
            pmic_reads += 6
        elif start == "i2c_event start(addr:0x38)":
            # Gesture coordinates vary. Only the report register and
            # byte count matter to the bus audit.
            _read(group, TOUCH, 1, *([None] * 21))
            reports += 1
        else:
            raise RuntimeError("Unexpected cable I2C traffic")
    if samples != len(expected):
        raise RuntimeError("Missing detector sample")
    return dict(samples=samples, detector_reads=2 * samples, detector_rx_bytes=6 * samples,
                pmic_reads=pmic_reads, touch_reports=reports, data_writes=0,
                latch_reads=0, hardware_ready=False)
