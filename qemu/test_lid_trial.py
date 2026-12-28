"""Reject incomplete wake and shared-interrupt evidence offline."""
import json
from pathlib import Path
import unittest

from . import lid_trial as trial
from .test_wrot_trial import event


HALL, TOUCH = 1 << 14, 1 << 15
GPIO, EINT = 0x10005000, 0x1000b000


def trace():
    both = HALL | TOUCH
    init = [(0xc0, TOUCH), (0xc0, HALL), (0x400, HALL), (0x180, HALL),
            (0x400, both), (0x1c0, TOUCH), (0x380, TOUCH)]
    rows = [event(EINT + offset, bits) for offset, bits in init]
    for index in range(7):
        high = index % 2
        if index:
            rows += [event(EINT + 0x100, both), event(EINT + 0xc0, both), event(EINT, HALL, read=True)]
        rows += [event(GPIO, high * HALL, read=True),
                 event(EINT + (0x380 if high else 0x340), HALL), event(EINT + 0x40, HALL)]
    rows += [event(EINT + 0x100, both), event(EINT + 0xc0, both), event(EINT + 0x40, TOUCH)] * 4
    return rows


class Route(unittest.TestCase):
    def test_complete(self):
        rows = trace()
        self.assertEqual(trial._route(b"".join(rows)),
                         dict(gpio_writes=0, hall_interrupts=6, touch_reports=4, shared_waits=10))
        for i in range(len(rows)):
            with self.subTest(omitted=i), self.assertRaises(ValueError):
                trial._route(b"".join(rows[:i] + rows[i+1:]))

    def test_unowned_access(self):
        raw = b"".join(trace())
        for row in (event(GPIO, 0), event(GPIO + 4, 0, read=True), event(EINT + 0x40, HALL | TOUCH),
                    event(EINT, 0, read=True, peer=True), event(EINT, 0, read=True).replace(b"size 4", b"size 1")):
            with self.subTest(row=row), self.assertRaises(ValueError):
                trial._route(raw + row)

    def test_report(self):
        raw = (Path(__file__).resolve().parents[1] / "docs/lid-trial.json").read_bytes()
        trial.check_result(json.loads(raw))
        for key, value in (("physical_wake_verified", True), ("hardware_ready", True),
                           ("normal_ns", 249999999), ("recent_ns", 2999999999), ("mmc_events", 1),
                           ("route.shared_waits", 9), ("route.gpio_writes", 1), ("admission.mmio_events", 1),
                           ("admission.rejected.polarity", 0), ("admission.writable_image_unchanged", False)):
            doc = row = json.loads(raw)
            *prefix, leaf = key.split(".")
            for part in prefix:
                row = row[part]
            row[leaf] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                trial.check_result(doc)
