"""Exercise the evidence parser and synthetic disk without any physical I/O."""
import hashlib
import json
import os
import unittest

from . import compact_trial as trial


LINES = [
    b"BEGIN-AO5", b"DENIED-AO5", b"AO5 metadata checks passed. No partition bytes read.",
    b"Complete. Verify all five files independently on the Mac.",
    b"mmcblk0.head.img: OK", b"mmcblk0p1.img: OK", b"mmcblk0p2.img: OK",
    b"mmcblk0.tail.img: OK", b"PASS-AO5",
]


class CompactTrial(unittest.TestCase):
    def test_requires_unique_ordered_evidence(self):
        trial._verify(b"\r\n".join(LINES))
        for i, line in enumerate(LINES):
            for wrong in (LINES[:i]+LINES[i+1:], LINES+[line], list(reversed(LINES))):
                with self.assertRaises(RuntimeError):
                    trial._verify(b"\n".join(wrong))
        for error in (b"Kernel panic", b"Stopped because current user cannot read disk"):
            with self.assertRaises(RuntimeError):
                trial._verify(b"\n".join(LINES+[error]))

    def test_virtual_paths(self):
        script = trial._script()
        for path in (b"/dev/mmc", b"/sys/block", b"/mnt/us", b"/proc/mounts", b"/sys/firmware"):
            self.assertNotIn(path, script)
        self.assertIn(b"disk=/test/card", script)
        self.assertIn(b"shared=/test/shared", script)

    def test_generated_sectors_match_independent_layout(self):
        files = trial._inputs()
        expected = [
            ("mmcblk0.head.img", 0, 2048),
            ("mmcblk0p1.img", 2048, 28672),
            ("mmcblk0p2.img", 28672, 45056),
            ("mmcblk0.tail.img", 30777311, 30777344),
        ]
        pages = {int(k.split("-")[-1]): v for k, v in files.items() if k.startswith("fixture/page-")}
        sums = []
        for name, begin, end in expected:
            data = bytearray((end-begin)*512)
            for sector in list(pages):
                if begin <= sector < end:
                    chunk = pages.pop(sector)
                    offset = (sector-begin)*512
                    self.assertLessEqual(offset+len(chunk), len(data))
                    data[offset:offset+len(chunk)] = chunk
            self.assertTrue(any(data[:512]))
            self.assertTrue(any(data[-512:]))
            sums.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
        self.assertFalse(pages)
        self.assertEqual(files["fixture/expected"], "".join(sums).encode())

    @unittest.skipUnless(os.environ.get("ZERO_TEST_COMPACT") == "1", "needs archived ARM32 tools and QEMU")
    def test_live_guest(self):
        saved = json.loads((trial.ROOT / "docs/compact-trial.json").read_bytes())
        self.assertEqual(trial.run(), saved)


if __name__ == "__main__":
    unittest.main()
