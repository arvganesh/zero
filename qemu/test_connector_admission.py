"""Offline descriptor mutations, plus opt-in saved-tree guest evidence."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from . import connector_admission as admission, ram_map, test_connector_map, test_usb_map


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Add a second slave to the synthetic connector fixture to exercise
        # the shared-bus address collision check independently of real media.
        source = test_connector_map.SOURCE.replace(
            "max20342@35 {", 'fp9967@26 { reg = <0x26>; }; max20342@35 {')
        cls.raw = test_usb_map.tree(source)

    def test_all_mutations_are_single_field_and_detected_on_host(self):
        initial = ram_map._nodes(self.raw)
        mutations = list(admission.cases(self.raw))
        self.assertEqual(len(mutations), 22)
        self.assertEqual(len({name for name, _ in mutations}), 22)
        self.assertEqual(len({tree for _, tree in mutations}), 22)
        for name, data in mutations:
            with self.subTest(name=name):
                self.assertEqual(len(self.raw), len(data))
                altered = ram_map._nodes(data)
                self.assertEqual(initial.keys(), altered.keys())
                self.assertEqual(sum(initial[node][key] != altered[node][key]
                                     for node in initial for key in initial[node]), 1)
                with self.assertRaises(ValueError):
                    admission._check(data)

    def test_damaged_baseline_cannot_establish_a_negative_control(self):
        for _, damaged in admission.cases(self.raw):
            with self.assertRaises(ValueError):
                next(admission.cases(damaged))


@unittest.skipUnless(Path("../pw7-diagnostics/live/hardware.dtb").is_file(),
                     "requires a local AO5 tree and amaro32")
class Guest(unittest.TestCase):
    def test_cable_reader_refuses_before_initialization(self):
        import amaro
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        atlas, _ = amaro.room.fonts(amaro.OUT)
        kernel = amaro.compile_micro("bellatrix-cable", atlas=atlas, offline=True)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "tree.dtb").write_bytes(amaro.LIVE_DTB.read_bytes())
            result = admission.run(folder, kernel)
            self.assertEqual(list(folder.iterdir()), [folder / "tree.dtb"])
            self.assertNotIn(tmp, json.dumps(result))
        self.assertEqual(result["reader_sha256"], hashlib.sha256(kernel).hexdigest())
        self.assertEqual(len(result["rejected"]), 22)
        self.assertEqual(set(result["rejected"].values()), {7})
        self.assertEqual(result["mmio_events"], 0)
        self.assertTrue(result["writable_image_unchanged"])
        self.assertFalse(result["hardware_ready"])


if __name__ == "__main__":
    unittest.main()
