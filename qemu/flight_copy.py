"""Infer how far the ARM32 loader copied before a simulated reset.

The observer sees RAM contents alone. A store of the original fill pattern
leaves no evidence, so each result gives inclusive byte-count bounds.
"""
import re


# Independent of the loader's input metadata, in ARM store order.
_SLOTS = (
    ("kernel", 0x46000000, 3 << 20, 3 << 20),
    ("tree", 0x44000000, 40, 512 << 10),
    ("shelf", 0x48000000, 1, 16 << 20),
)
_CHANGED = re.compile(rb"[^\xa5]")


def _bounds(payload, observed):
    """Match a source prefix followed by untouched fill, at legal store boundaries."""
    # Every byte after the final non-fill byte is still 0xa5. The loader
    # stores complete aligned words, then individual bytes for the tail.
    tail = len(payload) & ~3
    low = len(observed.rstrip(b"\xa5"))
    if low < tail:
        low = (low + 3) & ~3
    if observed[:low] != payload[:low]:
        raise ValueError("Destination is inconsistent with an ARM copy prefix")

    # A whole word of fill, or a fill byte in the tail, could already have
    # been copied. The first differing source byte rules out its whole store.
    marker = _CHANGED.search(payload, low)
    high = marker.start() if marker else len(payload)
    if high < tail:
        high &= ~3
    return low, high


def observe(windows, snapshots):
    """Check all three complete slots and report every possible copy boundary.

    A named payload phase requires a strictly interior cut in that payload.
    An exact boundary between payloads and intervals spanning phases are
    ambiguous. The phase describes copy progress, not the CPU's current PC.
    """
    if (type(windows) is not tuple or type(snapshots) is not tuple
            or len(windows) != len(_SLOTS) or len(snapshots) != len(_SLOTS)):
        raise ValueError("Expected three ordered destination windows and snapshots")
    start = low = 0
    high = None
    spans = []
    for (name, address, minimum, size), window, snapshot in zip(_SLOTS, windows, snapshots):
        if type(window) is not tuple or len(window) != 3:
            raise ValueError("Malformed destination window")
        base, payload, capacity = window
        if (type(base) is not int or base != address or type(capacity) is not int or capacity != size
                or type(payload) is not bytes or not minimum <= len(payload) <= size
                or type(snapshot) is not bytes or len(snapshot) != size):
            raise ValueError("Unexpected destination or snapshot for " + name)
        length = len(payload)
        if snapshot.count(0, length) != size - length:
            raise ValueError("Modified padding in " + name)
        first, last = _bounds(payload, snapshot[:length])

        # The three loops together form one ordered sequence of stores.
        # Activity in a later slot implies all previous slots were copied.
        if first:
            low = start + first
        if last < length and high is None:
            high = start + last
        spans.append((name, start, length))
        start += length
    if high is None:
        high = start
    if high < low:
        raise ValueError("Destination bytes contradict the loader's copy order")

    phase = "before" if high == 0 else "complete" if low == start else "ambiguous"
    result = {}
    for name, offset, length in spans:
        first, last = [min(length, max(0, cut - offset)) for cut in (low, high)]
        result[name] = [first, last]
        if 0 < first and last < length:
            phase = name
    result["phase"] = phase
    return result
