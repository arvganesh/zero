"""Archive-level checks. These do not require QEMU or a network."""
from __future__ import annotations

import csv
import hashlib
import json
import unittest
from pathlib import Path

import run


class MeasurementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = Path("benchmarks/transport")
        cls.data = json.loads((cls.archive / "summary.json").read_text())

    def test_logged_rows_rebuild_summary(self):
        rows = []
        probes = []
        digests = {}
        guests = ["micro", "linux", "futex"]
        for i in range(self.data["boots"]):
            offset = i % len(guests)
            for guest in guests[offset:] + guests[:offset]:
                text = (self.archive / f"{guest}-{i+1}.txt").read_text()
                self.assertIn(f"DONE {guest}", text)
                cases, tests = run.parse(text, legacy_transport=True)
                for r in cases:
                    self.assertEqual(digests.setdefault(r["trace"], r["digest"]), r["digest"])
                for collection, results in [(rows, cases), (probes, tests)]:
                    collection.extend(dict(boot=i+1, guest=guest, **r) for r in results)
        self.assertEqual(digests["mixed"], "65d9b56886c293e1")
        self.assertEqual(len(rows) * 240, 159840)
        self.assertEqual(list(run.summary(rows, ["guest", "trace", "bpp", "slots", "mode"])), self.data["cases"])
        self.assertEqual(list(run.summary(probes, ["guest", "op"])), self.data["probes"])
        for file, entries in (("cases.csv",rows),("probes.csv",probes)):
            with (self.archive / file).open() as f:
                self.assertEqual(list(csv.DictReader(f)),[{k:str(v) for k,v in r.items()} for r in entries])

    def test_guest_provenance(self):
        # Updating guest code requires a new report or documenting a snapshot.
        for file, digest in self.data["source"].items():
            snapshot = Path("benchmarks/pre-epd") / file
            source = snapshot if snapshot.is_file() else Path(file)
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), digest, file)

    def test_malformed_or_duplicate_measurements_fail(self):
        raw=(self.archive/'micro-1.txt').read_text()
        first=next(line for line in raw.splitlines() if line.startswith('RESULT'))
        for bad in [raw.replace(first, ""),raw+"\n"+first,raw.replace("turns=240", "turns=241")]:
            with self.assertRaises(ValueError):
                run.parse(bad, legacy_transport=True)

    def test_smart_policy_regression(self):
        for r in self.data["cases"]:
            if r["mode"]!="smart":
                continue
            if r["trace"]=="mixed":
                self.assertGreaterEqual(r["hits"], 204)
                self.assertLessEqual(r["renders"], 211)
            if r["trace"]=="jump":
                self.assertEqual(r["predicted"], 0)
            if r["trace"] in {"reverse","forward"}:
                self.assertEqual(r["hits"],240)

if __name__ == '__main__':
    unittest.main()
