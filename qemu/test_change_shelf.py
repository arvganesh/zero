"""Edition matching and private profile publication with disposable local files."""
import errno
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from . import change_shelf as move, cold_store as store, journal, light_profile, retained
from .test_retained import pack, volume, COUNTS


def prepare(*books):
    return store.prepare(pack(*books))


def image(blank, *blocks):
    return blank[:512] + b"".join(blocks).ljust(retained.SIZE, b"\0")


class Mapping(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source, cls.blank = prepare(volume(), volume(b"Two"))
        src = store.as_retained(cls.source)
        cls.one = retained.encode(src, 0, 1, 1)
        cls.two = retained.encode(src, 0, 2, 3, size=2, dark=True, marks=[(1, 1, 1), COUNTS])
        cls.other = retained.encode(src, 1, 1, 2, size=0)
        cls.data = image(cls.blank, cls.one, cls.two, cls.other)

    def test_move_with_new_edition_and_new_cover_or_clips(self):
        changed = volume(clips=1)
        changed[-1] = b"new jacket"
        dest, blank = prepare(volume(b"New"), volume(b"Two"), changed)
        data, summary = move.transfer(self.source, self.data, dest)
        self.assertEqual(summary, dict(matched=2, new=1, omitted=0, saved=2,
                                       bookmarks=2, discarded_slots=0))
        self.assertEqual(data, image(blank, bytes(1024), self.other, bytes(512), self.one, self.two))
        states = store.inspect(dest, data)
        self.assertEqual(states[0]["generation"], 0)
        self.assertTrue(states[2]["dark"])
        self.assertEqual(states[2]["size"], 2)
        self.assertEqual(states[2]["marks"], [(1, 1, 1), COUNTS])

    def test_changed_layout_chapter_or_author_starts_clean(self):
        for i in (0, 1, 2, 4, 7):
            other = volume()
            other[i] = other[i].replace(b"Author", b"Writer") if i == 0 else other[i] + b"new"
            dest, blank = prepare(other)
            with self.subTest(index=i):
                data, summary = move.transfer(self.source, self.data, dest)
                self.assertEqual((data, summary["matched"], summary["omitted"]), (blank, 0, 2))

    def test_foreign_or_incomplete_peers_do_not_follow(self):
        dest, blank = prepare(volume())
        for left, right, expected in (
                (self.one, b"broken", self.one),
                (self.other, self.two, bytes(512) + self.two),
                (self.one[:54].ljust(512, b"\0"), b"", b"")):
            with self.subTest(kept=len(expected)):
                original = image(self.blank, left, right)
                data, summary = move.transfer(self.source, original, dest)
                self.assertEqual(data, image(blank, expected))
                self.assertEqual(summary["discarded_slots"], 1)

    def test_reject_invalid_source_even_for_removed_editions(self):
        dest, _ = prepare(volume())
        for data in (self.data[:-1], self.data[:-1] + b"X", bytes(store.SIZE),
                     image(self.blank, self.one, self.two, b"broken"), image(self.blank, self.other)):
            with self.assertRaises(ValueError):
                move.transfer(self.source, data, dest)
        for wrong in (self.blank, dest, self.source[:-1]):
            with self.assertRaises(ValueError):
                move.transfer(wrong, self.data, dest)
        for wrong in (self.blank, bytes(len(dest)), dest[:-1]):
            with self.assertRaises(ValueError):
                move.transfer(self.source, self.data, wrong)

    def test_duplicates_refused_even_if_only_one_is_annotated(self):
        with self.assertRaisesRegex(ValueError, "duplicate edition at positions 1 and 3"):
            prepare(volume(), volume(b"Two"), volume(clips=1))

    def test_last_slot_at_capacity_and_saturated_generation(self):
        books = [volume(str(i).encode()) for i in range(32)]
        source, blank = prepare(*books)
        dest, new = prepare(*reversed(books))
        original = store.as_retained(source)
        high = retained.encode(original, 0, 2**64-1, 2, marks=[COUNTS]*48)
        previous = retained.encode(original, 0, 2**64-2, 1)
        last = retained.encode(original, 31, 2, 2)
        data, result = move.transfer(source, image(blank, high, previous, bytes(30*1024+512), last), dest)
        self.assertEqual(data, image(new, bytes(512), last, bytes(30*1024), high, previous))
        self.assertEqual(result["bookmarks"], 48)


class Publication(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.old, self.new = self.root / "old", self.root / "new"
        self.source, blank = prepare(volume())
        self.target, new = prepare(volume(b"New"), volume())
        checkpoint = retained.encode(store.as_retained(self.source), 0, 1, 2)
        self.initial = image(blank, checkpoint)
        self.expected = image(new, bytes(1024), checkpoint)
        self.old.mkdir(mode=0o700)
        self.path = self.old / store.NAME
        self.path.write_bytes(self.initial)
        self.path.chmod(0o600)

    def publish(self):
        return move.change(self.old, self.source, self.new, self.target, apply=True)

    def unchanged(self):
        self.assertEqual(self.path.read_bytes(), self.initial)
        self.assertEqual(list(self.root.iterdir()), [self.old])

    def test_profile_creation_requires_explicit_apply(self):
        for value in ("false", 1, None):
            with self.assertRaises(ValueError):
                move.change(self.old, self.source, self.new, self.target, apply=value)
        self.unchanged()

    def test_preview_and_private_copy(self):
        level = light_profile.DEFAULT - 1
        light_profile.save(self.old, level)
        (self.old / "other").write_bytes(b"private")
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.old.iterdir()}
        plan = move.change(self.old, self.source, self.new, self.target)
        self.assertFalse(plan["published"])
        self.unchanged()
        self.assertEqual(self.publish(), dict(plan, published=True))
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.old.iterdir()}, before)
        self.assertEqual(stat.S_IMODE(self.new.stat().st_mode), 0o700)
        self.assertEqual(set(os.listdir(self.new)), {store.NAME, light_profile.NAME})
        self.assertEqual(light_profile.load(self.new), level)
        with store.open_store(self.new, self.target) as output:
            self.assertEqual(output.path.read_bytes(), self.expected)
            self.assertFalse(self.path.samefile(output.path))
            self.assertEqual(stat.S_IMODE(output.path.stat().st_mode), 0o600)
        with self.assertRaises(FileExistsError):
            self.publish()

    def test_no_typo_creation_overlap_or_alias(self):
        for source in (self.root / "typo", self.root / "typo" / "nested"):
            with self.assertRaises(FileNotFoundError):
                move.change(source, self.source, self.new, self.target, apply=True)
        for target in (self.old, self.root, self.old / "nested", self.root / "missing" / "nested"):
            with self.assertRaises((OSError, ValueError)):
                move.change(self.old, self.source, target, self.target, apply=True)
        self.unchanged()
        self.new.symlink_to(self.old)
        with self.assertRaises(FileExistsError):
            self.publish()
        with self.assertRaises((ValueError, OSError)):
            move.change(self.old, self.source, self.new / "nested", self.target, apply=True)
        self.assertFalse((self.old / "nested").exists())

    def test_locked_reader_and_inherited_image_lock(self):
        with store.open_store(self.old, self.source) as owner:
            with self.assertRaisesRegex(ValueError, "Close the reader"):
                self.publish()
            fd = os.dup(owner.fd)
        try:
            with self.assertRaisesRegex(ValueError, "Close the reader"):
                self.publish()
        finally:
            os.close(fd)
        self.unchanged()

    def test_invalid_profile_or_settings(self):
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.publish()
        self.path.chmod(0o600)
        with self.assertRaises(ValueError):
            move.change(self.old, self.target, self.new, self.source, apply=True)
        invalid = self.old / light_profile.NAME
        invalid.write_bytes(b"broken")
        invalid.chmod(0o600)
        with self.assertRaises(ValueError):
            self.publish()
        self.unchanged()

    def test_replaced_source_prevents_publication(self):
        real_sync = journal._sync

        def moved(fd):
            real_sync(fd)
            self.path.rename(self.old / "backup")
            self.path.write_bytes(self.initial)
            self.path.chmod(0o600)

        with patch.object(journal, "_sync", moved), self.assertRaises(ValueError):
            self.publish()
        self.unchanged()

    def test_collision_preserves_destination(self):
        publish = store._publish

        def race(parent, temp, name):
            self.new.mkdir()
            publish(parent, temp, name)

        with patch.object(store, "_publish", race), self.assertRaises(FileExistsError):
            self.publish()
        self.assertFalse(list(self.new.iterdir()))
        self.assertEqual(self.path.read_bytes(), self.initial)

    def test_write_failures_leave_no_partial_profile(self):
        light_profile.save(self.old, light_profile.DEFAULT)
        for fail in (patch.object(os, "pwrite", return_value=1),
                     patch.object(os, "pwrite", side_effect=[store.SIZE, OSError(errno.ENOSPC, "full")]),
                     patch.object(journal, "_sync", side_effect=OSError(errno.ENOSPC, "full")),
                     patch.object(os, "fsync", side_effect=OSError(errno.ENOSPC, "full")),
                     patch.object(store, "_publish", side_effect=OSError(errno.ENOSPC, "full"))):
            with fail, self.assertRaises(OSError):
                self.publish()
            self.unchanged()

    def test_parent_sync_failure_leaves_complete_profile(self):
        sync = os.fsync

        def full(fd):
            if os.path.samestat(os.fstat(fd), self.root.stat()):
                raise OSError(errno.ENOSPC, "full")
            sync(fd)

        with patch.object(os, "fsync", full), self.assertRaisesRegex(OSError, "published"):
            self.publish()
        self.assertEqual((self.new / store.NAME).read_bytes(), self.expected)
        self.assertEqual(self.path.read_bytes(), self.initial)


if __name__ == "__main__":
    unittest.main()
