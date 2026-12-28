"""Host-only journal protocol, interruption and private file tests."""
from contextlib import contextmanager, redirect_stderr
import errno
import hashlib
import io
import mmap
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu import battery, journal, persistence


BLANK = bytes(512)
COUNTS = (3, 4, 5)


def volume(counts=COUNTS):
    header = b"INKROOM1" + struct.pack("<5H", 0, 0, *counts) + b"Example\0Author\0"
    return [(0, header)] + [(0, bytes([i])) for i in range(sum(counts))]


def seal(body):
    return body + struct.pack("<I", zlib.crc32(body))


def block(key, generation, page=4, saved=1):
    body = struct.pack("<8sQ32sHBBBB", b"ZEROJNL1", generation, key, page, 1, 1, 0, saved)
    body += struct.pack("<3H", *COUNTS) * saved
    return seal(body.ljust(508, b"\0"))


def frame(data, index=0):
    return f"ZEROJNL1 {index} {data.hex()}\n".encode("ascii")


def request(data, sequence=1, index=0):
    return f"ZEROJNL2 {sequence} {index} {data.hex()}\n".encode("ascii")


def ack(page):
    return struct.unpack_from("<I", page, 16)[0]


class Journal(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.directory = self.root / "private" / "journal"
        self.book = self.root / "sample.epub"
        self.book.write_bytes(b"sample")
        digest, _ = persistence.edition(self.book, volume())
        self.edition = digest + ".0"
        self.key = hashlib.sha256(self.edition.encode("ascii")).digest()
        self.a, self.b = [self.directory / f"{self.key.hex()}.{slot}.jnl" for slot in range(2)]
        self.one, self.two, self.three = [block(self.key, i) for i in range(1, 4)]

    @contextmanager
    def confirmed(self, case="", *, books=1):
        args = battery.loader()
        with journal.profile(self.directory / case, confirmed=True) as state:
            for _ in range(books):
                state.attach_book(self.book, volume())
            with (state.confirmations(args, self.root),
                  (self.root / "ram").open("r+b") as ram,
                  mmap.mmap(ram.fileno(), 4096, offset=battery.OFFSET) as page):
                yield state, args, page
        self.assertFalse((self.root / "ram").exists())

    def test_confirmed_word_after_sync_and_readback(self):
        synced, readback = [], []
        sync, pread = journal._sync, os.pread
        with self.confirmed(books=2) as (state, args, page):
            self.assertTrue(state.confirmed)
            self.assertEqual(state.attach_shelf(b"S"), b"S".ljust(128, b"\0") + b"ZEROACK01")
            info = (self.root / "ram").stat()
            self.assertEqual(info.st_size, 1 << 30)
            self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
            self.assertEqual(args[-2:], ["-machine", "memory-backend=memory"])
            self.assertTrue(args[-3].startswith("memory-backend-file,id=memory,size=1G,mem-path="))
            self.assertTrue(args[-3].endswith("/ram,share=on"))
            self.assertEqual(battery.ADDRESS + journal.ACK_OFFSET, 0x40400010)
            self.assertEqual(ack(page), 0)
            page[:16] = b"x" * 16
            page[20:24] = b"tail"

            def watched_sync(fd):
                self.assertEqual(ack(page), 0)
                sync(fd)
                synced.append(fd)

            def watched_read(fd, length, offset):
                result = pread(fd, length, offset)
                self.assertEqual(ack(page), 0)
                if synced:
                    readback.append((fd, result))
                return result

            with (patch.object(journal, "_sync", watched_sync), patch.object(os, "pread", watched_read),
                  patch.object(sys, "platform", "darwin"), patch.object(battery, "sample", return_value=0),
                  battery.monitor(args, self.root)):
                self.assertFalse((self.root / "gauge-ram").exists())
                self.assertEqual(args.count("-object"), 1)
                self.assertTrue(state.consume(request(self.one)))
            self.assertEqual(len(synced), 1)
            self.assertEqual(readback, [(synced[0], self.one)])
            self.assertEqual(page[:24], b"x" * 16 + b"\x01\0\0\0tail")
            self.assertEqual((self.a.read_bytes(), self.b.read_bytes()), (self.one, BLANK))
            # Guest clears the word. Sequence is global, generation per book.
            page[16:20] = bytes(4)
            other_key = journal.key_for(state.ids[1])
            self.assertTrue(state.consume(request(block(other_key, 1), 2, 1)))
            self.assertEqual(ack(page), 2)
            page[16:20] = bytes(4)
            self.assertTrue(state.consume(request(self.two, 3)))
            self.assertEqual(ack(page), 3)
            self.assertEqual(state.sequence, 3)
            self.assertFalse(state.failed)
            self.assertEqual(self.b.read_bytes(), self.two)

    def test_confirmation_setup_and_mode_isolation(self):
        args = ["-machine", "amaro32"]
        with journal.profile(self.directory) as state, state.confirmations(args, self.root):
            self.assertFalse(state.confirmed)
            self.assertEqual(args, ["-machine", "amaro32"])
            self.assertFalse((self.root / "ram").exists())
            with self.assertRaises(ValueError):
                state.consume(request(self.one))
        with journal.profile(self.directory, confirmed=True) as state:
            state.attach_book(self.book, volume())
            with self.assertRaises(ValueError):
                state.consume(request(self.one))
            for collision in (["memory-backend=memory"], ["-mem-path", "other"],
                              ["-object", "memory-backend-file,id=other"]):
                with self.assertRaises(ValueError), state.confirmations(collision, self.root):
                    self.fail("conflicting RAM backend")
            existing = self.root / "ram"
            existing.write_bytes(b"existing")
            with self.assertRaises(FileExistsError), state.confirmations(args, self.root):
                self.fail("existing RAM file")
            self.assertEqual(existing.read_bytes(), b"existing")
            existing.unlink()
            existing.symlink_to(self.book)
            with self.assertRaises(OSError), state.confirmations(args, self.root):
                self.fail("symlink")
            self.assertEqual(self.book.read_bytes(), b"sample")
            existing.unlink()
            with self.assertRaises(RuntimeError), state.confirmations(args, self.root):
                raise RuntimeError("guest stopped")
            self.assertFalse(existing.exists())

    def test_reject_bad_sequence_frame_generation_and_uncleared_word(self):
        with self.confirmed() as (state, _, page):
            self.assertFalse(state.consume(b"PASS guest\n"))
            bad = [request(self.one, n) for n in (0, "01", "+1", -1, 2, 1 << 31, 10**50)]
            bad.extend([request(self.one, 1, "00"), request(self.one, 1, 1),
                        request(self.one)[:-1], request(self.one).upper(), frame(self.one),
                        request(self.two), request(self.one[:-1]), request(block(bytes(32), 1))])
            for line in bad:
                with self.assertRaises(ValueError):
                    state.consume(line)
                self.assertEqual(ack(page), 0)
            self.assertEqual(self.a.read_bytes() + self.b.read_bytes(), BLANK * 2)
            state.consume(request(self.one))
            with self.assertRaises(ValueError):
                state.consume(request(self.two, 2))
            self.assertEqual(ack(page), 1)
            page[16:20] = bytes(4)
            for msg in [request(self.two, 1), request(self.one, 2), request(self.two, 3)]:
                with self.assertRaises(ValueError):
                    state.consume(msg)
            self.assertEqual(ack(page), 0)
            self.assertEqual(self.b.read_bytes(), BLANK)
            state.sequence = (1 << 31) - 2
            self.assertTrue(state.consume(request(self.two, (1 << 31) - 1)))
            self.assertEqual(ack(page), 0x7fffffff)
            page[16:20] = bytes(4)
            with self.assertRaises(ValueError):
                state.consume(request(self.three, 1 << 31))
            self.assertEqual(ack(page), 0)

    def test_storage_failure_ack_is_redacted_and_terminal(self):
        for issue in ("short", "sync", "readback", "removed", "changed", "replaced", "truncated"):
            with self.subTest(issue=issue), self.confirmed(issue) as (state, _, page):
                a, b = self.a.parent / issue / self.a.name, self.b.parent / issue / self.b.name
                state.consume(request(self.one))
                page[16:20] = bytes(4)
                error = io.StringIO()
                if issue == "removed":
                    b.unlink()
                elif issue == "changed":
                    b.write_bytes(self.three)
                elif issue == "replaced":
                    b.rename(b.with_suffix(".previous"))
                    b.write_bytes(BLANK)
                    b.chmod(0o600)
                elif issue == "truncated":
                    b.write_bytes(b"")
                failing = patch.object(os, "pwrite", side_effect=AssertionError("unexpected write"))
                if issue == "short":
                    failing = patch.object(os, "pwrite", return_value=15)
                elif issue == "sync":
                    failing = patch.object(journal, "_sync", side_effect=OSError("private details"))
                elif issue == "readback":
                    failing = patch.object(os, "pread", side_effect=[self.one, BLANK, BLANK])
                with failing, redirect_stderr(error):
                    self.assertTrue(state.consume(request(self.two, 2)))
                self.assertEqual(ack(page), 0x80000002)
                self.assertTrue(state.failed)
                self.assertIn("without saving", error.getvalue())
                for text in ("private details", self.key.hex(), str(self.directory)):
                    self.assertNotIn(text, error.getvalue())
                self.assertEqual(a.read_bytes(), self.one)
                self.assertFalse(state.consume(b"ROOM Read page=3\n"))
                page[16:20] = bytes(4)
                with patch.object(os, "pwrite", side_effect=AssertionError("retried save")):
                    with self.assertRaises(ValueError):
                        state.consume(request(self.two, 3))
                    with self.assertRaises(ValueError):
                        state.attach_book(self.book, volume())
                self.assertEqual(ack(page), 0)

    def test_cli_incompatible_profiles(self):
        for opts in ([], ["--ram-shelf", "--ko"], ["--ram-shelf", "--no-state"],
                     ["--ram-shelf", "--state-dir", str(self.root / "db")]):
            result = subprocess.run([sys.executable, "amaro.py", "reader", "--journal-dir",
                                     str(self.directory), *opts],
                                    cwd=Path(__file__).resolve().parents[1], timeout=10, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(self.directory.exists())
            self.assertFalse((self.root / "db").exists())

    def test_private_attach_identity_and_wire_layout(self):
        with journal.profile(self.directory) as state:
            records = volume()
            header = records[0][1]
            state.attach_book(self.book, records)
            self.assertEqual(records[0], (0, header.ljust(4096, b"\0") +
                                          b"ZEROPAIR" + self.key + BLANK * 2))
            self.assertEqual(state.attach_shelf(b"INKSHLF2"),
                             b"INKSHLF2".ljust(128, b"\0") + b"ZEROPAIRS")
            state.attach_book(self.book, volume())
            self.assertEqual(state.ids, [self.edition, self.edition[:-1] + "1"])
            with self.assertRaises(ValueError):
                state.consume(frame(self.one, 1))
            state.consume(frame(self.one))
            with self.assertRaises(ValueError):
                state.attach_book(self.book, volume((0, 1, 2)))
            with self.assertRaises(ValueError):
                state.attach_book(self.book, [(0, bytes(4097))])
            with self.assertRaises(ValueError):
                state.attach_shelf(bytes(129))
        self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o700)
        self.assertEqual(len(list(self.directory.iterdir())), 4)
        for path in self.directory.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(path.read_bytes(), self.one if path == self.a else BLANK)
        renamed = self.book.rename(self.root / "renamed.epub")
        with journal.profile(self.directory) as state:
            state.attach_book(renamed, volume((2, 4, 5)))
            self.assertNotEqual(state.ids[0], self.edition)
            records = volume()
            state.attach_book(renamed, records)
            self.assertEqual(records[0][1][-1024:], self.one + BLANK)
            state.consume(frame(self.two, 1))
            self.assertEqual(self.b.read_bytes(), self.two)

    def test_serial_validation_before_write(self):
        with journal.profile(self.directory) as state:
            state.attach_book(self.book, volume())
            self.assertFalse(state.consume(b"PASS guest\n"))
            self.assertTrue(state.consume(frame(self.one)[:-1]))
            for line in (frame(self.one).upper(), frame(self.one)[:-3] + b"\n",
                         frame(self.one, -1), frame(self.one, 1), frame(self.one) + b"\n",
                         frame(block(self.key, 0)), frame(self.two), frame(self.three),
                         frame(block(bytes(32), 1)), frame(self.one[:-4] + bytes(4))):
                with self.assertRaises(ValueError):
                    state.consume(line)
            # Keep the checksum correct while independently violating each field.
            for offset, value in ((0, 0), (48, 0), (48, 5), (50, 3), (51, 2), (52, 2),
                                  (53, 49), (54, 4), (56, 5), (58, 6), (60, 1), (507, 1)):
                body = bytearray(self.one[:508])
                body[offset] = value
                with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                    state.consume(frame(seal(body)))
            self.assertEqual(self.a.read_bytes() + self.b.read_bytes(), BLANK * 2)
            full = block(self.key, 1, saved=48)
            self.assertTrue(state.consume(frame(full)))
            with self.assertRaises(ValueError):
                state.consume(frame(self.one))
            state.consume(frame(self.two))
            self.assertEqual(self.a.read_bytes() + self.b.read_bytes(), full + self.two)
            state.consume(frame(self.three))
            self.assertEqual(self.a.read_bytes() + self.b.read_bytes(), self.three + self.two)

    def test_torn_first_and_later_saves(self):
        for cut in range(512):
            partial = self.one[:cut].ljust(512, b"\0")
            if partial != self.one:
                self.assertEqual(journal._latest([partial, BLANK], self.key, COUNTS), 0)
        with journal.profile(self.directory) as state:
            state.attach_book(self.book, volume())
            self.a.write_bytes(self.one[:32])
            with self.assertRaises(ValueError):
                state.consume(frame(self.one))  # Slot changed after guest launch.
        with journal.profile(self.directory) as state:
            records = volume()
            state.attach_book(self.book, records)
            self.assertEqual(records[0][1][-1024:], self.one[:32].ljust(512, b"\0") + BLANK)
            state.consume(frame(self.one))
            state.consume(frame(self.two))
            state.consume(frame(self.three))
        self.a.write_bytes(self.three[:128])
        with journal.profile(self.directory) as state:
            state.attach_book(self.book, volume())
            state.consume(frame(self.three))
            self.assertEqual(self.a.read_bytes() + self.b.read_bytes(), self.three + self.two)

    def test_inconsistent_pairs_reach_guest_but_block_writes(self):
        with journal.profile(self.directory) as state:
            state.attach_book(self.book, volume())
        impossible = self.one[:52] + b"\x02" + bytes(459)
        for left, right in ((self.one, block(self.key, 4)), (self.two, self.one),
                            (self.three[:32], BLANK), (BLANK, self.two[:32]),
                            (impossible, BLANK), (block(self.key, 1, page=0), BLANK),
                            (block(bytes(32), 1), BLANK), (b"broken", b"both")):
            self.a.write_bytes(left)
            self.b.write_bytes(right)
            with journal.profile(self.directory) as state:
                records = volume()
                state.attach_book(self.book, records)
                self.assertEqual(records[0][1][-1024:], left.ljust(512, b"\0") +
                                 right.ljust(512, b"\0"))
                for bad in (self.one, self.two, block(self.key, 5)):
                    with self.assertRaises(ValueError):
                        state.consume(frame(bad))
            self.assertEqual((self.a.read_bytes(), self.b.read_bytes()), (left, right))

    def test_write_or_sync_failure_preserves_previous_slot(self):
        write = os.pwrite

        def torn(fd, data, offset):
            return write(fd, data[:40], offset)

        with journal.profile(self.directory) as state:
            state.attach_book(self.book, volume())
            state.consume(frame(self.one))
            with patch.object(os, "pwrite", torn), self.assertRaises(OSError):
                state.consume(frame(self.two))
            self.assertEqual(self.a.read_bytes(), self.one)
        with journal.profile(self.directory) as state:
            state.attach_book(self.book, volume())
            with patch.object(os, "fsync", side_effect=OSError), self.assertRaises(OSError):
                state.consume(frame(self.two))
            self.assertEqual(self.a.read_bytes(), self.one)

    def test_full_profile_keeps_existing_books_and_denies_writes_across_shelf(self):
        with self.confirmed(books=2) as (state, _, page):
            other = journal.key_for(state.ids[1])
            state.consume(request(self.one))
            page[16:20] = bytes(4)
            state.consume(request(block(other, 1), 2, 1))
        self.b.unlink()
        original = {p: p.read_bytes() for p in self.directory.iterdir()}
        open_fd = os.open
        for code in journal.CAPACITY_ERRORS:
            calls, output = [], io.StringIO()

            def limited(name, flags, *args, **kwargs):
                if flags & os.O_CREAT and str(name).endswith(".jnl"):
                    calls.append(name)
                    raise OSError(code, str(self.book))
                return open_fd(name, flags, *args, **kwargs)

            with (self.subTest(code=code), redirect_stderr(output),
                  patch.object(os, "open", limited), journal.profile(self.directory, confirmed=True) as state):
                for expected in (self.one, block(other, 1), BLANK):
                    records = volume()
                    state.attach_book(self.book, records)
                    self.assertEqual(records[0][1][-1024:], expected + BLANK)
                self.assertTrue(state.storage_full)
                self.assertEqual(calls, [self.b.name])
                with (state.confirmations(battery.loader(), self.root),
                      patch.object(os, "pwrite", side_effect=AssertionError("unexpected write"))):
                    with self.assertRaises(ValueError):
                        state.consume(request(self.three))
                    self.assertEqual(state._ack[0], 0)
                    self.assertTrue(state.consume(request(block(other, 2), index=1)))
                    self.assertEqual(state._ack[0], journal.FAILED | 1)
                    self.assertTrue(state.failed)
                    with self.assertRaises(ValueError):
                        state.consume(request(self.two, 2))
                self.assertEqual(output.getvalue().strip(), journal.FULL_WARNING)
                self.assertEqual({p: p.read_bytes() for p in self.directory.iterdir()}, original)
        with self.confirmed() as (state, _, page):
            self.assertTrue(state.consume(request(self.two)))
            self.assertEqual(ack(page), 1)
            self.assertEqual((self.a.read_bytes(), self.b.read_bytes()), (self.one, self.two))

    def test_full_during_setup_only_recovers_capacity_errors_on_confirmed_profiles(self):
        for stage in ("truncate", "sync", "directory"):
            with self.subTest(stage=stage), journal.profile(self.directory / stage, confirmed=True) as state:
                err = OSError(errno.ENOSPC, "test")
                sync = os.fsync

                def flush(fd):
                    if fd == state.directory:
                        raise err
                    sync(fd)

                failure = {"truncate": patch.object(os, "ftruncate", side_effect=err),
                           "sync": patch.object(journal, "_sync", side_effect=err),
                           "directory": patch.object(os, "fsync", side_effect=flush)}[stage]
                records = volume()
                with failure, redirect_stderr(io.StringIO()):
                    state.attach_book(self.book, records)
                self.assertTrue(state.storage_full)
                self.assertEqual(records[0][1][-1024:], BLANK * 2)
        for confirm, code in ((False, errno.ENOSPC), (True, errno.EIO), (True, errno.EACCES)):
            with (journal.profile(self.directory / str(code), confirmed=confirm) as state,
                  patch.object(os, "ftruncate", side_effect=OSError(code, "test")),
                  self.assertRaises(OSError)):
                state.attach_book(self.book, volume())

    def test_recovery_never_treats_a_link_or_unreadable_record_as_missing(self):
        with journal.profile(self.directory, confirmed=True) as state:
            self.b.symlink_to(self.book)
            with (patch.object(os, "ftruncate", side_effect=OSError(errno.ENOSPC, "test")),
                  redirect_stderr(io.StringIO()), self.assertRaises(ValueError)):
                state.attach_book(self.book, volume())
            self.assertTrue(state.storage_full)
            self.assertEqual(self.book.read_bytes(), b"sample")
            self.b.unlink()
            with patch.object(os, "pread", side_effect=OSError(errno.EIO, "test")), self.assertRaises(OSError):
                state.attach_book(self.book, volume())
            self.assertFalse(state.ids)

    def test_repeated_first_save_discards_old_marks_and_partial_checksum(self):
        write = os.pwrite
        new = block(self.key, 1, page=1, saved=0)
        for n, retry in ((64, 54), (510, 64)):
            with self.subTest(first=n), self.confirmed(str(n)) as (state, _, page):
                with (patch.object(os, "pwrite", lambda fd, data, off: write(fd, data[:n], off)),
                      redirect_stderr(io.StringIO())):
                    state.consume(request(self.one))
                self.assertEqual(ack(page), journal.FAILED | 1)
            with self.confirmed(str(n)) as (state, _, page):
                with (patch.object(os, "pwrite", lambda fd, data, off: write(fd, data[:retry], off)),
                      redirect_stderr(io.StringIO())):
                    state.consume(request(new))
                self.assertEqual(ack(page), journal.FAILED | 1)
                self.assertEqual((self.directory / str(n) / self.a.name).read_bytes(), new[:retry].ljust(512, b"\0"))
            with self.confirmed(str(n)) as (state, _, page):
                state.consume(request(new))
                self.assertEqual(ack(page), 1)

    def test_predecessor_sync_and_readback_before_rotation(self):
        with self.confirmed() as (state, _, page):
            state.consume(request(self.one))
            page[16:20] = bytes(4)
            state.consume(request(self.two, 2))
        for issue in ("sync", "readback"):
            with self.subTest(issue=issue), self.confirmed() as (state, _, page):
                failure = (patch.object(os, "fsync", side_effect=OSError(errno.ENOSPC, "full"))
                           if issue == "sync" else
                           patch.object(os, "pread", side_effect=[self.one, self.two, BLANK]))
                with (failure, redirect_stderr(io.StringIO()),
                      patch.object(os, "pwrite", side_effect=AssertionError("overwrote a prior copy"))):
                    state.consume(request(self.three))
                self.assertEqual(ack(page), journal.FAILED | 1)
                self.assertEqual((self.a.read_bytes(), self.b.read_bytes()), (self.one, self.two))
                self.assertEqual(state.storage_full, issue == "sync")

    def test_directory_lock_and_private_files(self):
        with journal.profile(self.directory) as state:
            with self.assertRaises(ValueError), journal.profile(self.directory):
                self.fail("second writer")
            state.attach_book(self.book, volume())
        with self.assertRaises(ValueError):
            state.consume(frame(self.one))
        self.a.chmod(0o644)
        with self.assertRaises(ValueError), journal.profile(self.directory) as state:
            state.attach_book(self.book, volume())
        self.a.chmod(0o600)
        self.a.write_bytes(bytes(513))
        with self.assertRaises(ValueError), journal.profile(self.directory) as state:
            state.attach_book(self.book, volume())
        self.a.unlink()
        for make in (lambda: self.a.symlink_to(self.book),
                     lambda: os.link(self.book, self.a), lambda: os.mkfifo(self.a)):
            make()
            with self.assertRaises(ValueError), journal.profile(self.directory) as state:
                state.attach_book(self.book, volume())
            self.a.unlink()
        self.assertEqual(self.book.read_bytes(), b"sample")
        link = self.root / "alias"
        link.symlink_to(self.directory)
        self.directory.chmod(0o755)
        for folder in (self.directory, link, link / "nested", "https://invalid",
                       "/Volumes/unavailable/books", "/dev/never-open"):
            with self.subTest(folder=folder), self.assertRaises(ValueError), journal.profile(folder):
                self.fail("unsafe journal folder")


if __name__ == "__main__":
    unittest.main()
