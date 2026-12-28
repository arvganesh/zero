"""Exercise pre-MMU rejection of incorrect descriptors without a physical device."""
import hashlib
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import high_isolation, ram_shelf
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS, records
from qemu.test_ram_map import IOMEM


@unittest.skipUnless(sys.platform == "darwin" and shutil.which(amaro.QEMU),
                     "macOS reader and amaro32 simulator required")
class Guest(unittest.TestCase):
    def test_guest_rejects_invalid_tables_before_mmio(self):
        atlas, _ = amaro.room.fonts(amaro.OUT)
        normal = amaro.compile_micro("high-ram", atlas=atlas, offline=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            result = high_isolation.run(amaro.QEMU, compile_tree(DTS), IOMEM,
                                        ram_shelf.pack(records()), Path(tmp))
            self.assertEqual(list(Path(tmp).iterdir()), [])
        self.assertEqual(result["simulation"], "passed")
        self.assertFalse(result["hardware_ready"])
        self.assertTrue(result["first_bank_unchanged"])
        self.assertEqual(result["reader_sha256"], hashlib.sha256(normal).hexdigest())
        self.assertNotEqual(result["reader_sha256"], result["diagnostic_sha256"])
        self.assertEqual(result["control"], "read, sleep, wake, exit")
        self.assertEqual(result["rejected_mmio_events"], 0)
        self.assertEqual(result["rejected"], dict.fromkeys((
            "reader_old_stack", "hash_low_last_block", "panel_old_staging", "input_old_touch",
            "input_low_tail", "reader_shelf_writable", "reader_spare_root", "hash_foreign_table",
            "hash_frame_alias", "panel_device_alias", "input_serial_alias", "input_i2c_alias",
            "reader_retained_storage", "panel_bad_parent", "input_touch_cached",
            "journal_cached", "journal_executable", "journal_shelf_alias", "journal_overrun",
            "journal_peer", "journal_block"), 10))


if __name__ == "__main__":
    unittest.main()
