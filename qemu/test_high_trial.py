"""Control the high reader rehearsal without using any private AO5 capture."""
import json
import mmap
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import handoff_trial, high_trial as trial, ram_map, ram_shelf
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS
from qemu.test_ram_map import IOMEM


class Evidence(unittest.TestCase):
    def test_rejects_changed_windows_and_faults(self):
        size = ram_map.RETAINED_START + ram_map.RETAINED_SIZE - trial.RAM
        with mmap.mmap(-1, size) as memory:
            seed = trial._seed(memory)
            self.assertTrue(memory[0] and memory[trial.LOW_END-trial.RAM-1])
            image = dict(segments=[dict(start=trial.ENTRY, end=trial.ENTRY + 8, file_size=4,
                                        offset=0, memory_size=8)])
            tree = ram_map.DTB - trial.RAM
            book = ram_map.SHELF_START - trial.RAM
            code = trial.ENTRY - trial.RAM

            def check_load():
                return trial._loaded(memory, seed, image, b"code", b"tree", b"book")

            with self.assertRaisesRegex(RuntimeError, "DTB"):
                check_load()
            memory[tree:tree+4] = b"tree"
            memory[book:book+4] = b"book"
            with self.assertRaisesRegex(RuntimeError, "ARM32"):
                check_load()
            memory[code:code+4] = b"code"
            memory[code+7] = 0xFF
            with self.assertRaisesRegex(RuntimeError, "ARM32"):
                check_load()
            memory[code+7] = 0
            memory[0] ^= 1
            with self.assertRaisesRegex(RuntimeError, "protected"):
                check_load()
            memory[0] ^= 1
            expected = check_load()
            for address in (trial.RAM, 0x40008000, 0x41480DF7, trial.LOW_END-1, ram_map.DTB,
                            trial.BASE, trial.ENTRY, ram_map.SHELF_START, ram_map.RETAINED_START,
                            trial.RAM+size-1):
                with self.subTest(address=hex(address)):
                    memory[address-trial.RAM] ^= 1
                    with self.assertRaisesRegex(RuntimeError, "protected"):
                        trial._check(memory, expected)
                    memory[address-trial.RAM] ^= 1
            magic = trial.fault_record.MAGIC
            struct.pack_into("<4I", memory, trial.FAULT, magic, 2, ~2 & 0xFFFFFFFF, ~magic & 0xFFFFFFFF)
            with self.assertRaisesRegex(RuntimeError, "terminal fault"):
                trial._check(memory, expected)

    def test_dma_and_card_activity(self):
        def line(at, value):
            return f"memory_region_ops_write cpu 0 mr 0x80 addr {at:#x} value {value:#x} size 4 name 'io'\n"
        img = line(0x1400DF08, 0x47000000)
        touch = line(0x1100019C, 0x47A01000) + line(0x110001A0, 0x47A01040)
        good = img + touch * 3
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / "trace"
            trace.write_text(good)
            trial._trace(trace, 1)
            for bad in (good + line(0x11230000, 0), good + line(0x11CD0000, 0),
                        good.replace("47000000", "41000000"), good.replace("47a0", "41a0"),
                        good + img, img + touch * 2, img):
                trace.write_text(bad)
                with self.assertRaises(RuntimeError):
                    trial._trace(trace, 1)

    def test_reservation_insertion(self):
        original = compile_tree(DTS)
        padded = bytearray(original + bytes([0xDC]) * 32)
        struct.pack_into(">I", padded, 4, len(padded))
        for tree in (original, bytes(padded)):
            changed = trial._reserved(tree, 0x47400000)
            self.assertEqual(len(changed), max(len(tree), len(original)+16))
            self.assertEqual(ram_map._nodes(changed), ram_map._nodes(tree))
            self.assertEqual(list(ram_map.reservations(changed)),
                             [(0x47400000, 4096), *ram_map.reservations(tree)])

    def test_rejection_requires_the_correct_stack(self):
        for high, sp in ((True, "46400000"), (False, "40400000")):
            stop = f"R00=00000007 R08=00000007 R12=5a455252 R13={sp}"
            handoff_trial.verify_stop(stop, 7, high=high)
            with self.assertRaisesRegex(RuntimeError, "stack"):
                handoff_trial.verify_stop(stop, 7, high=not high)


@unittest.skipUnless(sys.platform == "darwin" and shutil.which(amaro.QEMU),
                     "macOS reader and amaro32 simulator required")
class Guest(unittest.TestCase):
    def test_high_reader_and_reservations(self):
        _, metrics = amaro.room.fonts(amaro.OUT)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            work = root / "guest"
            shelf = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF[:1], metrics, root))
            result = trial.run(amaro.QEMU, compile_tree(DTS), IOMEM, shelf, work)
            self.assertEqual(list(work.iterdir()), [])
        self.assertNotIn("/", json.dumps(result))
        self.assertEqual(result["simulation"], "passed")
        self.assertFalse(result["hardware_ready"] or result["physical_ownership_verified"])
        self.assertEqual(result["protected_bank"], dict(start=0x40000000, end=0x43000000,
                                                        unchanged=True))
        self.assertEqual(result["entry"], 0x46008000)
        self.assertEqual(result["trampoline"], 0x46000000)
        self.assertEqual(result["screens"], 7)
        self.assertEqual(result["page"], 2)
        self.assertEqual(result["bookmarks"], 1)
        self.assertTrue(result["wake_restored"] and result["fault_record_clear"])
        self.assertEqual(result["kernel_overlaps"], [])
        self.assertEqual((result["drives"], result["mmc_events"], result["resets"]), (0, 0, 0))
        self.assertEqual(result["retained"], dict(start=0x49800000, end=0x49808000,
                                                  size=32768, unchanged=True))
        checks = result["admission"]
        self.assertTrue(checks["writable_image_unchanged"])
        self.assertEqual(checks["mmio_events"], 0)
        self.assertEqual(checks["code"], 7)
        self.assertEqual(checks["control_page"], 0x47E00000)
        self.assertCountEqual(checks["rejected"].values(),
                              (0x46000000, 0x46008000, 0x462FF000, 0x46300000, 0x46800000,
                               0x47000000, 0x47400000, 0x47A01000, 0x47DFF000,
                               0x49800000, 0x49807000))


if __name__ == "__main__":
    unittest.main()
