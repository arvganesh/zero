"""Sparse, local-only checks of the synthetic AO5 reassembly rehearsal."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from qemu import reassembly_trial as trial
from stock.arm32 import user_area


class Evidence(unittest.TestCase):
    def test_markers_on_both_sides_without_overwriting_gpt(self):
        marks = dict(trial._fixture())
        for pos, data in trial.storage_fixture.make_metadata().items():
            self.assertEqual(marks[pos], data)
        seen = set()
        for plan in user_area.FORMATS.values():
            for item in plan[1:]:
                for pos in [item.start - 512, item.start]:
                    self.assertIn(pos, marks)
                    if pos != trial.storage_fixture.MIRROR:
                        self.assertEqual(len(marks[pos]), 512)
                        self.assertEqual(int.from_bytes(marks[pos][8:16], "little"), pos)
                    seen.add(pos)
        self.assertEqual(len(seen), 2 * (11 + 14))
        self.assertEqual(trial.storage_fixture.MIRROR, user_area.PARTS[-1].end)
        self.assertEqual(trial.SIZE, user_area.TOTAL)
        self.assertTrue(all(item.start % trial.STEP for plan in user_area.FORMATS.values()
                            for item in plan[1:]))

    def test_reference_is_independent_of_replay_and_includes_zeros(self):
        marks = [(3, b"foo"), (7, b"bar")]
        raw = b"\x00\x00\x00foo\x00bar\x00\x00"
        for start, end in [(0, 12), (3, 6), (6, 7), (3, 10), (6, 12), (10, 12)]:
            self.assertEqual(trial._reference(marks, start, end),
                             hashlib.sha256(raw[start:end]).hexdigest())
        for start, end in [(4, 12), (3, 9)]:
            with self.assertRaises(RuntimeError):
                trial._reference(marks, start, end)

    def test_incomplete_or_oversized_read_fails(self):
        for raw in (b"", bytes(9), bytes(11)):
            with self.assertRaises(ValueError):
                list(trial._pages(lambda offset, count: raw, 10))

    def test_allocation_check_precedes_large_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(trial.os, "fstat") as stat:
                stat.return_value.st_blocks = trial.MAX_READ // trial.SECTOR
                with self.assertRaisesRegex(RuntimeError, "sparse"):
                    trial._check_sparse(Path(tmp))


class Publication(unittest.TestCase):
    """Small files isolate the publication logic from the large geometry."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.stage = self.folder / "partial"
        self.accepted = self.folder / "accepted"
        self.size = 16384
        self.raw = b"X" + bytes(self.size - 2) + b"Y"
        self.digest = hashlib.sha256(self.raw).hexdigest()
        self.enterContext(patch.object(trial, "SIZE", self.size))
        self.enterContext(patch.object(trial, "STEP", 6144))
        self.table = self.enterContext(patch.object(user_area, "_table",
                                                   return_value={"known_fixture_id": True}))

    def write(self, raw):
        self.stage.write_bytes(raw)
        self.stage.chmod(0o600)

    def test_reordered_catalog_sparse_zeros_and_exact_end(self):
        plan = (user_area.Piece(0, 7168, "piece.002"),
                user_area.Piece(7168, self.size, "piece.001"))
        self.enterContext(patch.dict(user_area.FORMATS, {"small": plan}))
        marks = [(0, b"X"), (self.size - 1, b"Y")]
        trial._inputs(self.folder, "small", marks)
        trial._replay(self.folder, [self.folder])
        self.assertFalse(self.accepted.exists())
        self.assertEqual(self.stage.read_bytes(), self.raw)
        trial._accept(self.folder, self.digest)
        self.assertFalse(self.stage.exists())
        self.assertEqual(self.accepted.read_bytes(), self.raw)
        self.assertEqual(self.accepted.stat().st_mode & 0o777, 0o600)

    def test_changed_last_byte_with_good_metadata(self):
        self.write(self.raw[:-1] + b"Z")
        with self.assertRaises(trial._Mismatch):
            trial._accept(self.folder, self.digest)
        self.table.assert_called_once()
        self.assertFalse(self.stage.exists())
        self.assertFalse(self.accepted.exists())

    def test_wrong_size_and_nonfixture_are_never_published(self):
        self.table.return_value = {"known_fixture_id": False}
        for raw in (self.raw[:-1], self.raw + b"!", self.raw):
            self.write(raw)
            with self.assertRaises((RuntimeError, ValueError)):
                trial._accept(self.folder, self.digest)
            self.assertFalse(self.stage.exists())
            self.assertFalse(self.accepted.exists())
        self.table.assert_called_once()

    def test_existing_publication_is_never_replaced(self):
        self.write(self.raw)
        self.accepted.write_bytes(b"previous")
        with self.assertRaises(FileExistsError):
            trial._accept(self.folder, self.digest)
        self.assertEqual(self.accepted.read_bytes(), b"previous")
        self.assertFalse(self.stage.exists())


@unittest.skipUnless(os.environ.get("ZERO_FULL_BACKUP_TEST") == "1",
                     "enable the full three-layout rehearsal with ZERO_FULL_BACKUP_TEST=1")
class Reassembly(unittest.TestCase):
    def test_three_full_size_layouts_and_final_payload_corruption(self):
        result = trial.run()
        self.assertEqual(result["simulation"], "passed")
        self.assertTrue(result["synthetic"])
        self.assertFalse(result["hardware_ready"])
        self.assertEqual(result["recovery"], "unverified")
        self.assertEqual(result["verified_backup_bytes"], 0)
        self.assertEqual(result["image_bytes"], 15_758_000_128)
        self.assertEqual(result["replayed_bytes"], result["image_bytes"])
        self.assertTrue(result["whole_digest_matched"])
        self.assertTrue(result["late_corruption_rejected"])
        self.assertFalse(result["published_on_failure"])
        self.assertEqual(result["formats"], {
            kind: dict(pieces=count, validated_bytes=result["image_bytes"],
                       replayed_bytes=result["image_bytes"], whole_digest_matched=True)
            for kind, count in (("whole", 1), ("split", 15), ("regions", 12))})
        self.assertNotRegex(json.dumps(result), r"[a-f0-9]{64}|/|mmcblk0")


if __name__ == "__main__":
    unittest.main()
