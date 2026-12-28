"""Reading time and vocabulary for Zero. Each edition owns a 16 KiB slot."""
import struct

ADDRESS = 0x50280000
SIZE = 16384
HEADER = struct.Struct("<4I")  # seconds, forward turns, timed turns, timed seconds
WORD = struct.Struct("<4I64s256s")  # page, learned, byte lengths, term and XPointer
LIMIT = 48


def record(log):
    if not isinstance(log, dict):
        raise ValueError("Invalid reading log")
    data = bytearray(SIZE)
    stats = log.get("stats", [0] * 4)
    if (not isinstance(stats, list) or len(stats) != 4
            or any(type(n) is not int or not 0 <= n <= 0xffffffff for n in stats)):
        raise ValueError("Invalid reading time")
    seconds, pages, timed, elapsed = stats
    if timed > pages or not 2 * timed <= elapsed <= min(seconds, 120 * timed):
        raise ValueError("Invalid reading pace")
    HEADER.pack_into(data, 0, *stats)
    words = log.get("words", {})
    if not isinstance(words, dict) or len(words) > LIMIT:
        raise ValueError("Invalid vocabulary list")
    for index, row in words.items():
        if (not isinstance(index, str) or not index.isdecimal()
                or not 0 <= int(index) < LIMIT or str(int(index)) != index
                or not isinstance(row, list) or len(row) != 4):
            raise ValueError("Invalid vocabulary slot")
        page, known, term, anchor = row
        if (type(page) is not int or not 1 <= page <= 65535 or type(known) is not int
                or known not in (0, 1) or not isinstance(term, str)
                or not 1 <= len(term.encode()) <= 64 or not term.strip()
                or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in term)
                or not isinstance(anchor, str) or len(anchor) > 512):
            raise ValueError("Invalid vocabulary entry")
        text, xp = term.encode(), bytes.fromhex(anchor)
        if xp and (not xp.startswith(b"/") or b"\0" in xp):
            raise ValueError("Invalid vocabulary anchor")
        WORD.pack_into(data, HEADER.size + WORD.size * int(index),
                       page, known, len(text), len(xp), text, xp)
    return data


def loader(state, folder):
    if len(state.ids) > 32:
        raise ValueError("Exceeded reading log storage")
    logs = [state.get("log:" + key, {}) for key in state.ids]
    if not any(logs):
        return []
    path = folder / "reading.bin"
    path.write_bytes(b"".join(map(record, logs)))
    filename = str(path.absolute()).replace(",", ",,")
    return ["-device", f"loader,file={filename},addr={ADDRESS:#x},force-raw=on"]


def consume(state, line):
    if not line.endswith(b"\n"):
        return True  # interrupted serial frame
    if len(line) > 720:
        raise ValueError("Oversized reading log")
    _, book, op, *values = line.split()
    if not book.isdigit() or int(book) >= len(state.ids):
        raise ValueError("Invalid reading log book")
    key = "log:" + state.ids[int(book)]
    with state.db:
        log = state.get(key, {})
        if op == b"S" and len(values) == 4:
            log["stats"] = list(map(int, values))
        elif op == b"W" and len(values) == 5:
            slot, page, learned, term, xp = values
            log.setdefault("words", {})[slot.decode()] = [
                int(page), int(learned), bytes.fromhex(term.decode()).decode(),
                "" if xp == b"-" else xp.decode()]
        elif op == b"D" and len(values) == 1 and 0 <= int(values[0]) < LIMIT:
            log.get("words", {}).pop(values[0].decode(), None)
        else:
            raise ValueError("Invalid reading log command")
        record(log)
        state.put(key, log)
    return True
