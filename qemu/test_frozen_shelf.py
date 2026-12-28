"""Read-only profile snapshots, using generated private profiles only."""
import contextlib
import errno
import io
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from . import (cold_reader, cold_store, frozen_shelf as view, light_profile, native_image,
               retained, slot_map, snapshot_trial, test_cold_store)
from .test_retained import HEADER, INDEX, change, pack, volume


class Packed(test_cold_store.Fixture):
    def test_valid_progress_roundtrip_both_editions(self):
        second = retained.encode(self.original, 1, 1, 3, marks=[(2, 3, 3)])
        raw = bytearray(self.saved(self.three + self.two + second))
        frozen = view.pack(self.shelf, raw)
        states = view.inspect(frozen)
        self.assertEqual(states, cold_store.inspect(self.shelf, raw))
        self.assertEqual([s["page"] for s in states], [2, 3])
        self.assertEqual([s["saved"] for s in states], [1, 1])
        self.assertEqual(frozen[HEADER+4136:HEADER+5160], self.three + self.two)
        self.assertEqual(raw, self.saved(self.three + self.two + second))
        self.assertEqual(len(frozen), len(self.shelf))
        self.assertEqual(frozen[INDEX+128:INDEX+137], b"ZEROVIEW1")
        with self.assertRaises(ValueError):
            cold_store.as_retained(frozen)
        with self.assertRaisesRegex(ValueError, "own reader"):
            slot_map.prepare(b"x", "", frozen, b"x")
        with self.assertRaisesRegex(ValueError, "journal device"):
            slot_map.prepare(b"x", "", frozen, b"x", store=True, read_only=True)

    def test_discard_foreign_and_partial_peers(self):
        for data in (self.three[:64] + bytes(448) + self.two,
                     retained.encode(self.original, 1, 1, 1) + self.two):
            frozen = view.pack(self.shelf, self.saved(data))
            self.assertEqual(frozen[HEADER+4136:HEADER+4648], bytes(512))
            self.assertEqual(view.inspect(frozen)[0]["generation"], 2)
        first = view.pack(self.shelf, self.saved(self.one[:55]))
        self.assertEqual(first, view.pack(self.shelf, self.image))

    def test_bounded_input_and_ambiguous_generations(self):
        five = retained.encode(self.original, 0, 5, 1)
        for image in (self.saved(five + self.two), self.image[:-1], None, 99999999, self.saved(b"bad")):
            with self.assertRaises(ValueError):
                view.pack(self.shelf, image)
        different, _ = cold_store.prepare(pack(volume(b"Other")))
        with self.assertRaises(ValueError):
            view.pack(different, self.image)

    def test_recomputed_transport_crc_cannot_hide_corruption(self):
        frozen = view.pack(self.shelf, self.saved(self.three + self.two))
        for offset, data in ((INDEX+8, b"\x21"), (INDEX+10, bytes(2)), (INDEX+12, b"\xff\xff"),
                             (INDEX+12, b"\1\0"), (INDEX+128, b"X"), (INDEX+144, bytes(32)),
                             (HEADER+18, b"Z"), (HEADER+4104, bytes(32)), (HEADER+4136, b"X"),
                             (HEADER+4136, retained.encode(self.original, 1, 1, 1))):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                view.inspect(change(frozen, offset, data))

    def test_full_32_book_index(self):
        shelf, empty = cold_store.prepare(pack(*(volume(f"Book {i}".encode()) for i in range(32))))
        pair = retained.encode(cold_store.as_retained(shelf), 31, 1, 2)
        states = view.inspect(view.pack(shelf, empty[:-1024] + pair + bytes(512)))
        self.assertEqual([row["generation"] for row in states], [0] * 31 + [1])
        self.assertEqual(states[-1]["page"], 2)

    def test_session_uses_no_writer_or_source_descriptors(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            profile = path / "profile"
            with cold_store.open_store(profile, self.shelf):
                pass
            reader = cold_reader.Reader(b"", 0, "", path / "rom", None, None, True)
            with (patch.object(cold_reader.Reader, "build", return_value=reader) as build,
                  patch.object(cold_reader.slot_trial, "_seed", return_value=None),
                  patch.object(cold_reader.frontlight, "watch", side_effect=AssertionError),
                  patch.object(cold_store, "open_store", side_effect=AssertionError),
                  cold_reader.session("qemu", path, b"", "", self.plain, profile, read_only=True) as (_, boot)):
                args, store, _, _ = boot
                self.assertIsNone(store)
                self.assertTrue({"-add-fd", "-blockdev", "-drive"}.isdisjoint(args))
                self.assertNotIn(str(profile), str(args))
                self.assertEqual(build.call_args.kwargs["snapshot"], self.image)
                self.assertEqual(build.call_args.kwargs["light"], light_profile.DEFAULT)
            self.assertEqual([p.name for p in profile.iterdir()], [cold_store.NAME])
            with self.assertRaises(ValueError), reader.boot("qemu", profile):
                pass

    def test_failed_sync_offers_explicit_reopen(self):
        import amaro
        for error in (errno.EDQUOT, errno.ENOSPC, errno.EROFS):
            with (patch.object(sys, "argv", ["cold_reader", "--profile", "ignored"]),
                  patch.object(amaro.room, "fonts", side_effect=OSError(error, "unavailable")),
                  contextlib.redirect_stderr(io.StringIO()) as text, self.assertRaises(SystemExit)):
                cold_reader.main()
            self.assertIn("--read-only", text.getvalue())
            self.assertIn("Temporary simulator space", text.getvalue())


class Guest(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "Requires macOS fonts and the amaro32 simulator")
    def test_snapshot_and_normal_reopen(self):
        import amaro
        from .test_irq_trial import compile_tree
        from .test_native_faults import DTS
        from .test_ram_map import IOMEM
        if not shutil.which(amaro.QEMU):
            self.skipTest("amaro32 unavailable")
        atlas, metrics = amaro.room.fonts(amaro.OUT)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            plain = pack_data(amaro, metrics, root)
            before = set(root.iterdir())
            report = snapshot_trial.run(amaro.QEMU, compile_tree(DTS), IOMEM, plain, root)
            self.assertEqual(set(root.iterdir()), before)
        self.assertEqual(report["simulation"], "passed")
        self.assertEqual(report["snapshot"]["disks"], 0)
        self.assertEqual(report["reopened"]["disks"], 1)
        self.assertTrue(report["original_unchanged"])
        self.assertTrue(report["wake_restored"])
        self.assertFalse(report["hardware_ready"])
        elf = amaro.compile_micro("sim-read-only", atlas=atlas, offline=True)
        options = dict(high=True, ram_shelf=True, read_only=True)
        audited = native_image.audit(elf, **options)
        self.assertEqual(audited["profile"], "sim-read-only")
        self.assertEqual(audited["sha256"], report["snapshot"]["reader_sha256"])
        for key in (native_image.SNAPSHOT_MARKER, native_image.SNAPSHOT_REPORT):
            with self.assertRaises(ValueError):
                native_image.audit(elf.replace(key, bytes(len(key))), **options)
        for changes in (dict(read_only=False), dict(store=True), dict(bellatrix=True), dict(high=False)):
            with self.assertRaises(ValueError):
                native_image.audit(elf, **(options | changes))


def pack_data(amaro, metrics, root):
    from . import ram_shelf
    return ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF[:2], metrics, root))


if __name__ == "__main__":
    unittest.main()
