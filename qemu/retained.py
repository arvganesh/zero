"""Prepare and inspect a simulated warm-reset journal without guest assistance.

Only the per-book pairs live in the 32 KiB bank. The immutable packed shelf
binds them to the selected editions, independently of anything the guest logs.
The bank is volatile and has no backing in Kindle storage.
"""
import hashlib
import struct
import zlib

from . import journal, persistence, ram_map, ram_shelf, slot_map

START = ram_map.RETAINED_START
PAIR = 2 * journal.BLOCK
SIZE = ram_map.RETAINED_SIZE
MARKER = b"ZERORAMJ1"
_PAGE = ram_shelf.PAGE
_HEADER = ram_shelf.HEADER
_BOOK_PRELUDE = 2048
_BODY = struct.Struct("<8sQ32sHBBBB")


def _bytes(data, limit):
    if not isinstance(data, (bytes, bytearray)) or not 0 < len(data) <= limit:
        raise ValueError("Expected bounded packed bytes")
    return bytes(data)


def _index(end, enabled):
    return (bytes(128 - end) + MARKER if enabled else b"").ljust(_PAGE - 1 - end, b" ")


def _extension(key, enabled):
    data = bytes(4096 - _BOOK_PRELUDE) + b"ZEROPAIR" + key + bytes(PAIR) if enabled else b""
    return data.ljust(_PAGE - 1 - _BOOK_PRELUDE, b" ")


def _layout(shelf, enabled):
    """Check the packed transport, index and journal shape before trusting any offsets."""
    slot_map._check_shelf(shelf)
    body = memoryview(shelf)[_HEADER:]
    magic, count = struct.unpack_from("<8sH", body)
    if magic != b"INKSHLF2" or not 1 <= count <= 32:
        raise ValueError("Invalid retained shelf index")
    bounds = struct.unpack_from(f"<{count + 1}H", body, 10)
    end = 12 + 3 * count
    if (bounds[0] != 1 or bounds[-1] * _PAGE != len(body)
            or any(a >= b for a, b in zip(bounds, bounds[1:]))
            or sorted(body[end-count:end]) != list(range(count))
            or body[end:_PAGE-1] != _index(end, enabled)):
        raise ValueError("Invalid retained shelf boundaries, order or marker")
    books, seen = [], {}
    for first, last in zip(bounds, bounds[1:]):
        start = first * _PAGE
        header = body[start:start+_PAGE]
        tag, chapters, clips, *counts = struct.unpack_from("<8s5H", header)
        if (tag != b"INKROOM1" or not chapters or not all(counts)
                or last - first != 1 + chapters + clips + sum(counts) + 8):
            raise ValueError("Invalid retained edition layout")
        labels = bytes(header[18:1536]).split(b"\0", 2)
        if len(labels) != 3 or not labels[0]:
            raise ValueError("Missing retained edition title or author field")
        try:
            for label in labels[:2]:
                label.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("Invalid retained edition label") from None
        # An already packed shelf lacks the original EPUB stream. Use a distinct
        # key namespace over its labels, chapters and three paginated layouts.
        # Cover strips, clip records and shelf order do not identify an edition.
        digest = hashlib.sha256(header[:10])
        digest.update(header[12:1536])
        digest.update(body[start+_PAGE:(first+1+chapters)*_PAGE])
        digest.update(body[(first+1+chapters+clips)*_PAGE:(last-8)*_PAGE])
        key = journal.key_for("ZERORAMJ1." + digest.hexdigest())
        if key == bytes(32):
            raise ValueError("Missing retained edition key")
        if key in seen:
            raise ValueError(f"Remove the duplicate edition at positions {seen[key]} and {len(books) + 1}")
        if header[_BOOK_PRELUDE:-1] != _extension(key, enabled):
            raise ValueError("Invalid retained edition key, pair or pre-existing checkpoint")
        seen[key] = len(books) + 1
        books.append((_HEADER + start, key, counts))
    return end, books


