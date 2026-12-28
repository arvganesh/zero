"""Local exchange tests. No guest, network or physical device required."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from qemu import exchange, insights, light_profile, persistence


class Exchange(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.library = self.folder / "Zero Library"
        self.books = sorted((BASE / "samples").glob("*.epub"))

    def test_cli_library_and_bytes(self):
        command = [sys.executable, "-m", "qemu.exchange", "--root", str(self.library), "--json"]
        copy = self.folder / "Other name.EPUB"
        shutil.copyfile(self.books[0], copy)
        report = json.loads(subprocess.check_output(command + ["--add", *map(str, self.books), str(copy)], cwd=BASE))
        self.assertEqual(report["added"], [p.name for p in self.books])
        self.assertEqual(report["skipped"], [dict(name=copy.name, existing=self.books[0].name)])
        self.assertEqual(report["catalog"], json.loads(subprocess.check_output(command, cwd=BASE))["catalog"])
        for item, source in zip(report["catalog"], self.books, strict=True):
            target = self.library / source.name
            self.assertEqual(target.read_bytes(), source.read_bytes())
            self.assertEqual(item["sha256"], hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertTrue(item["title"])
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        repeated = exchange.exchange(self.library, self.books)
        self.assertEqual(repeated["added"], [])
        self.assertEqual(len(repeated["skipped"]), len(self.books))

    def test_batch_rejected_before_publish(self):
        a, b, c = self.books[:3]
        exchange.exchange(self.library, [a])
        bad = self.folder / "invalid.epub"
        bad.write_bytes(b"unrecognized")
        stale = self.folder / a.name
        shutil.copyfile(c, stale)
        link = self.folder / "link.epub"
        link.symlink_to(a)
        fifo = self.folder / "pipe.epub"
        os.mkfifo(fifo)
        for source in (bad, stale, link, fifo, "https://example.invalid/book.epub"):
            with self.subTest(source=source):
                with self.assertRaises(ValueError):
                    exchange.exchange(self.library, [b, source])
                self.assertEqual(list(self.library.iterdir()), [self.library / a.name])
                self.assertEqual((self.library / a.name).read_bytes(), a.read_bytes())
        with self.assertRaises(FileNotFoundError):
            exchange.exchange(self.library, [b], self.folder / "absent")
        self.assertFalse((self.folder / "absent").exists())
        self.assertFalse((self.library / b.name).exists())

    def test_exclusive_publication(self):
        original = os.link

        def concurrent_install(staged, target):
            target.write_bytes(b"other process")
            original(staged, target)

        with patch.object(os, "link", side_effect=concurrent_install), self.assertRaises(FileExistsError):
            exchange.exchange(self.library, [self.books[0]])
        self.assertEqual((self.library / self.books[0].name).read_bytes(), b"other process")

    def test_shelf_bound(self):
        self.library.mkdir()
        for i in range(32):
            shutil.copyfile(self.books[0], self.library / f"{i}.epub")
        with self.assertRaisesRegex(ValueError, "32 books"):
            exchange.exchange(self.library, [self.books[1]])
        self.assertEqual(len(list(self.library.iterdir())), 32)

    def test_independent_profile_copy(self):
        source = self.folder / "original"
        clone = self.folder / "clone"
        key = "b" * 64 + ".0"
        with persistence.profile(source) as state:
            with state.db:
                state.put(key, [4, 0, 1, 0])
                state.put("focus", 1)
                state.put("shelf", dict(paths=[str(self.books[0])]))
            with state.db:
                state.put(key, [5, 0, 1, 0])
                subprocess.run([sys.executable, "-m", "qemu.exchange", "--state-dir",
                                source, "--backup", clone], cwd=BASE, check=True, capture_output=True)
            with persistence.profile(clone) as restored:
                self.assertEqual(restored.previous_books(), self.books[:1])
                self.assertEqual(restored.focus, 1)
                self.assertEqual(restored.get(key, None), [4, 0, 1, 0])
                with restored.db:
                    restored.put(key, [6, 0, 1, 0])
            self.assertEqual(state.get(key, None), [5, 0, 1, 0])
            with self.assertRaises(FileExistsError):
                exchange.backup(source, clone)
        self.assertEqual(clone.stat().st_mode & 0o777, 0o700)
        self.assertEqual((clone / "reader.sqlite3").stat().st_mode & 0o777, 0o600)

    def test_lighting_backup_and_restore(self):
        source, backup, restored = (self.folder / name for name in ("source", "backup", "restored"))
        with persistence.profile(source):
            pass
        saved = 0x5a400000 | 13 | 11 << 5 | 7 << 10 | 22 << 15
        light_profile.save(source, saved)
        exchange.backup(source, backup)
        light_profile.save(source, light_profile.DEFAULT)
        self.assertEqual(light_profile.load(backup), saved)
        exchange.backup(backup, restored)
        self.assertEqual(light_profile.load(restored), saved)
        light_profile.save(restored, 0x5a400000)
        self.assertEqual(light_profile.load(backup), saved)
        self.assertEqual(light_profile.load(source), light_profile.DEFAULT)

    def test_bad_light_and_interrupted_publication(self):
        source = self.folder / "original"
        with persistence.profile(source):
            pass
        light_profile.save(source, light_profile.DEFAULT)
        link = os.link

        def fail_database(src, dst, *args, **kw):
            if Path(src).name == "reader.sqlite3":
                raise OSError("interrupted")
            return link(src, dst, *args, **kw)

        with patch("os.link", side_effect=fail_database), self.assertRaisesRegex(OSError, "interrupted"):
            exchange.backup(source, self.library)
        self.assertFalse(self.library.exists())
        self.assertEqual(light_profile.load(source), light_profile.DEFAULT)
        (source / light_profile.NAME).write_bytes(b"bad")
        with self.assertRaises(ValueError):
            exchange.backup(source, self.library)
        self.assertFalse(self.library.exists())

    def test_invalid_copy_not_published(self):
        source = self.folder / "original"
        with persistence.profile(source) as state, state.db:
            state.put("focus", -1)
        with self.assertRaises(ValueError):
            exchange.backup(source, self.library)
        self.assertFalse(self.library.exists())

    def test_restore_validation_before_publication(self):
        edition = "a" * 64 + ".0"
        missing = str(self.folder / "missing.epub")
        note = dict(page="/body/p", datetime="2026-01-01", note="Recover me", pageno=1)
        data = dict(annotations=[note], face="Default", spacing=100, weight=0, left=30, right=30)
        cases = (
            ("catalog", dict(names=[], books={}), "collections"),
            ("catalog", dict(names=[""] * 8, books={edition: 1}), "membership"),
            ("shelf", dict(recent=42), "recent books"),
            ("shelf", dict(paths=missing), "book selection"),
            ("shelf", dict(paths=[missing] * 33), "book selection"),
            ("shelf", dict(paths=[None]), "book selection"),
            ("shelf", dict(paths=["relative.epub"]), "book selection"),
            ("shelf", dict(paths=[missing + "\0"]), "book selection"),
            ("log:" + edition, dict(stats=[0, 1, 2, 0]), "reading pace"),
            ("log:" + edition, dict(words={"48": [1, 0, "ink", ""]}), "vocabulary"),
        )
        for index, (key, value, message) in enumerate(cases):
            with self.subTest(key=key, value=value):
                source = self.folder / f"original-{index}"
                destination = self.folder / f"backup-{index}"
                with persistence.profile(source) as state, state.db:
                    state.put(key, value)
                    state.put("notes:" + edition, dict(title="Fixture", data=data))
                db = source / "reader.sqlite3"
                before = db.read_bytes()
                with self.assertRaisesRegex(ValueError, message):
                    exchange.backup(source, destination)
                self.assertFalse(destination.exists())
                self.assertEqual(db.read_bytes(), before)
                # A broken shelf or log must not prevent salvaging exported notes.
                self.assertEqual(exchange.snapshot(source)["documents"][0]["entries"], [note])

    def test_reselect_moved_book_after_backup(self):
        source = self.folder / "original"
        path = self.folder / "original.epub"
        shutil.copyfile(self.books[0], path)
        header = b"INKROOM1" + struct.pack("<5H", 0, 0, 2, 2, 2)
        volume = [(0, header)] + [(0, b"page")] * 6
        log = dict(stats=[20, 1, 1, 12], words={"0": [1, 0, "ink", ""]})
        with persistence.profile(source) as state, state.db:
            state.attach_book(path, volume.copy())
            edition = state.ids[0]
            state.put("shelf", dict(paths=[str(path)], recent=[edition]))
            catalog = dict(names=["Fiction"] + [""] * 7, books={edition: 257})
            state.put("catalog", catalog)
            state.put("log:" + edition, log)
            state.put(edition, [2, 0, 1, 0])
        moved = path.rename(self.folder / "new.epub")
        exchange.backup(source, self.library)
        with persistence.profile(self.library) as restored:
            restored.attach_book(moved, volume)
            shelf = restored.attach_shelf(b"INKSHLF2")
            self.assertEqual(restored.ids, [edition])
            self.assertEqual(restored.order, [0])
            self.assertEqual(shelf[256:], persistence.catalog_record(catalog, [edition]))
            self.assertEqual(volume[0][1][2048:], struct.pack("<8sHBBB", b"INKSAVE1", 2, 0, 1, 0))
            self.assertEqual(insights.record(restored.get("log:" + edition, None)), insights.record(log))

    def test_profile_export_is_read_only(self):
        folder = self.folder / "private-profile"
        key = "a"*64 + ".0"
        annotation = dict(page="/body/p", datetime="2026-01-01", text="Café", note="Saved", pageno=2)
        data = dict(annotations=[annotation], face="Default", spacing=100, weight=0, left=30, right=30)
        with persistence.profile(folder) as state:
            with state.db:
                state.put(key, [3, 1, 1, 1, 1, 2, 3])
                state.put("ko:" + key, [2, 20, 27, "2f626f6479"])
                state.put("notes:" + key, dict(title="Private book", data=data))
                state.put("shelf", dict(paths=[str(self.folder / "missing.epub")]))
        db = folder / "reader.sqlite3"
        original = db.read_bytes()
        exports = []
        for _ in range(2):
            report = exchange.exchange(self.library, [self.books[0]], folder)
            exports.append(self.library / report["export"])
        self.assertNotEqual(*exports)
        self.assertEqual(exports[0].read_bytes(), exports[1].read_bytes())
        self.assertNotIn(str(self.folder), exports[0].read_text())
        snapshot = json.loads(exports[0].read_bytes())
        self.assertEqual(snapshot["documents"][0]["entries"], [annotation])
        self.assertEqual(snapshot["progress"][key]["native"]["bookmarks"], [2])
        self.assertEqual(snapshot["progress"][key]["koreader"], dict(page=2, total=20, font=27))
        self.assertEqual(db.read_bytes(), original)
        self.assertEqual(list(folder.iterdir()), [db])
        with persistence.profile(folder) as state:
            with state.db:
                state.put(key, [999999, 1, 1, 0])
        with self.assertRaisesRegex(ValueError, "native progress"):
            exchange.exchange(self.library, state_dir=folder)
        self.assertCountEqual(self.library.glob("*.json"), exports)


if __name__ == "__main__":
    unittest.main()
