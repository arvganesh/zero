"""Load validated cold-reader progress in the read-only shelf pages.

Use the same two record slots as the reader's embedded journal format. Keep
the original shelf digest and validate it again after removing the records.
"""
import struct

from . import cold_store as store, journal, ram_shelf, retained, slot_map

MARKER = b"ZEROVIEW1"
PAIRS_AT = 4096 + len(b"ZEROPAIR") + 32


def pack(shelf, image):
    """Keep only valid records. Never send a torn or foreign peer to the reader."""
    if not isinstance(image, (bytes, bytearray)) or len(image) != store.SIZE:
        raise ValueError("Expected a complete snapshot image")
    image = bytes(image)
    states = store.inspect(shelf, image)
    original = store.as_retained(shelf)
    _, books = retained._layout(original, True)
    frozen = bytearray(shelf)
    frozen[store._MARK] = MARKER
    for i, ((offset, _, _), state) in enumerate(zip(books, states, strict=True)):
        for slot, generation in enumerate(state["slots"]):
            if generation is None:
                continue
            start = store.HEADER + i * retained.PAIR + slot * journal.BLOCK
            dest = offset + PAIRS_AT + slot * journal.BLOCK
            frozen[dest:dest+journal.BLOCK] = image[start:start+journal.BLOCK]
    result = store._sealed(frozen)
    if inspect(result) != states:
        raise ValueError("Progress changed during snapshot preparation")
    return result


def inspect(shelf):
    """Reconstruct the source shelf, then check its binding, layout and every pair."""
    if not isinstance(shelf, (bytes, bytearray)) or len(shelf) > ram_shelf.CAPACITY:
        raise ValueError("Expected bounded snapshot bytes")
    shelf = bytes(shelf)
    slot_map._check_shelf(shelf)
    if shelf[store._MARK] != MARKER:
        raise ValueError("Missing read-only snapshot marker")
    count, = struct.unpack_from("<H", shelf, ram_shelf.HEADER + 8)
    if not 1 <= count <= 32:
        raise ValueError("Unexpected snapshot book count")
    starts = struct.unpack_from(f"<{count}H", shelf, ram_shelf.HEADER + 10)
    original = bytearray(shelf)
    original[store._MARK] = store.MARKER
    bank = bytearray(retained.SIZE)
    previous = 0
    for i, record in enumerate(starts):
        start = ram_shelf.HEADER + record * ram_shelf.PAGE + PAIRS_AT
        if record <= previous or start + retained.PAIR > len(original):
            raise ValueError("Invalid snapshot record offset")
        previous = record
        bank[i*retained.PAIR:(i+1)*retained.PAIR] = original[start:start+retained.PAIR]
        original[start:start+retained.PAIR] = bytes(retained.PAIR)
    # as_retained checks the complete geometry and keys before decoding any state.
    raw = store.as_retained(store._sealed(original))
    states = retained.inspect(raw, bank)
    for i, state in enumerate(states):
        for slot, generation in enumerate(state["slots"]):
            pos = i * retained.PAIR + slot * journal.BLOCK
            if generation is None and any(bank[pos:pos+journal.BLOCK]):
                raise ValueError("Unexpected invalid pair in read-only snapshot")
    return states
