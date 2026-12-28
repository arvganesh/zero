"""Synthetic MAX20342 transaction fixtures. No emulator or device needed."""
import json
from pathlib import Path
import tempfile
import unittest

from . import detector_trace as audit
from .pmic_trial import transaction


TOUCH = transaction(0x38, 0xa3, 0x54) + transaction(0x38, 0x9f, 0x52)
REPORT = transaction(0x38, 1, *range(21))
REV = transaction(0x35, 0, 1)
ON = transaction(0x35, 7, 1, 0, 0x15, 0x20, 0x82)
OFF = transaction(0x35, 7, 2, 0, 0, 0, 0x80)


def power(external):
    return (transaction(0x4b, 0x67, 0x30) + transaction(0x4b, 0x68, external)
            + transaction(0x4b, 0x65, 0) + transaction(0x4b, 0x6c, 0)
            + transaction(0x4b, 0x8c, 0x0f, 0xa0) + transaction(0x4b, 0xa1, 0x0a, 0xf0))


class Detector(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "private-cable.log"

    def read(self, rows, expected=None):
        self.path.write_text("\n".join(rows) + "\n", encoding="ascii")
        return audit.validate(self.path, [True] if expected is None else expected)

    def test_cable_sequence_and_independent_pmic(self):
        rows = (TOUCH + power(0) + REV + ON + REPORT + REV + OFF + power(1)
                + REPORT + REV + ON)
        result = self.read(rows, [True, False, True])
        self.assertEqual(result, dict(samples=3, detector_reads=6, detector_rx_bytes=18,
                                      pmic_reads=12, touch_reports=2, data_writes=0,
                                      latch_reads=0, hardware_ready=False))
        self.assertNotIn(str(self.path), json.dumps(result))
        for expected in [[False, True, False], [True, False], [True, False, True, True]]:
            with self.subTest(expected=expected), self.assertRaises(RuntimeError):
                self.read(rows, expected)

    def test_explicit_detector_states(self):
        for expected in [[], [0], [1], [True, None], (True,), True]:
            with self.subTest(expected=expected), self.assertRaises(ValueError):
                self.read(TOUCH + REV + ON, expected)

    def test_never_clear_latches_or_cross_them(self):
        for pointer in range(1, 7):
            with self.subTest(pointer=pointer), self.assertRaises(RuntimeError):
                self.read(TOUCH + REV + transaction(0x35, pointer, 0) + ON)
        # One 12-byte read from zero also returns the desired status,
        # but it destroys the latched IRQ bytes between revision and status.
        with self.assertRaises(RuntimeError):
            self.read(TOUCH + transaction(0x35, 0, 1, *bytes(6), 1, 0, 0x15, 0x20, 0x82))

    def test_reject_extra_send_to_any_device(self):
        rows = TOUCH + REPORT + REV + ON + power(1)
        for i, row in enumerate(rows):
            if row.startswith("i2c_send "):
                with self.subTest(i=i), self.assertRaises(RuntimeError):
                    self.read(rows[:i] + [row] + rows[i:])
                with self.subTest(i=i), self.assertRaises(RuntimeError):
                    self.read(rows[:i] + [row.replace("i2c_send ", "i2c_send_async ")] + rows[i+1:])

    def test_reject_missing_events(self):
        rows = TOUCH + power(0) + REV + ON + REPORT
        for i in range(len(rows)):
            with self.subTest(i=i), self.assertRaises(RuntimeError):
                self.read(rows[:i] + rows[i+1:])

    def test_reject_altered_replies_and_wrong_order(self):
        for rows in (REV + ON, TOUCH + ON + REV, TOUCH + REV + REPORT + ON,
                     TOUCH + REV + ON + REV + OFF, TOUCH + REV + OFF,
                     TOUCH + transaction(0x35, 0, 2) + ON,
                     TOUCH + REV + transaction(0x35, 7, 1, 0, 0x15, 0x40, 0x82),
                     TOUCH + REV + transaction(0x35, 7, 1, 0, 0x15, 0x20, 0x80),
                     TOUCH + REV + ON + transaction(0x4d, 0x68, 1),
                     TOUCH + REV + ON + transaction(0x38, 0, *range(21)),
                     TOUCH + REV + ON + power(2), TOUCH + REV + ON + TOUCH):
            with self.subTest(length=len(rows)), self.assertRaises(RuntimeError):
                self.read(rows)

    def test_no_permissive_touch_bytes_or_leaked_trace_content(self):
        for bad in ("0xGG", "0xffff", "0x1", "private-value"):
            altered = [s.replace("data:0x14", f"data:{bad}") for s in REPORT]
            with self.subTest(bad=bad), self.assertRaises(RuntimeError) as cm:
                self.read(TOUCH + REV + ON + altered)
            self.assertNotIn(bad, str(cm.exception))
            self.assertNotIn(str(self.path), str(cm.exception))

    def test_corrupt_or_unexpected_trace_records(self):
        with self.assertRaises(RuntimeError) as missing:
            audit.validate(self.path, [True])
        self.assertNotIn(str(self.path), str(missing.exception))
        data = "\n".join(TOUCH + REV + ON).encode()
        for raw in (b"", data, data + b"\n\n", data + b"\nforeign\n",
                    data + b"\ni2c_ack\n", data + b"\ni2c_\xff\n",
                    data + b"\nmemory_region_ops_read\n", data + b"\ni2c_" + bytes(96) + b"\n"):
            self.path.write_bytes(raw)
            with self.subTest(size=len(raw)), self.assertRaises(RuntimeError):
                audit.validate(self.path, [True])
        with self.path.open("wb") as out:
            out.truncate(audit.MAX_BYTES + 1)
        with self.assertRaises(RuntimeError):
            audit.validate(self.path, [True])


if __name__ == "__main__":
    unittest.main()
