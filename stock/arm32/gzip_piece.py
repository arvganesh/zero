"""Read a single gzip member from a private, bounded PW7 split backup.

The caller supplies the expected plain size from the AO5 layout and checks
the SHA-256 of the entire plain stream. Subrange reads alone prove nothing.
"""
import zlib

from .private_file import MAX_READ


_INPUT = min(MAX_READ, 256 << 10)
_BLOCK = 1 << 20
_ERROR = "Invalid, inaccessible or changed compressed backup piece"


def _blocks(source, compressed_size, size):
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    cursor = produced = 0
    while not decoder.eof:
        data = decoder.unconsumed_tail
        if not data:
            length = min(_INPUT, compressed_size - cursor)
            if not length:
                raise ValueError  # Truncated, including a missing gzip trailer.
            data = source(cursor, length)
            if type(data) is not bytes or len(data) != length:
                raise ValueError
            cursor += length
        # max_length=0 would disable the output limit. Allow one extra byte
        # to detect expansion past the layout even when only the CRC remains.
        block = decoder.decompress(data, min(_BLOCK, size - produced + 1))
        produced += len(block)
        if produced > size or (not block and len(decoder.unconsumed_tail) == len(data)):
            raise ValueError
        if block:
            yield block
    # eof means zlib has verified both CRC32 and ISIZE. Check for extra
    # members or padding both inside the final input block and beyond it.
    if produced != size or decoder.unused_data or cursor != compressed_size:
        raise ValueError


def reader(source, size):
    """Return read(offset, length) over an open_checked compressed source.

    Replay backwards seeks from byte zero. Forward seeks discard whole
    blocks, and the final byte is withheld until the trailer is verified.
    """
    try:
        compressed_size = source.size
        if (not callable(source) or type(size) is not int or not 0 < size <= 1 << 30
                or type(compressed_size) is not int or not 0 < compressed_size <= size + (1 << 20)):
            raise ValueError
    except Exception:
        raise ValueError(_ERROR) from None

    blocks = _blocks(source, compressed_size, size)
    block = b""
    end = 0
    failed = False

    def read(offset, length):
        nonlocal blocks, block, end, failed
        if (failed or type(offset) is not int or type(length) is not int
                or offset < 0 or not 0 <= length <= MAX_READ or offset + length > size):
            raise ValueError(_ERROR)
        try:
            # Even cached bytes must not escape the original private file's
            # lifetime or its identity and permission checks.
            if source.size != compressed_size or source(0, 0) != b"":
                raise ValueError
            if not length:
                return b""
            if offset < end - len(block):
                blocks = _blocks(source, compressed_size, size)
                block = b""
                end = 0
            result = bytearray()
            stop = offset + length
            while offset < stop:
                while offset >= end:
                    block = next(blocks)
                    end += len(block)
                start = end - len(block)
                limit = min(stop, end)
                result.extend(block[offset - start:limit - start])
                offset = limit
            if stop == size and next(blocks, None) is not None:
                raise ValueError
            return bytes(result)
        except Exception:
            failed = True
            raise ValueError(_ERROR) from None

    read.size = size
    return read
