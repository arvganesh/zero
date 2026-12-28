"""Check the terminal fault rehearsal on a diskless ARM32 reader."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import fault_trial


class RehearsalGuards(unittest.TestCase):
    def test_source_changes_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "example.rs"
            for text in ("missing", "call(); call();"):
                source.write_text(text)
                with self.assertRaises(RuntimeError):
                    fault_trial._replace(source, "call();", "test();")
                self.assertEqual(source.read_text(), text)

    def test_missing_or_unexpected_output(self):
        serial = (b"PASS RAM shelf records=12\n"
                  b"INKSAVE1 0 1 1 0 0 0\nROOM Home page=1 size=1\n"
                  b"INKSAVE1 0 1 1 1 0 0\nROOM Read page=1 size=1\nFAULT-ARMED\n")
        for invalid in (serial[:-1], serial.replace(b"INKSAVE1", b"missing"),
                        serial + b"INKSAVE1 0 2 1 1 0 0\n", serial + b"ROOM Read page=2\n",
                        serial + b"DONE micro\n", serial + b"private"):
            with self.subTest(invalid=invalid), self.assertRaises(RuntimeError) as error:
                fault_trial._progress(invalid, True, None)
            self.assertNotIn("private", str(error.exception))


@unittest.skipUnless(sys.platform == "darwin" and amaro.LIVE_DTB.is_file(), "Mac and saved AO5 DTB required")
class TerminalFaults(unittest.TestCase):
    def test_injected_faults_despite_clean_process_exit(self):
        result = fault_trial.run()
        self.assertEqual(result["simulation"], "passed")
        self.assertFalse(result["hardware_ready"])
        self.assertNotEqual(result["reader_sha256"], result["diagnostic_sha256"])
        for key in ("reader_sha256", "diagnostic_sha256"):
            self.assertRegex(result[key], "^[0-9a-f]{64}$")
        self.assertNotRegex(json.dumps(result), r"/|INKSAVE|FAULT-ARMED|[0-9a-f]{65}")
        faults = {"reader_udf": ("reader", 2), "reader_svc": ("reader", 5),
                  "kernel_udf": ("kernel", 2), "uart_timeout": ("kernel", 7),
                  "panel_exhaustion": ("panel", 2)}
        cases = result["cases"]
        self.assertEqual(set(cases), {"baseline", "diagnostic_control", *faults})
        for name, case in cases.items():
            with self.subTest(name=name):
                self.assertEqual(case["exit_status"], 0)
                self.assertEqual(case["host_rejected"], name in faults)
                record = case["record"]
                if name in faults:
                    self.assertEqual((record["task"], record["code"]), faults[name])
                    self.assertEqual(record["generation"], 3 if name == "panel_exhaustion" else 0)
                    self.assertEqual(case["final_page"], 1)
                else:
                    self.assertIsNone(record)
                    self.assertEqual(case["final_page"], 2)


if __name__ == "__main__":
    unittest.main()
