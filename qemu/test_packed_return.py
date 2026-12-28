"""Check the compressed disk rehearsal without firmware or private data."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest

from . import packed_return as trial


class Packed(unittest.TestCase):
    def test_exact_sparse_reassembly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture"
            chunks = [bytes(31), b"ab", bytes(22), b"cd", bytes(512)]
            expected = b"".join(chunks)
            with path.open("xb") as stream:
                trial._sparse(stream, chunks, len(expected))
            self.assertEqual(path.read_bytes(), expected)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            for n, blocks in enumerate((chunks[:-1], chunks + [b"a"], [b""] + chunks)):
                with (Path(tmp) / str(n)).open("xb") as stream, self.assertRaises(RuntimeError):
                    trial._sparse(stream, blocks, len(expected))

    def test_saved_evidence(self):
        docs = Path(__file__).resolve().parents[1] / "docs"
        saved = json.loads((docs / "packed-return.json").read_bytes())
        control = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        trial.check_result(saved, control)
        for field, value in (("host_rebuilt", False), ("synthetic", False), ("verified_backup_bytes", 1),
                             ("hardware_ready", True), ("recovery", "verified"), ("temporary_boot", "verified"),
                             ("physical_boot_image_used", True), ("original_removed_before_rebuild", False),
                             ("user_area_bytes", 0), ("compressed_payload_bytes", 0), ("partial_sets", 15),
                             ("gzip_pieces", 14), ("raw_pieces_present_at_once", 2),
                             ("synthetic_marked_partitions", [10]), ("whole_digest_matched", False),
                             ("gpt_copies_checked", 1), ("region_receipts_matched", 11),
                             ("stock.base_unchanged", False), ("stock.overlay_write_partitions", [1, 10]),
                             ("stock.dm0_mounted", False), ("stock.linux_boot_areas", [8388608] * 2)):
            result = copy.deepcopy(saved)
            obj = result
            if field.startswith("stock."):
                obj = result["stock"]
            obj[field.split(".")[-1]] = value
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                trial.check_result(result, control)

    @unittest.skipUnless(os.environ.get("ZERO_TEST_PACKED") == "1" and os.environ.get("ZERO_CAPACITY_QEMU"),
                         "needs the private simulator and archived release")
    def test_replay(self):
        self.assertTrue(trial.run(os.environ["ZERO_CAPACITY_QEMU"])["whole_digest_matched"])


if __name__ == "__main__":
    unittest.main()
