"""Independent checks of the volatile ARM loader and its recorded stock returns."""
import copy
import json
import mmap
import os
import unittest

from . import dispatch_return as trial, dispatch_image as image, test_dispatch_image as fixture


class Observer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.Dispatch.setUpClass()
        cls.inputs = fixture.Dispatch().inputs()
        cls.raw = image.pack(cls.inputs)

    def test_reject_after_any_source_change(self):
        with mmap.mmap(-1, 256 << 20) as memory:
            guest = trial.Dispatch(self.inputs, self.raw, bytes(65536), "header")
            self.assertEqual(guest.raw[511], 1)
            guest.stage(memory)
            guest.verify(memory, before=True)
            with self.assertRaises(RuntimeError):
                guest.verify(memory)
            trial._place(memory, trial.RECORD, trial._record(1))
            self.assertEqual(guest.verify(memory), 0)
            for address in (image.LOADER, image.BASE + image.SIZE - 1, trial.RECORD + 12,
                            image.ACTIVE + image.KERNEL_SIZE - 1, trial.ram_map.DTB,
                            trial.ram_map.SHELF_START, trial.ram_map.SHELF_START + (16 << 20) - 1):
                with self.subTest(address=address):
                    pos = address - trial.high.RAM
                    memory[pos] ^= 1
                    with self.assertRaises(RuntimeError):
                        guest.verify(memory)
                    memory[pos] ^= 1

    def test_exact_half_copy_and_fresh_destinations(self):
        with mmap.mmap(-1, 256 << 20) as memory:
            guest = trial.Dispatch(self.inputs, self.raw, bytes(65536), "cut_copy")
            guest.stage(memory)
            with self.assertRaises(RuntimeError):
                guest.stage(memory)
            trial._place(memory, trial.RECORD, trial._record(6))
            length = 0x180000
            pos = image.ACTIVE - trial.high.RAM
            for count in (0, length - 1, length, length + 1):
                memory[pos:pos + count] = self.raw[image.KERNEL_OFFSET:image.KERNEL_OFFSET + count]
                if count == length:
                    self.assertEqual(guest.verify(memory), length)
                else:
                    with self.assertRaises(RuntimeError):
                        guest.verify(memory)

    def test_corruption_sites_and_loader_variants(self):
        tree, shelf = self.inputs[2], self.inputs[-1]
        for name, idx in (("header", 511), ("kernel", 0x108000), ("tree", 0x80000 + len(tree) - 1),
                          ("shelf", 0x400000 + len(shelf) - 1)):
            damaged = bytearray(trial._parcel(self.raw, name, len(tree), len(shelf)))
            damaged[idx] ^= 1
            self.assertTrue(damaged == self.raw)
        for args in ((self.raw[:511],), (self.raw[:512], "unknown")):
            with self.assertRaises(ValueError):
                trial._loader(*args)
        with self.assertRaises(ValueError):
            trial._parcel(self.raw, "unknown", len(tree), len(shelf))

    def test_report(self):
        docs = trial.entry_audit.ROOT / "docs"
        report = json.loads((docs / "dispatch-return.json").read_bytes())
        control = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        reader = json.loads((docs / "boot-watch.json").read_bytes())["reader_sha256"]
        trial.check_result(report, control, reader)
        for key, value in (
                ("hardware_ready", True), ("host_selected", False), ("host_resets", 1),
                ("reader_entry", 0x40008000), ("loader_entry", 0x46000000), ("dtb_shortfall", 0),
                ("input_bytes", 1), ("reader_sha256", "1"*64), ("temporary_boot", "verified"),
                ("cases.header.observed.source_unchanged", False), ("cases.kernel.observed.code", 0),
                ("cases.tree.observed.copied", 1), ("cases.shelf.observed.parked_samples", 2),
                ("cases.bad_copy.observed.mailbox_ready", True), ("cases.cut_copy.observed.copied", 0x17ffff),
                ("cases.header.loader_sha256", "0"*64), ("cases.cut_copy.observed.pc", trial.high.ENTRY),
                ("cases.ready.frames", 0), ("cases.ready.timer.accepted", 0),
                ("cases.shelf.timer.decision_elapsed_ns", 1), ("cases.kernel.stock.base_unchanged", False),
                ("cases.tree.timer.pending_after_reset", True), ("cases.ready.io.guest_block_reads", 1),
                ("cases.header.io.msdc_mmio", 1), ("cases.bad_copy.watchdog_events", 0)):
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                altered = copy.deepcopy(report)
                obj = altered
                *parts, field = key.split(".")
                for part in parts:
                    obj = obj[part]
                obj[field] = value
                trial.check_result(altered, control, reader)

    @unittest.skipUnless(os.environ.get("ZERO_TEST_DISPATCH") == "1" and os.environ.get("ZERO_WATCH_QEMU"),
                         "needs the private Bellatrix4 build and local stock inputs")
    def test_replay(self):
        report = trial.run(os.environ["ZERO_WATCH_QEMU"])
        self.assertEqual(set(report["cases"]), set(trial.CASES))


if __name__ == "__main__":
    unittest.main()
