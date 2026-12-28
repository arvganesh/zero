"""Separate the RAM trial and stock boot in one Bellatrix4 execution trace.

Run-state records delimit CPU activity. The caller checks QMP reset completion,
the CPU, disk identity and serial output independently. No trace file offsets
are sampled while QEMU is still writing its log.
"""
import io
import re

from . import idle_card, stock_geometry, stock_return


START = b"runstate_set current_run_state 6 (prelaunch) new_state 9 (running)\n"
STOP = b"runstate_set current_run_state 9 (running) new_state 4 (paused)\n"
RESET = b"qmp_enter_system_reset {}\n"
READY = b"runstate_set current_run_state 4 (paused) new_state 6 (prelaunch)\n"
GAP = RESET + READY + START
TRACE_LIMIT = 32 << 20

# The -d cpu filter covers the first two ARM instructions only. Accept
# complete register dumps and the block records understood by stock_geometry.
REGISTERS = re.compile(
    b"".join(f"R{i:02d}=".encode() + rb"[0-9a-f]{8}" + (b"\n" if i % 4 == 3 else b" ")
             for i in range(16)) + rb"PSR=[0-9a-f]{8} [N-][Z-][C-][V-] A NS svc32\n"
)
NEXT_PC = re.compile(stock_geometry.ENTRY.pattern.replace(b"R15=40008000", b"R15=40008004"),
                     stock_geometry.ENTRY.flags)


def _stock(data):
    """Reject unknown lines, partial CPU dumps and stray visits to Linux."""
    if not data.endswith(b"\n"):
        raise RuntimeError("Missing or truncated stock evidence")
    pos = 0
    previous_entry = False
    while pos < len(data):
        if match := stock_geometry.IO.match(data, pos):
            if match.end() - pos >= 512:
                raise RuntimeError("Oversized stock block record")
            previous_entry = False
            pos = match.end() + 1
        elif match := REGISTERS.match(data, pos):
            # A TB can also begin at the second instruction. Accept one such
            # sample immediately after an actual entry with valid boot args.
            # _io independently requires one contiguous group at the entry.
            if stock_geometry.ENTRY.fullmatch(data, pos, match.end() - 1):
                previous_entry = True
            elif previous_entry and NEXT_PC.fullmatch(data, pos, match.end() - 1):
                previous_entry = False
            else:
                raise RuntimeError("Unexpected stock CPU state or entry sequence")
            pos = match.end()
        else:
            raise RuntimeError("Unexpected record during stock execution")


def validate(raw: bytes, case: str) -> tuple[dict, dict]:
    """Check an entire stopped-to-stopped run with just one overlay setup."""
    if case not in stock_return.CASES:
        raise ValueError("Unknown reader observation")
    if len(raw) > TRACE_LIMIT or not raw.endswith(STOP):
        raise RuntimeError("Incomplete or oversized warm reset trace")
    stream = io.BytesIO(raw)
    # The only writes before first execution must be the two real snapshot
    # setup records. Keep their identity for both existing storage verifiers.
    setup = stream.readline(512) + stream.readline(512)
    if stream.readline(512) != START:
        raise RuntimeError("Expected one snapshot before Zero")
    start = stream.tell()
    for row in stream:
        if row == STOP:
            break
        if len(row) > 512 or not row.startswith(b"memory_region_ops_"):
            raise RuntimeError("Unexpected record during Zero execution")
    zero = setup + raw[start:stream.tell() - len(STOP)]
    idle = idle_card.validate(zero, rejected=case != "reading")
    if case == "reading":
        idle["touch_transfers"] = stock_return._check_dma(zero, 7)
    # No device traffic, repeated reset or additional resume is allowed
    # between the two runs, even if the operation would be legal in Linux.
    if stream.read(len(GAP)) != GAP:
        raise RuntimeError("Expected one host reset while paused")
    linux = raw[stream.tell():-len(STOP)]
    _stock(linux)
    return idle, stock_geometry._io(setup + linux, True)
