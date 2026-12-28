"""Validate a continuous Bellatrix4 run split by one watchdog reset.

The caller independently checks the virtual timer, QMP WATCHDOG and RESET
events, the first CPU state and the stock console. No device access here.
"""
import io

from . import guest_trace, idle_card, stock_geometry, stock_return as cold, warm_trace


EXPIRED = b"watchdog_perform_action action=0\n"


def validate(raw: bytes, frames: int) -> tuple[dict, dict]:
    """Account for every record before expiry and require a full stock boot."""
    if type(frames) is not int or frames < 0:
        raise ValueError("Expected a nonnegative count of reader frames")
    if len(raw) > warm_trace.TRACE_LIMIT or not raw.endswith(warm_trace.STOP):
        raise RuntimeError("Incomplete or oversized watchdog trace")
    stream = io.BytesIO(raw)
    # Both phases must share these two original snapshot setup writes.
    setup = stream.readline(512) + stream.readline(512)
    if stream.readline(512) != warm_trace.START:
        raise RuntimeError("Expected one snapshot before the trial")
    first = stream.tell()
    for row in stream:
        if row == EXPIRED:
            break
        if len(row) > 512 or not row.startswith(b"memory_region_ops_"):
            raise RuntimeError("Unexpected event before watchdog expiry")
    else:
        raise RuntimeError("Missing watchdog reset")
    zero = setup + raw[first:stream.tell() - len(EXPIRED)]
    idle = idle_card.validate(zero, rejected=frames == 0)
    if frames:
        # Bound the expected DMA list before multiplying it by a caller count.
        if frames * 3 > zero.count(b"memory_region_ops_write "):
            raise RuntimeError("Insufficient display evidence for reader frames")
        idle["touch_transfers"] = cold._check_dma(zero, frames, expected=frames)
    # WATCHDOG QMP events can be throttled. The full trace must contain no
    # second watchdog action, host reset or guest-requested power transition.
    linux = guest_trace._stock(raw[stream.tell():-len(warm_trace.STOP)])
    return idle, stock_geometry._io(setup + linux, True)
