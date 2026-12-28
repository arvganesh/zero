"""Check the continuous Zero to stock trace for a guest-initiated reset.

PSCI is the boundary. A running guest reboot does not pause the VM. The
caller separately verifies the QMP guest-reset event and console output.
"""
import io
import re

from . import idle_card, stock_geometry, stock_return as cold, warm_trace


RESET = (b"arm_psci_call PSCI Call x0=0x0000000084000009 x1=0x0000000000000000 "
         b"x2=0x0000000000000000 x3=0x0000000000000000 cpuid=0x0\n")
# The two AArch32 CPUs in Bellatrix4 pass zero-extended register values.
CALL = re.compile(rb"arm_psci_call PSCI Call x0=0x00000000([0-9a-f]{8}) "
                  rb"x1=0x00000000[0-9a-f]{8} x2=0x00000000[0-9a-f]{8} "
                  rb"x3=0x00000000[0-9a-f]{8} cpuid=0x[01]\n")


def _stock(data):
    """Allow stock SMC and MMIO traffic without joining interrupted CPU records."""
    records = bytearray()
    registers = interrupted = False
    for row in io.BytesIO(data):
        if len(row) > 512 or not row.endswith(b"\n"):
            raise RuntimeError("Oversized or partial stock event")
        if row.startswith(b"arm_psci_call"):
            call = CALL.fullmatch(row)
            if not call or int(call[1], 16) in (0x84000008, 0x84000009, 0x84000012, 0xc4000012):
                raise RuntimeError("Invalid stock SMC, shutdown or second reboot")
        elif row.startswith(b"memory_region_ops_"):
            # QMP disables this trace after receiving RESET. Early stock
            # traffic can arrive before the monitor handles that command.
            mmio = idle_card.MMIO.fullmatch(row[:-1])
            if not mmio or mmio[2] not in (b"-1", b"0", b"1"):
                raise RuntimeError("Invalid stock MMIO event")
        else:
            registers = not row.startswith(b"blk_co_")
            if registers and interrupted:
                raise RuntimeError("Interrupted stock entry group")
            interrupted = False
            records += row
            continue
        interrupted = registers
    linux = bytes(records)
    warm_trace._stock(linux)
    return linux


def validate(raw: bytes, frames: int, *, stop_at_loop=False) -> tuple[dict, dict]:
    """Require exactly one uninterrupted CPU0 PSCI return and stock startup."""
    if type(frames) is not int or frames <= 0:
        raise ValueError("Expected a positive count of observed reader frames")
    if len(raw) > warm_trace.TRACE_LIMIT or not raw.endswith(warm_trace.STOP):
        raise RuntimeError("Incomplete or oversized guest reset trace")
    stream = io.BytesIO(raw)
    setup = stream.readline(512) + stream.readline(512)
    if stream.readline(512) != warm_trace.START:
        raise RuntimeError("Expected one snapshot before the reader")
    start = stream.tell()
    for row in stream:
        if row == RESET:
            break
        if len(row) > 512 or not row.startswith(b"memory_region_ops_"):
            raise RuntimeError("Unexpected event before guest restart")
    else:
        raise RuntimeError("Missing guest PSCI system reset")
    zero = setup + raw[start:stream.tell() - len(RESET)]
    idle = idle_card.validate(zero)
    if frames * 3 > zero.count(b"memory_region_ops_write "):
        raise RuntimeError("Insufficient display evidence for reader frames")
    idle["touch_transfers"] = cold._check_dma(zero, frames, expected=frames)
    linux = _stock(raw[stream.tell():-len(warm_trace.STOP)])
    return idle, stock_geometry._io(setup + linux, True, stop_at_loop=stop_at_loop)