def prepare(shelf):
    """Return an immutable journal-enabled copy of a plain ram_shelf.pack result."""
    plain = _bytes(shelf, ram_shelf.CAPACITY)
    end, books = _layout(plain, False)
    data = bytearray(plain)
    data[_HEADER+end:_HEADER+_PAGE-1] = _index(end, True)
    for offset, key, _ in books:
        data[offset+_BOOK_PRELUDE:offset+_PAGE-1] = _extension(key, True)
    struct.pack_into("<I", data, 16, zlib.crc32(memoryview(data)[_HEADER:]))
    return bytes(data)


def _book(shelf, book):
    _, books = _layout(shelf, True)
    if type(book) is not int or not 0 <= book < len(books):
        raise ValueError("Invalid retained book ID")
    return books[book]


def anchor(shelf, book, page, *, size=1):
    """Read the three-layout bookmark expected for this edition and rendered page."""
    data = _bytes(shelf, ram_shelf.CAPACITY)
    start, _, counts = _book(data, book)
    if not persistence.valid([page, size, 1, 0], counts):
        raise ValueError("Invalid retained journal position")
    chapters, clips = struct.unpack_from("<2H", data, start + 8)
    offset = start + (chapters + clips + sum(counts[:size]) + page) * _PAGE
    a, b, c, chapter = struct.unpack_from("<4H", data, offset)
    if chapter >= chapters or not persistence.valid([page, size, 1, 1, a, b, c], counts):
        raise ValueError("Invalid retained page anchor")
    return a, b, c


def encode(shelf, book, generation, page, *, marks=(), size=1, opened=True, dark=False):
    """Build the expected guest block for one zero-based book and one-based page."""
    _, key, counts = _book(_bytes(shelf, ram_shelf.CAPACITY), book)
    if (type(generation) is not int or not 1 <= generation < 1 << 64
            or type(opened) is not bool or type(dark) is not bool
            or not isinstance(marks, (list, tuple)) or len(marks) > 48
            or any(not isinstance(mark, (list, tuple)) or len(mark) != 3 for mark in marks)):
        raise ValueError("Invalid retained journal snapshot")
    anchors = [p for mark in marks for p in mark]
    if not persistence.valid([page, size, int(opened), len(marks), *anchors], counts):
        raise ValueError("Invalid retained journal position")
    data = bytearray(journal.BLOCK)
    _BODY.pack_into(data, 0, journal.MAGIC, generation, key, page, size, opened, dark, len(marks))
    struct.pack_into(f"<{len(anchors)}H", data, _BODY.size, *anchors)
    data[-4:] = journal._crc(data)
    return bytes(data)


def inspect(shelf, bank):
    """Recover every edition from a frozen bank snapshot. Report valid slot generations.

    A None slot is blank or invalid. Generation zero means an empty pair or an
    interrupted first commit. Reject ambiguous pairs and writes past the last book.
    """
    raw = _bytes(bank, SIZE)
    _, books = _layout(_bytes(shelf, ram_shelf.CAPACITY), True)
    if len(raw) != SIZE or any(raw[len(books)*PAIR:]):
        raise ValueError("Wrong retained bank length or nonempty unused slots")
    result = []
    for book, (_, key, counts) in enumerate(books):
        offset = book * PAIR
        pair = [raw[offset:offset+journal.BLOCK], raw[offset+journal.BLOCK:offset+PAIR]]
        slots = [journal._generation(block, i, key, counts) for i, block in enumerate(pair)]
        generation = journal._latest(pair, key, counts)
        state = dict(slots=slots, generation=generation, page=None, size=None,
                     opened=False, dark=False, saved=0, marks=[])
        if generation:
            block = pair[slots.index(generation)]
            _, _, _, page, size, opened, dark, saved = _BODY.unpack_from(block)
            marks = list(struct.iter_unpack("<3H", block[_BODY.size:_BODY.size + 6 * saved]))
            state.update(page=page, size=size, opened=bool(opened), dark=bool(dark),
                         saved=saved, marks=marks)
        result.append(state)
    return result
