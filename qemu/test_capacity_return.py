"""Saved geometry, emulator configuration and both return paths, offline."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import build_capacity as builder, capacity_return as trial, stock_geometry as stock
from .test_stock_geometry import START


class Capacity(unittest.TestCase):
    def test_qom_requires_one_in_memory_card_of_expected_capacity(self):
        def query(count=1, size=4 << 20, memory=True, expected=4):
            def qmp(cmd, path, **kw):
                if cmd == "qom-list":
                    self.assertEqual(path, "/machine/unattached")
                    return [dict(name="card", type="child<emmc>")] * count + [dict(name="x", type="child<sd>")]
                self.assertEqual((cmd, path), ("qom-get", "/machine/unattached/card"))
                return {"boot-partition-size": size, "boot-partitions-in-memory": memory}[kw["property"]]
            return stock._boot_model(qmp, expected)
        self.assertEqual(query(), dict(boot_area_bytes=4194304, in_memory=True))
        self.assertEqual(query(expected=8, size=8 << 20)["boot_area_bytes"], 8388608)
        for options in (dict(count=0), dict(count=2), dict(memory=1), dict(memory=False), dict(size=8 << 20),
                        dict(expected=8), dict(expected=1, size=1 << 20), dict(expected=4.0)):
            with self.subTest(options=options), self.assertRaises(RuntimeError):
                query(**options)

    def test_linux_requires_two_exact_sizes(self):
        original = START + stock.LOOP + b"\n" + stock.MOUNT
        small = original.replace(b"8.00 MiB", b"4.00 MiB")
        info = stock._serial(small, True, boot_mib=4)
        self.assertEqual(info.pop("linux_boot_areas"), [4194304, 4194304])
        self.assertEqual(info, stock._serial(original, True))
        for wrong in (original, original.replace(b"8.00", b"4.00", 1),
                      small.replace(b"4.00 MiB", b"8.00 MiB", 1), small.replace(b"4.00 MiB", b"4.01 MiB"),
                      small.replace(b"boot1:", b"boot0:"), small.replace(b"4.00 MiB", b"4x00 MiB")):
            with self.assertRaises(RuntimeError):
                stock._serial(wrong, True, boot_mib=4)
        for wrong in (4.0, True, 1, 16):
            with self.assertRaises(ValueError):
                stock._serial(small, True, boot_mib=wrong)

    def test_private_builder_requires_exact_controller_and_board(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            model = root / "src" / builder.build_watch.BOARD
            controller = root / "src" / builder.SD
            for f in model, controller:
                f.parent.mkdir(parents=True, exist_ok=True)
            template = 'qdev_prop_set_bit(card, "boot-partitions-in-memory", true);\n' + builder.ORIGINAL
            controller.write_bytes(b"fixture")
            with patch.object(builder.build_power, "prepare", return_value=root / "build"), \
                    patch.object(builder, "EXPECTED", hashlib.sha256(b"fixture").hexdigest()):
                model.write_text(template)
                self.assertEqual(builder.prepare(root, root), root / "build")
                self.assertEqual(model.read_text(), template.replace(builder.ORIGINAL, "4 * MiB"))
                for bad in (template + builder.ORIGINAL, template.replace("true", "false"), "changed"):
                    model.write_text(bad)
                    with self.assertRaises(ValueError):
                        builder.prepare(root, root)
                    self.assertEqual(model.read_text(), bad)
                model.write_text(template)
                controller.write_bytes(b"other")
                with self.assertRaises(ValueError):
                    builder.prepare(root, root)
                self.assertEqual(model.read_text(), template)

    def test_report(self):
        docs = Path(__file__).resolve().parents[1] / "docs"
        report = json.loads((docs / "capacity-return.json").read_bytes())
        previous = json.loads((docs / "dispatch-return.json").read_bytes())
        baseline = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        trial.check_result(report, previous, baseline)
        for path, value in (("hardware_ready", True), ("physical_boot_image_used", True),
                            ("physical_ownership_verified", True), ("host_resets", 1),
                            ("saved_geometry.area_sectors", [8192, 16384]), ("saved_geometry.read_only", [1, 1]),
                            ("linux_boot_areas", [4194304, 8388608]), ("control.dm0_mounted", False),
                            ("ready.boot_model.boot_area_bytes", 8388608), ("ready.frames", 0),
                            ("ready.timer.accepted", 0), ("ready.observed.copied", 0),
                            ("ready.io.msdc_mmio", 1), ("ready.stock.overlay_write_partitions", [1]),
                            ("interrupted.boot_model.in_memory", False), ("interrupted.watchdog_events", 0),
                            ("interrupted.loader_sha256", "bad"), ("interrupted.copied.kernel", [0, 0]),
                            ("interrupted.timer.expirations", 0), ("interrupted.host_wait_ms", 210001)):
            changed = copy.deepcopy(report)
            obj = changed
            *keys, field = path.split(".")
            for key in keys:
                obj = obj[key]
            obj[field] = value
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                trial.check_result(changed, previous, baseline)

    @unittest.skipUnless(os.environ.get("ZERO_TEST_CAPACITY") == "1" and os.environ.get("ZERO_CAPACITY_QEMU"),
                         "needs the local capacity model and private inputs")
    def test_replay(self):
        self.assertEqual(trial.run(os.environ["ZERO_CAPACITY_QEMU"])["linux_boot_areas"], [4194304] * 2)


if __name__ == "__main__":
    unittest.main()
