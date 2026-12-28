"""Reject spurious transactions, mislabeled virtual power and incorrect screen changes."""
import os
from pathlib import Path
import tempfile
import unittest

from qemu import pmic_trial as trial

DMA_EVIDENCE = dict(tx=0x41a02000, rx=0x41a02040, arms=18, stops=18, rx_bytes=24)


def access(op, address, value):
    dma = 0x11000000 <= address < 0x11001000
    return (f"memory_region_ops_{op} cpu 0 mr 0x123 addr {address:#x} value {value:#x} "
            f"size {4 if dma else 2} name 'mtk-i2c{'.dma' if dma else ''}'")


def synthetic():
    return [event if isinstance(event, str) else access(*event) for event in trial._expected()]


class Evidence(unittest.TestCase):
    def test_strict_trace(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "trace"
            data = "\n".join(synthetic())
            path.write_text(data)
            self.assertEqual(trial.bus_check(path), DMA_EVIDENCE)
            pointer = "i2c_send send(addr:0x4b) data:0x67"
            for bad in (data.replace(pointer, pointer+"\n"+pointer, 1),
                        data.replace("i2c_send ", "i2c_send_async "),
                        data.replace("data:0x67", "data:0x68"),
                        data.replace("data:0x01", "data:0x00"),
                        data.replace("0x4b", "0x4d"), data + "\n" + access("read", 0x11230004, 0),
                        data.replace("data:0x6c", "data:0x6d"),
                        data.replace("data:0xa1", "data:0xa3"),
                        data.replace("data:0xf0", "data:0xff"),
                        data.replace("data:0xa0", "data:0x0f"), data[:-5], "",
                        "\n".join(row for row in synthetic() if row.startswith("i2c_"))):
                path.write_text(bad)
                with self.assertRaises(RuntimeError):
                    trial.bus_check(path)

    def test_dma_ownership_width_and_length(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "trace"
            data = "\n".join(synthetic())
            for old, new in (
                ("0x41a02000", "0x41a000c0"), ("0x41a02040", "0x41a00100"),
                ("0x41a02040", "0x41a02000"), ("0x41a02000", "0x41a01000"),
                ("0x41a01040", "0x41a02040"), ("0x11000108", "0x11000188"),
                ("0x11000154 value 0x0", "0x11000154 value 0x1"),
                ("0x11000158 value 0x0", "0x11000158 value 0x1"),
                ("0x10019004 value 0x96", "0x10019004 value 0x97"),
                ("0x1001906c value 0x2", "0x1001906c value 0x1"),
                ("0x11000124 value 0x1", "0x11000124 value 0x2"),
                ("0x11000128 value 0x2", "0x11000128 value 0x1"),
                ("0x1001900c value 0x1", "0x1001900c value 0x3"),
                ("0x41a02000 size 4", "0x41a02000 size 2"),
                ("cpu 0", "cpu 1"), ("mtk-i2c.dma", "mtk-i2c"),
            ):
                with self.subTest(field=old, changed=new):
                    self.assertIn(old, data)
                    path.write_text(data.replace(old, new, 1))
                    with self.assertRaises(RuntimeError):
                        trial.bus_check(path)

    def test_missing_duplicate_stray_and_out_of_order(self):
        rows = synthetic()
        arm = rows.index(access("write", 0x11000108, 1))
        start = rows.index(access("write", 0x10019024, 1))
        stop = rows.index(access("write", 0x11000108, 0))
        self.assertLess(arm, start)
        self.assertLess(start, stop)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "trace"
            for index in (arm, start, stop, stop + 1, len(rows) - 1):
                with self.subTest(index=index):
                    swapped = rows.copy()
                    swapped[index-1], swapped[index] = rows[index], rows[index-1]
                    missing = rows[:index] + rows[index+1:]
                    duplicate = rows[:index+1] + rows[index:]
                    for bad in (swapped, missing, duplicate):
                        path.write_text("\n".join(bad))
                        with self.assertRaises(RuntimeError):
                            trial.bus_check(path)
            for address in (0x11000088, 0x11000108, 0x11000188, 0x11007024, 0x1001e024):
                path.write_text("\n".join(rows + [access("write", address, 1)]))
                with self.subTest(address=address), self.assertRaises(RuntimeError):
                    trial.bus_check(path)

    def test_status_band(self):
        before = bytes(trial.cross_display.SIZE)
        connected = bytearray(before)
        connected[1330*1272] = 1
        trial.check_frames([before, connected, before])
        for frames in ([before]*3, [before, connected, connected], [before, connected[:-1], before]):
            with self.assertRaises(RuntimeError):
                trial.check_frames(frames)
        connected[42] = 1
        with self.assertRaises(RuntimeError):
            trial.check_frames([before, connected, before])


@unittest.skipUnless(os.getenv("ZERO_BELLATRIX_QEMU"), "requires independent Bellatrix4 virtual board")
class VirtualBattery(unittest.TestCase):
    def test_connect_disconnect(self):
        import amaro
        amaro.OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            report = trial.run(Path(tmp), Path(os.environ["ZERO_BELLATRIX_QEMU"]))
            self.assertFalse(report["hardware_ready"])
            self.assertEqual(report["external"], [False, True, False])
            self.assertEqual(report["mode"], "Discharging")
            self.assertEqual(report["pmic_reads"], 18)
            startup = report["admission"]
            self.assertEqual(startup["reader_sha256"], report["kernel_sha256"])
            self.assertEqual(len(startup["rejected"]), 12)
            self.assertEqual(set(startup["rejected"].values()), {7})
            self.assertEqual(startup["mmio_events"], 0)
            self.assertTrue(startup["writable_image_unchanged"])
            self.assertFalse(startup["hardware_ready"])
            self.assertEqual(report["temperature_deci_c"], 250)
            self.assertEqual(report["pmic_dma"], DMA_EVIDENCE)
            self.assertEqual(report["pmic_data_writes"], 0)
            self.assertEqual(report["mmc_events"], 0)
            self.assertFalse(list(Path(tmp).glob("*.img")))


if __name__ == "__main__":
    unittest.main()
