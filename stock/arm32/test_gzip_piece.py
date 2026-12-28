"""Generated local data only. No captured images or firmware needed."""
import gzip
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch
import zlib

from . import gzip_piece as piece, private_file


def source(data):
    def read(offset, length):
        if not 0 <= length <= private_file.MAX_READ or not 0 <= offset <= len(data) - length:
            raise AssertionError("source read outside bounds")
        return data[offset:offset + length]

    read.size = len(data)
    return read


class GzipPiece(unittest.TestCase):
    def test_small_and_reordered(self):
        with patch.object(piece, "_INPUT", 7), patch.object(piece, "_BLOCK", 11):
            for plain in (b"a", b"busy" * 10, bytes(range(256)) * 3, bytes(121)):
                with self.subTest(size=len(plain)):
                    read = piece.reader(source(gzip.compress(plain)), len(plain))
                    self.assertEqual(read.size, len(plain))
                    for offset in (len(plain) - 1, 0, len(plain) // 2, len(plain), 0):
                        self.assertEqual(read(offset, len(plain) - offset), plain[offset:])
                    self.assertEqual(b"".join(read(i, 1) for i in range(read.size)), plain)

    def test_incompressible_and_long_runs(self):
        for data in (random.Random(17).randbytes((2 << 20) + 99), bytes(private_file.MAX_READ + 5)):
            read = piece.reader(source(gzip.compress(data, compresslevel=1)), len(data))
            self.assertEqual(read(len(data) - 3, 3), data[-3:])
            width = min(private_file.MAX_READ, len(data))
            self.assertEqual(read(0, width), data[:width])
            self.assertEqual(read(width, len(data) - width), data[width:])

    def test_reject_bad_streams_on_final_byte(self):
        plain = b"synthetic" * 64
        raw = gzip.compress(plain)
        candidates = [raw[:i] for i in range(1, len(raw))]
        candidates += [raw + b"\x00", raw + b"junk", raw + raw, raw + gzip.compress(b""),
                       zlib.compress(plain), b"garbage", gzip.compress(plain[:-1]),
                       gzip.compress(plain + b"!"), gzip.compress(bytes(2 << 20))]
        for i in (-8, -4):
            bad = bytearray(raw)
            bad[i] ^= 1
            candidates.append(bytes(bad))
        for i, data in enumerate(candidates):
            with self.subTest(index=i), self.assertRaises(ValueError):
                piece.reader(source(data), len(plain))(len(plain) - 1, 1)
        # A second member may start in an input buffer we have never read.
        with patch.object(piece, "_INPUT", len(raw)), self.assertRaises(ValueError):
            piece.reader(source(raw + raw), len(plain))(0, len(plain))

    def test_bad_bounds_never_read(self):
        calls = []

        def no_read(*args):
            calls.append(args)
            return b""

        for n in (0, -1, True, 1.0, None, (1 << 30) + 1):
            no_read.size = 1
            with self.assertRaises(ValueError):
                piece.reader(no_read, n)
        for n in (0, -1, True, 1.0, None, (1 << 20) + 2):
            no_read.size = n
            with self.assertRaises(ValueError):
                piece.reader(no_read, 1)
        no_read.size = 1
        read = piece.reader(no_read, 1 << 30)
        for args in ((True, 1), (0, False), (0.0, 1), (0, -1), (-1, 0),
                     (1 << 30, 1), ((1 << 30) + 1, 0), (0, private_file.MAX_READ + 1)):
            with self.assertRaises(ValueError):
                read(*args)
        self.assertEqual(calls, [])

    def test_short_source_and_redacted_failure(self):
        def error(offset, length):
            if length:
                raise OSError("private fixture path")
            return b""

        error.size = 4
        for wrong in (error, source(b"a")):
            wrong.size = 4
            read = piece.reader(wrong, 10)
            for _ in range(2):
                with self.assertRaises(ValueError) as caught:
                    read(0, 10)
                self.assertNotIn("private fixture path", str(caught.exception))

    def test_lifetime_and_mutation_even_with_cached_output(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "piece.gz"
            path.write_bytes(gzip.compress(bytes(100)))
            os.chmod(path, 0o600)
            with private_file.open_checked(path) as raw:
                read = piece.reader(raw, 100)
                self.assertEqual(read(0, 1), b"\x00")
            with self.assertRaises(ValueError):
                read(1, 1)
            with self.assertRaises(ValueError), private_file.open_checked(path) as raw:
                read = piece.reader(raw, 100)
                self.assertEqual(read(0, 1), b"\x00")
                path.chmod(0o644)
                with self.assertRaises(ValueError):
                    read(1, 1)


if __name__ == "__main__":
    unittest.main()
