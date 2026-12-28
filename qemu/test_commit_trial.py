"""Host stream checks and a headless confirmed-save rehearsal on AO5."""
import json
from pathlib import Path
import socket
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import commit_trial as trial, space_trial


class ConfirmationStream(unittest.TestCase):
    def setUp(self):
        host, self.guest = socket.socketpair()
        self.addCleanup(host.close)
        self.addCleanup(self.guest.close)
        self.console = trial.Console(host)

    def test_quiet_check_sees_buffered_and_unread_data(self):
        self.console.quiet(0)
        self.guest.sendall(b"POWER standby cover\n")
        with self.assertRaises(RuntimeError):
            self.console.quiet(0)
        self.console.expect(b"POWER standby cover\n")
        self.console.pending = b"ROOM Read"
        with self.assertRaises(RuntimeError):
            self.console.quiet(0)

    def test_sequence_restarts_independently_of_generation(self):
        block = bytearray(512)
        struct.pack_into("<Q", block, 8, 3)
        struct.pack_into("<HBBBB", block, 48, 3, 1, 1, 0, 0)
        raw = bytes(block.hex(), "ascii")
        self.guest.sendall(b"ZEROJNL2 1 0 " + raw + b"\n")
        _, data = self.console.checkpoint(b"n", 3, 3)
        self.assertEqual(data, block)
        self.assertEqual(self.guest.recv(1), b"n")
        for request in (b"ZEROJNL2 1 0 ", b"ZEROJNL2 3 0 ", b"ZEROJNL2 2 1 ",
                        b"ZEROJNL1 0 ", b"ZEROJNL2 2 0 "):
            # Last case has the right sequence but stale page and generation.
            self.console.sequence = 1
            self.guest.sendall(request + raw + b"\n")
            with self.subTest(request=request), self.assertRaises(RuntimeError):
                self.console.checkpoint(b"", 4, 4)

    def test_incomplete_console_fails_without_logging_payload(self):
        self.guest.sendall(b"ZEROJNL2 1 0 private")
        self.guest.close()
        with self.assertRaises(RuntimeError) as error:
            self.console.checkpoint(b"", 1, 1)
        self.assertNotIn("private", str(error.exception))


@unittest.skipUnless(sys.platform == "darwin" and amaro.LIVE_DTB.is_file(), "Mac and saved AO5 DTB required")
class EmulatedCommit(unittest.TestCase):
    def test_full_storage_and_repeated_first_save(self):
        report = space_trial.run()
        archived = Path(__file__).resolve().parents[1] / "docs/space-recovery.json"
        self.assertEqual(report, json.loads(archived.read_bytes()))

    def test_cover_failure_timeout_and_restart(self):
        result = trial.run()
        self.assertEqual(result["simulation"], "passed")
        self.assertFalse(result["hardware_ready"])
        self.assertEqual(result["mmc_events"], 0)
        self.assertRegex(result["reader_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(result["cold_boots"], 4)
        for check in ("queued_cover", "wake_restored", "continued_reading", "warning_redrawn"):
            self.assertTrue(result[check])
        self.assertEqual(result["failures"], ["storage", "timeout"])
        self.assertEqual((result["recovered_generation"], result["recovered_page"]), (2, 2))
        self.assertEqual((result["final_generation"], result["final_page"], result["final_bookmarks"]),
                         (4, 3, 1))
        self.assertNotRegex(json.dumps(result), r"/|\.jnl|ZEROJNL|[0-9a-f]{65}")


if __name__ == "__main__":
    unittest.main()
