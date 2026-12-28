"""A confirm action must be distinct from sleep, cancellation and ordinary quit."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from . import guest_return as trial
from .test_guest_trace import RESET, SETUP, START, FRAME, TOUCH
from .test_stock_geometry import START as LINUX


ROOT = Path(__file__).resolve().parents[1]
EVENT = {"event": "RESET", "data": {"guest": True, "reason": "guest-reset"}}
PROMPT = b"RETURN confirm\n"
ABORT = b"RETURN cancelled\n"
ZERO = (b"PASS ARM32 SVC\n" + PROMPT + ABORT + PROMPT + b"POWER resumed\n"
        + ABORT + PROMPT + trial.CONFIRMED)
BOOT = LINUX + trial.stock.LOOP + b"\n" + trial.stock.MOUNT
OFF = RESET.replace(b"84000009", b"84000008")
QUIT = SETUP + START + TOUCH * 4 + FRAME * 2 + OFF + trial.SHUTDOWN


class GuestReturn(unittest.TestCase):
    def test_reader_touch_logic(self):
        with tempfile.TemporaryDirectory() as tmp:
            program = Path(tmp) / "gesture-tests"
            subprocess.run(["rustc", "--edition", "2024", "-Dwarnings", "--test", "-", "-o", program],
                           input=b'#[path = "src/bin/return_gesture.rs"] mod gesture;\n', cwd=ROOT, check=True)
            subprocess.run([program], check=True, timeout=10)

    def test_reset_is_guest_only_and_requires_confirm(self):
        mon = trial.Monitor.__new__(trial.Monitor)
        mon.resets = 0
        with self.assertRaises(RuntimeError):
            mon.command("system_reset")
        with self.assertRaises(RuntimeError):
            mon.event(EVENT)
        mon.armed = True
        for bad in ({"guest": False, "reason": "host-qmp-system-reset"},
                    {"guest": True, "reason": "guest-shutdown"}, {}, {"guest": True}):
            with self.assertRaises(RuntimeError):
                mon.event(dict(EVENT, data=bad))
        self.assertEqual(mon.resets, 0)
        mon.event(EVENT)
        with self.assertRaises(RuntimeError):
            mon.event(EVENT)
        self.assertEqual(mon.resets, 1)

    def test_unexpected_exit(self):
        mon = trial.Monitor.__new__(trial.Monitor)
        done = {"event": "SHUTDOWN", "data": {"guest": False, "reason": "host-qmp-quit"}}
        with self.assertRaises(RuntimeError):
            mon.event(done)
        mon.finished = True
        mon.event(done)
        for event in ("SHUTDOWN", "WATCHDOG", "GUEST_PANICKED"):
            with self.assertRaises(RuntimeError):
                mon.event({"event": event, "data": {"guest": True, "reason": "guest-shutdown"}})

    def test_shutdown_is_distinct_from_reset(self):
        report = trial._quit_trace(QUIT)
        self.assertEqual(report["guest_resets"], 0)
        self.assertEqual(report["frames"], 2)
        for bad in (QUIT[:-1], QUIT + b"\n", QUIT.replace(OFF, RESET), QUIT.replace(OFF, b""),
                    QUIT.replace(OFF, OFF*2), QUIT.replace(b"cpuid=0x0", b"cpuid=0x1"),
                    QUIT.replace(FRAME, b"", 1), QUIT.replace(START, b""), QUIT + SETUP):
            with self.assertRaises(RuntimeError):
                trial._quit_trace(bad)

    def test_must_cancel_and_wake_before_actual_restart(self):
        self.assertTrue(trial._serial(ZERO + BOOT)["dm0_mounted"])
        for bad in (BOOT, ZERO, ZERO + ZERO + BOOT, ZERO + BOOT * 2, BOOT + ZERO,
                    ZERO + b"ROOM Home\n" + BOOT, ZERO + BOOT + trial.stock.MOUNT,
                    ZERO.replace(ABORT, b"", 1) + BOOT, ZERO.replace(PROMPT, ABORT, 1) + BOOT,
                    ZERO.replace(b"POWER resumed", b"POWER standby") + BOOT,
                    b"ERROR display unconfirmed\n" + ZERO + BOOT, ZERO + b"DONE micro\n" + BOOT):
            with self.assertRaises(RuntimeError):
                trial._serial(bad)


@unittest.skipUnless(os.getenv("ZERO_TEST_GUEST_RETURN") == "1" and os.getenv("ZERO_BELLATRIX_QEMU"),
                     "requires local Bellatrix4, archived Linux and AO5 metadata")
class FullTrial(unittest.TestCase):
    def test_same_binary_can_quit_or_return(self):
        actual = trial.run(os.environ["ZERO_BELLATRIX_QEMU"])
        control = json.loads((ROOT / "docs/zero-readiness.json").read_bytes())
        self.assertEqual(actual["stock"], control["stock_geometry"]["ext4"])
        self.assertNotEqual(actual["reader_sha256"], control["stock_return"]["reader_sha256"])
        self.assertTrue(actual["quit_control"]["poweroff"])
        self.assertEqual((actual["guest_resets"], actual["host_resets"]), (1, 0))
        self.assertEqual(actual["frames"], 14)
        self.assertFalse(actual["hardware_ready"])


if __name__ == "__main__":
    unittest.main()
