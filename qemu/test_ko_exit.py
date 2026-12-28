"""Exercise ARM32 exit deadlines with a sparse, local companion mailbox."""
from contextlib import contextmanager
from pathlib import Path
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import notebook, persistence, test_low_battery

BASE = 256 << 20
NOTES = notebook.encode(dict(face="", spacing=100, weight=0, left=0, right=0,
                             annotations=[dict(page="/page2", pageno=2, datetime="2026-12-26")]))


@unittest.skipUnless(amaro.LIVE_DTB.is_file() and Path(amaro.QEMU).is_file(),
                     "requires the private AO5 tree and local Amaro emulator")
class PendingExit(unittest.TestCase):
    boot = test_low_battery.LowBattery.boot
    qmp = test_low_battery.LowBattery.qmp
    expect = test_low_battery.LowBattery.expect

    def put(self, index, *values):
        self.ram.seek(BASE + 4 * index)
        self.assertEqual(self.ram.write(struct.pack(f"<{len(values)}I", *values)), 4 * len(values))

    def word(self, index):
        self.ram.seek(BASE + 4 * index)
        return struct.unpack("<I", self.ram.read(4))[0]

    @contextmanager
    def reader(self):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp, \
                persistence.profile(Path(tmp) / "profile") as self.state:
            path = Path(tmp) / "ram"
            escaped = str(path.absolute()).replace(",", ",,")
            memory = ["-object", f"memory-backend-file,id=memory,size=1G,mem-path={escaped},share=on",
                      "-machine", "memory-backend=memory"]
            with patch("qemu.ko.accelerate.prepare", return_value=([], memory)), \
                    patch("qemu.ko.service.guest", return_value=[]):
                self.args = amaro.reading_room(Path(tmp), amaro.LIVE_DTB, amaro.DEMO_SHELF[:1],
                                               ko=True, state=self.state)
            self.args += ["-display", "none", "-qmp", "stdio"]
            with path.open("w+b", buffering=0) as self.ram:
                self.ram.truncate(1 << 30)
                with self.boot():
                    self.put(0, 1)
                    self.put(2, 2)
                    self.put(5, 1)
                    self.put(7, 1, 0, 10, 24, 2)
                    self.put(28, 1)
                    self.expect("KO opening book=1", b"r")
                    self.expect("KO reading book=1 page=1 ")
                    self.key = "ko:" + self.state.ids[0]
                    self.assertEqual(self.state.get(self.key, None)[0], 1)
                    yield
                    self.uart.sendall(b"q")

    def test_exit_waits_for_unfinished_turn_after_cover_sleep(self):
        with self.reader():
            # The n command has been queued but the service hasn't consumed it.
            self.expect("POWER standby cover", b"nh{")
            self.assertEqual((self.word(4), self.word(29), self.word(64), self.word(49)), (1, 0, 2, 1))
            time.sleep(1.25)  # longer than the entire one-second exit budget
            self.expect("POWER resumed", b"}")
            self.assertEqual(self.word(49), 0)
            time.sleep(.08)  # the service resumes after the UI
            self.put(3, 1)
            self.put(2, 3)
            self.put(11, 3)
            self.put(26, 1)
            self.ram.seek(BASE + 0x220000)
            self.assertEqual(self.ram.write(NOTES), len(NOTES))
            self.put(27, len(NOTES))
            self.put(26, 2)
            self.put(7, 2)
            self.put(11, 4)
            self.put(2, 4)
            self.put(29, 1)  # processed cursor is the last publication
            self.expect("KO reading book=1 page=2 ")
            self.expect("ROOM Home")
            self.assertEqual(self.state.get(self.key, None)[0], 2)
            self.assertEqual(self.state.notebook(0), NOTES)

    def test_unresponsive_companion_still_allows_exit(self):
        with self.reader():
            self.uart.settimeout(5)
            self.expect("ROOM Home", b"nh")
            self.assertEqual((self.word(4), self.word(29)), (1, 0))
            self.assertEqual(self.state.get(self.key, None)[0], 1)
            self.assertIsNone(self.state.notebook(0))

    def test_drained_turn_with_incomplete_frame_is_not_saved(self):
        with self.reader():
            self.expect("POWER standby cover", b"nh{")
            self.assertEqual((self.word(4), self.word(29)), (1, 0))
            # A stopped producer has advanced the cursor and location but
            # left the display sequence odd. Never publish that location.
            self.put(3, 1)
            self.put(2, 3)
            self.put(7, 2)
            self.put(11, 4)
            self.put(29, 1)
            self.uart.settimeout(5)
            self.expect("POWER resumed", b"}")
            self.expect("ROOM Home")
            self.assertEqual(self.state.get(self.key, None)[0], 1)
            self.assertIsNone(self.state.notebook(0))


if __name__ == "__main__":
    unittest.main()
