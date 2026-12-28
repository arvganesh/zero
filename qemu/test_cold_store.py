"""Offline shelf binding, failure recovery and private image tests."""
import errno
import fcntl
import hashlib
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu import cold_store as store, light_profile, retained
from qemu.test_retained import INDEX, HEADER, change, pack, volume


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plain = pack(volume(), volume(b"Two"))
        cls.shelf, cls.image = store.prepare(cls.plain)
        cls.original = retained.prepare(cls.plain)
        cls.one = retained.encode(cls.original, 0, 1, 1)
        cls.two = retained.encode(cls.original, 0, 2, 2)
        cls.three = retained.encode(cls.original, 0, 3, 2, marks=[(2, 2, 2)])

    def saved(self, data):
        return self.image[:512] + data.ljust(32768, b"\0")


class Binding(Fixture):
    def test_layout(self):
        digest = hashlib.sha256(self.original).digest()
        self.assertEqual(self.plain, pack(volume(), volume(b"Two")))
        self.assertEqual(store.as_retained(self.shelf), self.original)
        self.assertEqual(self.shelf[INDEX+128:INDEX+137], b"ZERONVM01")
        self.assertEqual(self.shelf[INDEX+144:INDEX+176], digest)
        self.assertEqual(self.shelf[16:20], struct.pack("<I", zlib.crc32(self.shelf[INDEX:])))
        self.assertEqual(self.image, b"ZERONVM1" + digest + bytes(472 + 32768))
        self.assertEqual(store.SIZE, 65 * 512)
        self.assertEqual([row["generation"] for row in store.inspect(self.shelf, self.image)], [0, 0])

    def test_malformed_or_unbound(self):
        for raw in (b"", None, self.shelf[:-1], self.original, self.plain, self.shelf + b"\0",
                    self.shelf[:16] + bytes(4) + self.shelf[20:],
                    change(self.shelf, INDEX + 128, b"ZEROPAIRS"),
                    change(self.shelf, INDEX + 144, bytes(32)),
                    change(self.shelf, INDEX + 175, bytes([1 ^ self.shelf[INDEX + 175]])), change(self.shelf, HEADER + 18, b"Q")):
            with self.assertRaises(ValueError):
                store.as_retained(raw)
        # Even a recomputed ID and CRC cannot make a malformed book header valid.
        original = change(self.original, HEADER + 4104, bytes(32))
        bad = change(self.shelf, HEADER + 4104, bytes(32))
        with self.assertRaises(ValueError):
            store.as_retained(change(bad, INDEX + 144, hashlib.sha256(original).digest()))
        for raw in (None, b"", bytes(33280), self.image[:-1], self.image + b"x",
                    b"x" + self.image[1:], self.image[:511] + b"x" + self.image[512:],
                    self.image[:-1] + b"x", self.saved(self.one + self.two + self.one)):
            with self.assertRaises(ValueError):
                store.inspect(self.shelf, raw)
        with self.assertRaises(ValueError):
            store.prepare(pack(volume(), volume()))

    def test_exact_shelf_identity(self):
        for other in (pack(volume(b"Two"), volume()), pack(volume(clips=1), volume(b"Two")),
                      change(self.plain, len(self.plain)-1000, b"X")):
            new_shelf, image = store.prepare(other)
            self.assertNotEqual(image, self.image)
            with self.assertRaises(ValueError):
                store.inspect(new_shelf, self.image)
            with self.assertRaises(ValueError):
                store.inspect(self.shelf, image)

    def test_interrupted_generation(self):
        for pair, expected in ((self.one[:64], 0), (self.one + self.two[:64], 1),
                               (self.three[:64] + self.one[64:] + self.two, 2),
                               (self.three + self.two, 3)):
            a, b = store.inspect(self.shelf, self.saved(pair))
            self.assertEqual(a["generation"], expected)
            self.assertEqual(a["saved"], int(expected == 3))
            self.assertEqual(b["generation"], 0)
        with self.assertRaises(ValueError):
            store.inspect(self.shelf, self.saved(self.three[:64]))


