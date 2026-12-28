"""Loss, repair and readback checks using only generated files and traces."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from qemu import stock_repair as trial
from qemu.test_stock_geometry import io, ENTRY, SETUP

REFUSAL = b"U-Boot 2019.04-test\ninvalid fdt header\r\n"
READ = io(trial.P1.start)


class Loss(unittest.TestCase):
    def test_explicit_refusal_plus_kernel_header_read(self):
        result = trial._failure(REFUSAL, SETUP + io(512) + READ)
        self.assertTrue(result["header_rejected"])
        self.assertEqual(result["kernel_sector_reads"], 1)
        self.assertFalse(result["linux_entry_observed"])
        for log in (b"", REFUSAL * 2, b"invalid fdt header\nU-Boot 2019.04-test\n",
                    REFUSAL + b"Starting kernel ...", REFUSAL + b"Linux version ",
                    b"U-Boot 2019.04-test\ninvalid fdt image\n", REFUSAL + trial.stock.MOUNT,
                    REFUSAL + trial.stock.LOOP):
            with self.assertRaises(RuntimeError):
                trial._failure(log, SETUP + READ)

    def test_missing_or_contradictory_io(self):
        for trace in (b"", READ, SETUP, SETUP + io(trial.P1.start - 512),
                      SETUP + READ + ENTRY, SETUP + READ + b"blk_co_preadv corrupt\n",
                      SETUP + READ + io(0, write=True), SETUP + READ + io(trial.SIZE),
                      SETUP + READ + io(512, handle=4), SETUP + READ[:-1],
                      SETUP + io(trial.P1.start, 1024), SETUP + io(trial.P1.start - 512, 1024),
                      SETUP + READ + io(trial.P1.end - 512), SETUP + io(trial.P1.start, 0),
                      SETUP + io(trial.P1.start + 1)):
            with self.subTest(trace=trace[-100:]), self.assertRaises(RuntimeError):
                trial._failure(REFUSAL, trace)

    def test_sparse_copy_excludes_partition_and_preserves_neighbors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, dst = root / "original", root / "copy"
            # Unaligned boundaries challenge the first and last allocated blocks.
            with src.open("xb") as out:
                out.write(b"a" * 20000)
                out.seek(99999)
                out.write(b"z" * 20000)
            with src.open("rb") as source, dst.open("xb") as output:
                output.truncate(119999)
                for lo, hi in ((0, 17003), (101021, 119999)):
                    trial._copy_span(source.fileno(), output, lo, hi)
            self.assertEqual(dst.read_bytes(), b"a" * 17003 + bytes(101021 - 17003)
                             + b"z" * (119999 - 101021))

    def test_backup_integrity_covers_bytes_after_image(self):
        valid = b"image" + bytes(trial.P1.size - 5)
        image = (5, hashlib.sha256(b"image").hexdigest())
        digest = hashlib.sha256(valid).digest()
        damaged = valid[:-1] + b"\x01"
        with patch.dict(trial.stock.INPUTS, {"boot.img": image}), \
                patch.object(trial, "_inspect", return_value=dict(status="matched", fit_bytes=5)):
            trial._validate_backup(valid, digest)
            for bad, receipt in ((damaged, digest), (damaged, hashlib.sha256(damaged).digest()),
                                 (b"image", digest), (valid, bytes(32))):
                with self.assertRaises(ValueError):
                    trial._validate_backup(bad, receipt)

    def test_short_input_is_refused_before_copying(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                trial._new_disk(root, root / "missing", b"")
            self.assertFalse(list(root.iterdir()))


@unittest.skipUnless(os.getenv("ZERO_TEST_STOCK_REPAIR") == "1" and os.getenv("ZERO_BELLATRIX_QEMU"),
                     "requires the local release and a synthetic disk on Bellatrix4")
class Repair(unittest.TestCase):
    def test_entire_repair(self):
        result = trial.run(os.environ["ZERO_BELLATRIX_QEMU"])
        self.assertEqual(result["recovery"], "unverified")
        self.assertFalse(result["hardware_ready"])
        self.assertEqual(result["verified_backup_bytes"], 0)
        self.assertTrue(result["failure"]["header_rejected"])
        self.assertTrue(result["whole_readback_matched_before_boot"])
        self.assertTrue(result["restored"]["dm0_mounted"])
        self.assertEqual(result["restored"]["user_store"], "mounted")


if __name__ == "__main__":
    unittest.main()
