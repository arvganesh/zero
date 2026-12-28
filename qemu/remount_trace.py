"""Check a Zero return and one unclean stock restart on the same virtual card.

The block trace records requests, not their completion or data. The caller
also checks the overlay identity and each boot's console independently.
"""
import io

from . import guest_trace, idle_card, stock_geometry as stock, user_fixture, warm_trace


FS_START = user_fixture.FS_START
FS_END = FS_START + user_fixture.BLOCKS * user_fixture.BLOCK
SUPERBLOCK = FS_START + 1024
SUPERBLOCK_END = SUPERBLOCK + 1024


def _writes(phase, media, journal=None, witness=None):
    """Count only guest requests from one independently validated stock boot."""
    entry = stock.ENTRY.search(phase)
    if entry is None:
        raise RuntimeError("Missing Linux entry in stock phase")
    read_header = False
    writes = total = headers = journal_reads = journal_writes = 0
    for row in stock.IO.finditer(phase):
        handle = int(row[2], 16), int(row[3], 16)
        if not all(handle) or (media is not None and handle != media):
            raise RuntimeError("Virtual card changed across stock boots")
        media = handle
        start, length = int(row[4]), int(row[5])
        end = start + length
        covers = start <= SUPERBLOCK and end >= SUPERBLOCK_END
        if row[1] == b"preadv":
            # A bootloader read cannot establish Linux's view of this mount.
            if row.start() > entry.start() and covers:
                read_header = True
            if (journal is not None and row.start() > entry.start() and read_header and not writes
                    and start <= journal and end >= journal + user_fixture.BLOCK):
                journal_reads += 1
            continue
        if witness is not None and start < witness + user_fixture.BLOCK and end > witness:
            raise RuntimeError("Unexpected change to the data block of the generated book")
        if journal is not None and start <= journal and end >= journal + user_fixture.BLOCK:
            journal_writes += 1
        if not FS_START <= start < end <= FS_END:
            raise RuntimeError("Write outside the generated ext4 filesystem")
        if start < SUPERBLOCK_END and end > SUPERBLOCK:
            if not read_header or not covers:
                raise RuntimeError("Incomplete or premature primary superblock write")
            headers += 1
        writes += 1
        total += length
    if not headers:
        raise RuntimeError("Missing primary superblock update")
    if journal is not None and not journal_reads:
        raise RuntimeError("Missing internal journal read before the first filesystem update")
    return media, writes, total, headers, journal_reads, journal_writes


def _inspections(raw, witness):
    """Account for exactly two read-only host requests at each CPU stop."""
    if len(raw) > warm_trace.TRACE_LIMIT or raw.count(warm_trace.STOP) != 2:
        raise RuntimeError("Expected two stopped stock boots")
    first, gap, end = raw.split(warm_trace.STOP)
    card = stock.IO.search(first, first.find(guest_trace.RESET))
    if card is None:
        raise RuntimeError("No stock SD handle")
    sd, image = int(card[2], 16), int(card[3], 16)

    def pair(stream):
        for pos in (FS_START, witness):
            line = stream.readline(512)
            match = idle_card.BLOCK.fullmatch(line[:-1])
            if (not line.endswith(b"\n") or not match or match[1] != b"preadv"
                    or int(match[2], 16) in (0, sd) or int(match[3], 16) != image
                    or int(match[4]) != pos or int(match[5]) != user_fixture.BLOCK):
                raise RuntimeError("Unexpected inspection while the guest was stopped")

    stream = io.BytesIO(gap)
    pair(stream)
    boundary = warm_trace.RESET + warm_trace.READY
    if stream.read(len(boundary)) != boundary:
        raise RuntimeError("Missing host interruption after inspection")
    pair(stream)
    if stream.read(len(warm_trace.START)) != warm_trace.START:
        raise RuntimeError("Missing second stock launch")
    final = io.BytesIO(end)
    pair(final)
    if final.read():
        raise RuntimeError("Unexpected final disk activity")
    return first + warm_trace.STOP + warm_trace.GAP + stream.read() + warm_trace.STOP


def validate(raw: bytes, frames: int, *, stop_at_loop=False, journal_block=None, witness_block=None) -> dict:
    """Require one PSCI return, then one host reset between stopped stock runs."""
    witness = None
    if witness_block is not None:
        if (type(witness_block) is not int or not 0 < witness_block < user_fixture.BLOCKS
                or witness_block == journal_block):
            raise ValueError("Expected a separate book block")
        witness = FS_START + witness_block * user_fixture.BLOCK
        raw = _inspections(raw, witness)
    if (len(raw) > warm_trace.TRACE_LIMIT or not raw.endswith(warm_trace.STOP)
            or raw.count(warm_trace.STOP) != 2 or raw.count(warm_trace.GAP) != 1):
        raise RuntimeError("Incomplete or unexpected remount trace boundaries")
    first, _, second = raw.partition(warm_trace.GAP)
    # The first validator requires a terminal STOP immediately before GAP.
    activity, first_boot = guest_trace.validate(first, frames, stop_at_loop=stop_at_loop)
    first_linux = first.partition(guest_trace.RESET)[2][:-len(warm_trace.STOP)]
    second_linux = guest_trace._stock(second[:-len(warm_trace.STOP)])
    # Reuse the single snapshot initialization for the existing I/O checker.
    # A real second setup in either phase is an unexpected early write.
    stream = io.BytesIO(first)
    setup = stream.readline(512) + stream.readline(512)
    second_boot = stock._io(setup + second_linux, True)
    journal = None
    if journal_block is not None:
        if type(journal_block) is not int or not 0 < journal_block < user_fixture.BLOCKS:
            raise ValueError("Expected an internal journal block in the generated volume")
        journal = FS_START + journal_block * user_fixture.BLOCK
    media, n1, total1, headers1, r1, w1 = _writes(first_linux, None, journal, witness)
    _, n2, total2, headers2, r2, w2 = _writes(second_linux, media, journal, witness)
    result = dict(io=activity, first=first_boot, second=second_boot,
                  writes=[n1, n2], write_bytes=[total1, total2],
                  superblock_writes=[headers1, headers2])
    if journal is not None:
        result.update(journal_header_reads=[r1, r2], journal_header_writes=[w1, w2])
    if witness is not None:
        result.update(host_inspection_reads=6, host_inspection_bytes=6 * user_fixture.BLOCK)
    return result
