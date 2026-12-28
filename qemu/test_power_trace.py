"""Generated combined traces using the separate, low-address PMIC reference."""
import unittest

from . import pmic_trial as low, power_trace as power
from .test_save_trace import PLAN, FIRST, FRAME, LINUX, RESET, EXPIRED, START, STOP, SETUP, block
from .test_guest_trace import CARD

INPUT = (0, 1, 0)
PLAN = PLAN | dict(external=INPUT)


def access(op, addr, value):
    dma = 0x11000000 <= addr < 0x11001000
    region = (addr & ~0x7f) if dma else (addr & ~0xfff)
    return (f"memory_region_ops_{op} cpu 0 mr {region:#x} addr {addr:#x} value {value:#x} "
            f"size {4 if dma else 2} name 'mtk-i2c{'.dma' if dma else ''}'\n").encode()


def encoded(sequence):
    return b"".join((item + "\n").encode() if isinstance(item, str) else access(*item)
                    for item in sequence)


def reference():
    relocated = {0x41a01000: 0x47a01000, 0x41a01040: 0x47a01040,
                 0x41a02000: 0x47a02000, 0x41a02040: 0x47a02040}
    events = [e if isinstance(e, str) else (*e[:2], relocated.get(e[2], e[2])) for e in low._expected()]
    idle = ("read", 0x11000108, 0)
    split = events.index(idle, 1)
    length = (len(events) - split) // 3
    first = events[4:4 + (split - 4) // 2]
    # Use the controller's identification-read transcript as the basis for
    # a contact read. The register, two lengths and 21-byte reply change.
    touch = encoded(first).replace(b"0x1001e06c value 0x1 ", b"0x1001e06c value 0x15 ")
    touch = touch.replace(b"0x110001a8 value 0x1 ", b"0x110001a8 value 0x15 ")
    touch = touch.replace(b"data:0xa3", b"data:0x01")
    report = low.transaction(0x38, 1, *([0, 0x21, 0, 0, 1] + [0] * 16))[3:-1]
    touch = touch.replace(b"i2c_recv recv(addr:0x38) data:0x54\n", encoded(report))
    return encoded(events[:split]), touch, encoded(events[split:split+length]), encoded(events[split+length:split+2*length])


PROBE, CONTACT, OFF, ON = reference()
PRE = SETUP + block(0) + START
READER = PROBE + FIRST + FRAME + CONTACT + OFF + ON + CONTACT + OFF
RAW = PRE + READER + EXPIRED + LINUX + STOP


class PowerTrace(unittest.TestCase):
    def test_both_boundaries(self):
        for watchdog, reset in ((True, EXPIRED), (False, RESET)):
            raw = RAW.replace(EXPIRED, reset)
            io, boot = power.validate(raw, 1, **(PLAN | dict(watchdog=watchdog)))
            self.assertEqual((io["pmic_reads"], io["pmic_samples"], io["pmic_writes"]), (18, 3, 0))
            self.assertEqual((io["pmic_tx"], io["pmic_rx"], io["pmic_rx_bytes"]),
                             (0x47a02000, 0x47a02040, 24))
            self.assertEqual(io["input_history"], [0, 1, 0])
            self.assertEqual(io["charger_history"], [0, 0, 0])
            self.assertEqual(io["thermistor_history"], [0, 0, 0])
            self.assertEqual((io["journal_reads"], io["journal_writes"], io["touch_transfers"]), (6, 1, 4))
            self.assertEqual(boot["overlay_write_partitions"], [10])

    def test_synthetic_charger_and_thermistor(self):
        def change(pointer, value):
            old = encoded(low.transaction(0x4b, pointer, 0))
            new = encoded(low.transaction(0x4b, pointer, value))
            return old, new
        report = ON.replace(*change(0x65, 1)).replace(*change(0x6c, 7))
        raw = RAW.replace(ON, report)
        io, _ = power.validate(raw, 1, samples=((0, 0), (1, 7), (0, 0)), **PLAN)
        self.assertEqual(io["charger_history"], [0, 1, 0])
        self.assertEqual(io["thermistor_history"], [0, 7, 0])
        with self.assertRaises(RuntimeError):
            power.validate(raw, 1, **PLAN)

    def test_foreign_device_wrong_register_or_extra_data(self):
        send = b"i2c_send send(addr:0x4b) data:0x67\n"
        for old, new in (
                (send, send*2), (send, send.replace(b"0x67", b"0x68")),
                (send, send.replace(b"0x4b", b"0x4d")),
                (send, b"i2c_send_async send_async(addr:0x4b) data:0x67\n"),
                (b"i2c_event start_async(addr:0x4b)", b"i2c_event start(addr:0x4b)"),
                (b"i2c_recv recv(addr:0x4b) data:0xf0", b"i2c_recv recv(addr:0x4b) data:0x00"),
                (b"i2c_send send(addr:0x38) data:0x01", b"i2c_send send(addr:0x38) data:0x00"),
                (b"i2c_recv recv(addr:0x38) data:0x21\n", b""),
                (b"i2c_recv recv(addr:0x38) data:0x21", b"i2c_recv recv(addr:0x39) data:0x21"),
                (b"i2c_recv recv(addr:0x38) data:0x54", b"i2c_recv recv(addr:0x38) data:0x55"),
                (OFF, b""), (ON, OFF), (ON, ON * 2), (OFF + ON, ON + OFF),
                (send, send + CONTACT)):
            with self.subTest(item=old[:64], value=new[:64]), self.assertRaises(RuntimeError):
                self.assertIn(old, RAW)
                power.validate(RAW.replace(old, new, 1), 1, **PLAN)

    def test_controller_ownership_and_completion(self):
        for old, new in (
                (b"0x47a02000", b"0x41a02000"), (b"0x47a02040", b"0x47a02080"),
                (b"0x47a01000", b"0x47a02000"), (b"0x47a01040", b"0x41a01040"),
                (b"mr 0x10019000", b"mr 0x1001e000"), (b"mr 0x11000180", b"mr 0x11000400"),
                (b"cpu 0 mr 0x10019000", b"cpu 1 mr 0x10019000"),
                (b"mtk-i2c.dma", b"other"), (b"0x47a02000 size 4", b"0x47a02000 size 2"),
                (b"0x11000124 value 0x1", b"0x11000124 value 0x2"),
                (b"0x10019004 value 0x96", b"0x10019004 value 0x98"),
                (b"0x11000128 value 0x2", b"0x11000128 value 0x1"),
                (access("write", 0x11000108, 1), b""),
                (access("read", 0x1001900c, 1), access("read", 0x1001900c, 0)),
                (access("write", 0x11000108, 0), b""), (access("write", 0x10019024, 0), b"")):
            with self.subTest(old=old), self.assertRaises(RuntimeError):
                self.assertIn(old, RAW)
                power.validate(RAW.replace(old, new, 1), 1, **PLAN)

    def test_reset_and_storage_boundaries(self):
        callback = b"i2c_event start(addr:0x4b)\n"
        # A stock callback racing with the trace disable cannot be counted.
        io, _ = power.validate(RAW.replace(EXPIRED, EXPIRED + callback), 1, **PLAN)
        self.assertEqual(io["pmic_reads"], 18)
        for bad in (callback + RAW, RAW.replace(EXPIRED, EXPIRED + b"i2c_recv nonsense\n"),
                    RAW.replace(OFF + EXPIRED, EXPIRED + OFF),
                    RAW.replace(EXPIRED, callback + EXPIRED), RAW.replace(EXPIRED, RESET),
                    RAW.replace(EXPIRED, EXPIRED * 2), RAW.replace(FIRST, b""),
                    RAW.replace(FRAME, FRAME + CARD), RAW.replace(FRAME, b""),
                    RAW.replace(FRAME, FRAME + access("read", 0x110001ff, 0)),
                    RAW.replace(START, START * 2), RAW[:-1]):
            with self.assertRaises(RuntimeError):
                power.validate(bad, 1, **PLAN)

    def test_invalid_sample_plans(self):
        for bad in ({"external": ()}, {"external": [True]}, {"external": "01"}, {"external": [2]},
                    {"samples": [(0, 0)]}, {"samples": [(0, 0, 0)] * 3}, {"samples": [(0, -1)] * 3},
                    {"samples": [(0, 255)] * 3}, {"watchdog": 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                power.validate(RAW, 1, **(PLAN | bad))


if __name__ == "__main__":
    unittest.main()