class Snapshot(Fixture):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.directory = self.root / "original"
        self.directory.mkdir(mode=0o700)
        self.path = self.directory / store.NAME
        self.initial = self.saved(self.three + self.two)
        self.path.write_bytes(self.initial)
        self.path.chmod(0o600)

    def read(self):
        return store.snapshot(self.directory, self.shelf)

    def test_no_creation_for_missing_directory_or_image(self):
        self.path.unlink()
        for path in (self.directory, self.root / "absent" / "missing"):
            with self.assertRaises(FileNotFoundError), store.snapshot(path, self.shelf):
                self.fail("Opened missing profile")
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertFalse((self.root / "absent").exists())

    def test_read_only_even_when_sync_is_unavailable(self):
        open_fd = os.open

        def read_only(name, flags, *args, **kwargs):
            self.assertEqual(flags & (os.O_CREAT | os.O_TRUNC | os.O_ACCMODE), os.O_RDONLY)
            return open_fd(name, flags, *args, **kwargs)

        for setting in (None, light_profile.DEFAULT - 1):
            if setting is not None:
                light_profile.save(self.directory, setting)
            before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.directory.iterdir()}
            with (patch.object(os, "open", side_effect=read_only),
                  patch.object(os, "pwrite", side_effect=AssertionError("snapshot wrote")),
                  patch.object(os, "fsync", side_effect=OSError(errno.ENOSPC, "full")),
                  patch.object(os, "mkdir", side_effect=AssertionError("snapshot created a directory")),
                  self.read() as (image, word)):
                self.assertIsInstance(image, bytes)
                self.assertEqual(image, self.initial)
                self.assertEqual(word, light_profile.DEFAULT if setting is None else setting)
            self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.directory.iterdir()}, before)

    def test_owner_read_only_modes_do_not_require_chmod(self):
        light_profile.save(self.directory, light_profile.DEFAULT - 1)
        light = self.directory / light_profile.NAME
        for path in (self.path, light):
            path.chmod(0o400)
        self.directory.chmod(0o500)
        try:
            with self.read() as (data, word):
                self.assertEqual(data, self.initial)
                self.assertEqual(word, light_profile.DEFAULT - 1)
            with self.assertRaises(ValueError), store.open_store(self.directory, self.shelf):
                self.fail("Writable launcher opened protected inputs")
            self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o500)
            for path in (self.path, light):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o400)
        finally:
            self.directory.chmod(0o700)

    def test_invalid_image_or_light_never_exposed(self):
        other, _ = store.prepare(pack(volume(b"Two"), volume()))
        with self.assertRaises(ValueError), store.snapshot(self.directory, other):
            self.fail("Opened another shelf")
        for raw in (self.saved(b"broken"), self.initial[:-1], self.initial[:-1] + b"x"):
            self.path.write_bytes(raw)
            with self.assertRaises(ValueError), self.read():
                self.fail("Opened malformed image")
        self.path.write_bytes(self.initial)
        light = self.directory / light_profile.NAME
        light.write_bytes(bytes(16))
        light.chmod(0o600)
        with self.assertRaises(ValueError), self.read():
            self.fail("Opened malformed light preferences")

    def test_inherits_private_path_and_single_link_checks(self):
        for path in (self.directory, self.path):
            mode = stat.S_IMODE(path.stat().st_mode)
            path.chmod(mode | 0o040)
            with self.assertRaises(ValueError), self.read():
                self.fail("Opened group-readable profile")
            path.chmod(mode)
        other = self.root / "alias"
        os.link(self.path, other)
        with self.assertRaises(ValueError), self.read():
            self.fail("Opened hard-linked image")
        self.path.unlink()
        self.path.symlink_to(other)
        with self.assertRaises(ValueError), self.read():
            self.fail("Opened symlinked image")
        self.assertEqual(other.read_bytes(), self.initial)

    def test_directory_and_image_locks_held_and_released(self):
        with self.read():
            with self.assertRaisesRegex(ValueError, "directory already in use"), store.open_store(self.directory, self.shelf):
                self.fail("Writer opened a locked profile")
            with self.path.open("rb") as peer, self.assertRaises(BlockingIOError):
                fcntl.flock(peer, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with self.path.open("rb") as peer:
            fcntl.flock(peer, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError, "Close the reader"), self.read():
                self.fail("Read from another guest's image")
        with self.read() as (image, _):
            self.assertEqual(image, self.initial)

    def test_recheck_changed_image_light_and_path(self):
        with self.assertRaises(ValueError), self.read():
            self.path.write_bytes(self.saved(self.one))
        with self.assertRaises(ValueError), self.read():
            light_profile.save(self.directory, light_profile.DEFAULT)
        with self.assertRaises(ValueError), self.read():
            self.path.rename(self.root / "previous")
            self.path.write_bytes(self.saved(self.one))
            self.path.chmod(0o600)
        with self.assertRaises(ValueError), self.read():
            self.directory.rename(self.root / "moved")
            self.directory.mkdir(mode=0o700)


class PrivateImage(Fixture):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.directory = self.root / "private" / "shelf"
        self.path = self.directory / store.NAME

    def open(self):
        return store.open_store(self.directory, self.shelf)

    def reject(self):
        with self.assertRaises((OSError, ValueError)), self.open():
            self.fail("Invalid store was opened")

    def test_cold_reopen_and_fds(self):
        with self.open() as disk:
            self.assertEqual(disk.path, self.path)
            self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
            self.assertEqual(self.path.read_bytes(), self.image)
            self.assertEqual(disk.fds, (disk.fd, disk.probe_fd))
            self.assertNotIn(str(self.directory), " ".join(disk.qemu_args()))
            self.assertEqual(disk.qemu_args().count("-add-fd"), 2)
            self.assertIn("file=/dev/fdset/1", disk.qemu_args()[-1])
            for fd, access in zip(disk.fds, (os.O_RDWR, os.O_RDONLY)):
                self.assertEqual(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE, access)
                self.assertTrue(os.path.samestat(self.path.stat(), os.fstat(fd)))
                self.assertFalse(os.get_inheritable(fd))
            self.assertEqual(os.pwrite(disk.fd, self.one + self.two, 512), 1024)
        for fd in disk.fds:
            with self.assertRaises(OSError):
                os.fstat(fd)
        with self.open() as disk:
            self.assertEqual(os.pread(disk.fd, 33281, 0), self.saved(self.one + self.two))
            self.assertEqual(os.pwrite(disk.fd, self.three[:64], 512), 64)
        with self.open() as disk:
            self.assertEqual(store.inspect(self.shelf, disk.path.read_bytes())[0]["generation"], 2)
        self.assertEqual(list(self.directory.iterdir()), [self.path])

    def test_directory_and_image_locks(self):
        with self.open() as disk:
            with self.assertRaisesRegex(ValueError, "directory already in use"), self.open():
                self.fail()
            # A simulated child inherits this open description even if
            # the process holding the directory lock has already stopped.
            copy = os.dup(disk.fd)
        try:
            with self.assertRaisesRegex(ValueError, "image already in use"), self.open():
                self.fail()
        finally:
            os.close(copy)
        with self.open():
            pass

    def test_malformed_existing_preserved(self):
        self.directory.mkdir(parents=True, mode=0o700)
        other = store.prepare(pack(volume(b"Other")))[1]
        for data in (b"", self.image[:-1], self.image + b"x", self.saved(b"x"), other):
            self.path.write_bytes(data)
            self.path.chmod(0o600)
            before = self.path.stat()
            self.reject()
            self.assertEqual(self.path.read_bytes(), data)
            self.assertEqual(self.path.stat().st_mtime_ns, before.st_mtime_ns)
            self.assertEqual(self.path.stat().st_ino, before.st_ino)

    def test_permissions_and_links(self):
        with self.open():
            pass
        self.directory.chmod(0o750)
        self.reject()
        self.directory.chmod(0o700)
        self.path.chmod(0o640)
        self.reject()
        self.path.chmod(0o600)
        with patch.object(os, "getuid", return_value=os.getuid() + 1):
            self.reject()
        other = self.root / "other"
        os.link(self.path, other)
        self.reject()
        self.path.unlink()
        self.path.symlink_to(other)
        self.reject()
        self.assertEqual(other.read_bytes(), self.image)
        self.path.unlink()
        os.mkfifo(self.path, mode=0o600)
        self.reject()
        self.path.unlink()
        self.path.mkdir(mode=0o700)
        self.reject()

    def test_refuse_unsafe_directory(self):
        link = self.root / "alias"
        link.symlink_to(self.root, target_is_directory=True)
        for path in ("", "https://example.invalid", "/dev/null", "/Volumes/Zero",
                     self.root / ".." / "shelf", link / "shelf"):
            with self.assertRaises((OSError, ValueError)), store.open_store(path, self.shelf):
                self.fail()
        self.assertFalse((self.root / "shelf").exists())
        with self.assertRaises(ValueError), store.open_store(self.directory, self.plain):
            self.fail()
        self.assertFalse(self.directory.exists())

    def test_creation_errors(self):
        for error in (patch.object(os, "pwrite", return_value=512),
                      patch.object(store.journal, "_sync", side_effect=OSError("storage")),
                      patch.object(os, "pread", return_value=b"")):
            with error:
                self.reject()
            self.assertEqual(list(self.directory.iterdir()), [])

    def test_creation_collision_never_replaces(self):
        publish = store._publish

        def conflict(directory, temp):
            self.path.write_bytes(b"another store")
            publish(directory, temp)

        with patch.object(store, "_publish", side_effect=conflict), self.assertRaises(FileExistsError):
            with self.open():
                self.fail("Replaced another store")
        self.assertEqual(self.path.read_bytes(), b"another store")
        self.assertEqual(list(self.directory.iterdir()), [self.path])

    def test_full_disk_before_publication_is_retryable(self):
        for index, (module, operation) in enumerate(((os, "pwrite"), (store.journal, "_sync"),
                                                     (store, "_publish"))):
            with self.subTest(stage=operation):
                directory = self.root / str(index)
                full = OSError(errno.ENOSPC, "Disk full")
                with patch.object(module, operation, side_effect=full), self.assertRaises(OSError) as caught:
                    with store.open_store(directory, self.shelf):
                        self.fail("Opened incomplete image")
                self.assertEqual(caught.exception.errno, errno.ENOSPC)
                self.assertEqual(list(directory.iterdir()), [])
                with store.open_store(directory, self.shelf) as disk:
                    self.assertEqual(disk.path.read_bytes(), self.image)
                    self.assertEqual(disk.path.stat().st_nlink, 1)

    def test_full_disk_after_publication_keeps_one_complete_image(self):
        self.directory.mkdir(mode=0o700, parents=True)
        fsync = os.fsync
        syncs = []

        def directory_sync(fd):
            if os.path.samestat(os.fstat(fd), self.directory.stat()):
                self.assertEqual(list(self.directory.iterdir()), [self.path])
                self.assertEqual(self.path.stat().st_nlink, 1)
                self.assertEqual(self.path.read_bytes(), self.image)
                syncs.append(self.path.stat().st_ino)
                if len(syncs) == 1:
                    raise OSError(errno.ENOSPC, "Disk full")
            fsync(fd)

        with patch.object(os, "fsync", side_effect=directory_sync):
            with self.assertRaises(OSError) as caught, self.open():
                self.fail("Opened without a confirmed directory sync")
            self.assertEqual(caught.exception.errno, errno.ENOSPC)
            with patch.object(store, "_create", side_effect=AssertionError("Recreated image")), self.open() as disk:
                self.assertEqual(syncs, [disk.path.stat().st_ino] * 2)
                self.assertEqual(os.pwrite(disk.fd, self.one, 512), 512)
                fsync(disk.fd)
        with self.open() as disk:
            self.assertEqual(disk.path.read_bytes(), self.saved(self.one))

    def test_saved_image_requires_sync_before_reuse(self):
        with self.open() as disk:
            os.pwrite(disk.fd, self.one + self.two, 512)
        data = self.path.read_bytes()
        with (patch.object(store.journal, "_sync", side_effect=OSError(errno.ENOSPC, "full")),
              patch.object(os, "pwrite", side_effect=AssertionError("overwrote image")),
              self.assertRaises(OSError) as error, self.open()):
            self.fail("Unconfirmed backing reached guest")
        self.assertEqual(error.exception.errno, errno.ENOSPC)
        self.assertEqual(self.path.read_bytes(), data)
        with self.open() as disk:
            self.assertEqual(store.inspect(self.shelf, disk.path.read_bytes())[0]["generation"], 2)

    def test_extra_link_with_temporary_name_is_never_removed(self):
        with self.open():
            pass
        alias = self.directory / (".journal-" + "0" * 24)
        os.link(self.path, alias)
        self.reject()
        self.assertTrue(alias.samefile(self.path))
        self.assertEqual(self.path.stat().st_nlink, 2)
        self.assertEqual(self.path.read_bytes(), self.image)

    def test_concurrent_replacement(self):
        with self.assertRaisesRegex(ValueError, "changed during use"), self.open() as disk:
            self.path.rename(self.root / "original")
            self.path.write_bytes(self.image)
            self.path.chmod(0o600)
            os.pwrite(disk.fd, self.one, 512)
        self.assertEqual(self.path.read_bytes(), self.image)
        self.assertEqual((self.root / "original").read_bytes(), self.saved(self.one))

    def test_replaced_parent(self):
        old = self.root / "old"
        with self.assertRaisesRegex(ValueError, "directory changed"), self.open() as disk:
            self.directory.rename(old)
            self.directory.mkdir(mode=0o700)
            os.pwrite(disk.fd, self.one, 512)
        self.assertFalse(self.path.exists())
        self.assertEqual((old / store.NAME).read_bytes(), self.saved(self.one))

    def test_exit_validation_rejects_new_corruption(self):
        with self.assertRaises(ValueError), self.open() as disk:
            os.pwrite(disk.fd, b"x", 511)
        self.reject()
        self.assertEqual(self.path.read_bytes()[511], ord("x"))


if __name__ == "__main__":
    unittest.main()
