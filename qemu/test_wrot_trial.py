"""Model a pending Bellatrix writeback completion on a diskless reader."""
import os
import sys
import unittest

from . import wrot_trial as trial


def event(address, value, *, read=False, peer=False):
    action = "read" if read else "write"
    cpu = -1 if peer else 0
    return (f"memory_region_ops_{action} cpu {cpu} mr 0x1 addr {address:#x} value {value:#x} "
            "size 4 name 'display'\n").encode()


def frame():
    return [event(0x1500a01c, 0, read=True), event(0x1400d00c, 1),
            event(0x1500a01c, 0, read=True), event(0x1400df08, 0x47400000),
            event(0x15007f00, 0x47000000), event(0x1500af00, 0x47400000),
            event(0x15001020, 1), event(0x1500a01c, 1, read=True),
            event(0x1500a01c, 1), event(0x15001020, 0), event(0x1500a01c, 0, read=True),
            event(0x14006000, 7), event(0x14004d50, 12), event(0x14004d50, 0),
            event(0x14004008, 0)]


REPLAY = [event(0x15001020, 1, peer=True), event(0x15001020, 0, peer=True),
          event(0x1500a01c, 1, read=True)]


class Evidence(unittest.TestCase):
    def test_both_irq_orders(self):
        data = frame()
        alt = data[:-3] + data[-1:] + data[-3:-1]
        trial.check_trace(b"".join((data + alt) * 2), "control")
        for case, count in (("open", 1), ("close", 2), ("wake", 3)):
            trial.check_trace(b"".join(data * count + REPLAY), case)
            trial.check_trace(b"".join(alt * count + REPLAY), case)

    def test_no_check_or_replay_can_be_omitted(self):
        rows = frame() + REPLAY
        for index in range(len(rows)):
            with self.subTest(index=index), self.assertRaises(ValueError):
                trial.check_trace(b"".join(rows[:index] + rows[index+1:]), "open")

    def test_premature_or_post_fault_writes(self):
        rows = frame() + REPLAY
        for index in (0, 1, len(rows) - 1, len(rows)):
            with self.subTest(index=index), self.assertRaises(ValueError):
                trial.check_trace(b"".join(rows[:index] + [event(0x1500af00, 1)] + rows[index:]), "open")
        for index in (0, 2, 12):
            wrong = rows.copy()
            wrong[index], wrong[index+1] = wrong[index+1], wrong[index]
            with self.subTest(order=index), self.assertRaises(ValueError):
                trial.check_trace(b"".join(wrong), "open")

    def test_wrong_completion_address_width_or_cpu(self):
        data = b"".join(frame() + REPLAY)
        for old, new in ((b"0x47400000", b"0x47000000"), (b"cpu -1", b"cpu 0"),
                         (b"0x1500a01c", b"0x1500a000"), (b"size 4", b"size 2"),
                         (b"value 0x0", b"value 0x1"), (b"cpu 0", b"cpu 1")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                trial.check_trace(data.replace(old, new, 1), "open")
        for name in ("control", "wake", "extra"):
            with self.assertRaises(ValueError):
                trial.check_trace(data, name)


@unittest.skipUnless(sys.platform == "darwin" and os.getenv("ZERO_BELLATRIX_QEMU"),
                     "requires local Bellatrix4 and the Mac font atlas")
class Bellatrix(unittest.TestCase):
    def test_stale_completion(self):
        result = trial.run(os.environ["ZERO_BELLATRIX_QEMU"])
        self.assertFalse(result["hardware_ready"])
        self.assertTrue(result["synthetic"])
        self.assertEqual(result["mmc_events"], 0)
        for key, count in (("control", 4), ("open", 1), ("close", 2), ("wake", 3)):
            case = result["cases"][key]
            self.assertEqual(case["confirmed"], count)
            self.assertIs(case["fault"], key != "control")
            self.assertIs(case["unchanged_after_fault"], None if key == "control" else True)


if __name__ == "__main__":
    unittest.main()
