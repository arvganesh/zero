"""Host checks for the deterministic runtime watchdog scenarios."""
import os
import struct
import unittest
from unittest.mock import Mock

from . import live_mailbox as live


EXPECTED = {
    "no_ack": 0, "missing": 0, "zero": 0, "previous_attempt": 0,
    "stale": 1, "backwards": 1, "half_range": 1, "zero_after_wrap": 1,
    "wrong_nonce": 1, "skip_wrap": 5, "torn_completed": 2,
}


class Protocol(unittest.TestCase):
    def test_word_layout(self):
        self.assertEqual(live.FULL, slice(0x06400200, 0x06400230))
        self.assertEqual(live._pulse(0x44332211, 0x88776655),
                         bytes.fromhex("11223344 eeddccbb 55667788 aa998877"))

    def test_corruption_matrix(self):
        original = int.from_bytes(live._pulse(6), "little")
        deltas = set()
        for payload, retry in live._bit_errors():
            self.assertEqual(len(payload), 16)
            delta = int.from_bytes(payload, "little") ^ original
            self.assertEqual(delta.bit_count(), 1)
            self.assertEqual(retry, delta < (1 << 64))
            self.assertNotIn(delta, deltas)
            deltas.add(delta)
        self.assertEqual(deltas, {1 << bit for bit in range(128)})

    def test_control_boundaries(self):
        cases = live._controls()
        self.assertEqual(set(cases), set(EXPECTED))
        for name, steps in cases.items():
            with self.subTest(name=name):
                accepted = []
                for index, (action, data) in enumerate(steps):
                    self.assertEqual(len(data), 48)
                    self.assertEqual(index == len(steps) - 1, action == "expire")
                    counter, check, nonce, inverse = struct.unpack("<4I", data[32:])
                    if action == "retry":
                        self.assertNotEqual(counter ^ check, 0xffffffff)
                        self.assertEqual(steps[index+1][0], "accept")
                        self.assertEqual(data[36:], steps[index+1][1][36:])
                    if action == "accept":
                        self.assertEqual(counter ^ check, 0xffffffff)
                        self.assertEqual(nonce, live.NUMBER)
                        self.assertEqual(nonce ^ inverse, 0xffffffff)
                        self.assertGreater(counter, 0)
                        if accepted:
                            delta = (counter - accepted[-1]) % (1 << 32)
                            self.assertTrue(1 <= delta <= 0x7fffffff)
                        accepted.append(counter)
                self.assertEqual(len(accepted), EXPECTED[name])
        self.assertEqual(struct.unpack_from("<I", cases["half_range"][1][1], 32)[0],
                         0x80000003)

    def test_no_false_pass_on_reset_or_timing_error(self):
        fields = dict(arms=1, resets=2, expirations=1, acks=1, pulses=1, pending=False)
        fields.update({"start-ns": 0, "decision-ns": 20, "last-check-ns": 50,
                       "reset-ns": 50, "now-ns": 110})

        def verify(**changes):
            state = fields | changes
            mon = Mock(resets=1, watchdogs=1)
            mon.field.side_effect = state.__getitem__
            mon.counters.return_value = state.copy()
            live._check(mon, 110, mode="live", check=50, decision=20, accepted=1, expired=True)

        verify()
        for key in fields:
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                verify(**{key: True if key == "pending" else fields[key] + 1})


@unittest.skipUnless(os.getenv("ZERO_TEST_LIVE") == "1" and os.getenv("ZERO_LIVE_QEMU"),
                     "needs the isolated runtime watchdog model")
class Emulator(unittest.TestCase):
    def test_protocol(self):
        report = live.run(os.environ["ZERO_LIVE_QEMU"])
        self.assertEqual(report["cases"], EXPECTED)
        self.assertEqual(report["instances"], 269)
        self.assertEqual(report["single_bit_errors_expired"], 128)
        self.assertEqual(report["runtime_bit_errors_expired"], 128)
        self.assertEqual(report["repeated_expirations"], 0)
        self.assertEqual(report["attached_drives"], 0)
        self.assertIs(report["hardware_ready"], False)


if __name__ == "__main__":
    unittest.main()
