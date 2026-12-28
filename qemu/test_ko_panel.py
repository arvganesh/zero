"""A rejected simulated scan must not advance KOReader's saved state."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import persistence
from qemu.panel_trial import ACTIVE, ACTIVE_HI, VirtualPanel

# The private amaro32 QEMU mailbox used by room_ko.rs and ko/mail.c.
SLEEPING = 0x50000000 + 49 * 4
PAUSE_ACK = SLEEPING + 4


@unittest.skipUnless(os.getenv("INKLAB_TEST_KO"), "enable with INKLAB_TEST_KO=1")
class ConfirmedPage(unittest.TestCase):
    def test_page_turn(self):
        self.run_case(b"n")

    def test_bookmark_removal(self):
        self.run_case(b"b")

    def test_cover_rejected(self):
        self.run_case(b"{")

    def test_supply_redraw_rejected_while_closed(self):
        self.run_case(b"]")

    def test_wake_submission_rejected(self):
        self.run_case(b"}")

    def test_incomplete_wake_scan(self):
        self.run_case(b"}", delayed="missing_frame")

    def test_confirmed_wake_scan(self):
        self.run_case(b"}", delayed="confirmed")

    def run_case(self, command, *, delayed=None):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp, \
                persistence.profile(Path(tmp) / "profile") as state:
            args = amaro.reading_room(Path(tmp), amaro.LIVE_DTB, amaro.DEMO_SHELF[:1],
                                      ko=True, state=state)
            uart, guest = socket.socketpair()
            host, peer = socket.socketpair()
            uart.settimeout(60)
            host.settimeout(3)
            with uart, guest, host, peer, uart.makefile("rb") as console, \
                    host.makefile("rwb", buffering=0) as wire:
                if delayed:
                    args += ["-global", "amaro-hwtcon.refresh-ns=350000000"]
                args += ["-display", "none",
                         "-chardev", f"socket,id=uart,fd={guest.fileno()}",
                         "-serial", "chardev:uart",
                         "-chardev", f"socket,id=wire,fd={peer.fileno()}",
                         "-qtest", "chardev:wire", "-qtest-log", "/dev/null"]
                with subprocess.Popen(args, pass_fds=(guest.fileno(), peer.fileno())) as vm:
                    guest.close()
                    peer.close()
                    try:
                        self.exercise(state, command, uart, console, VirtualPanel(wire), delayed,
                                      "memory-backend=memory" in args)
                        self.assertEqual(vm.wait(timeout=5), 0)
                        self.assertEqual(console.read(1), b"")
                    finally:
                        if vm.poll() is None:
                            vm.kill()

    def exercise(self, state, command, uart, console, panel, delayed, paired):
        def snapshot():
            return state.get("ko:" + state.ids[0], None), state.notebook(0)

        def expect(prefix, fault=False):
            for _ in range(50):
                line = console.readline()
                self.assertTrue(line, f"Guest exited before {prefix!r}")
                if fault:
                    self.assertFalse(line.startswith((b"ZEROKO1 ", b"ZERONOTES1 ", b"POWER resumed",
                                                      b"POWER standby", b"POWER simulated", b"DONE ")),
                                     line[:80])
                state.consume(line)
                if line.startswith(prefix):
                    return line
            self.fail(f"Missing {prefix!r}")

        # Exercise both save paths with the healthy panel before breaking it.
        expect(b"ROOM Home")
        uart.sendall(b"r")
        expect(b"KO reading book=1 page=1 ")
        uart.sendall(b"n")
        expect(b"KO reading book=1 page=2 ")
        uart.sendall(b"b")
        expect(b"ZERONOTES1 ")
        self.assertIn(b"saved=1 marked=1", expect(b"KO frame="))
        saved = snapshot()
        self.assertEqual(saved[0][0], 2)
        self.assertEqual(len(json.loads(saved[1])["annotations"]), 1)

        self.assertEqual(panel.reg(SLEEPING), 0)
        if command in (b"}", b"]"):
            uart.sendall(b"{")
            expect(b"POWER standby cover")
            self.assertEqual(panel.reg(SLEEPING), 1)
            if paired:
                panel.wait(PAUSE_ACK, 1)
            self.assertEqual(snapshot(), saved)
        if delayed:
            panel.start_scan(uart, command)
            # Sample the actual shared word while LUTs are active, before
            # either a completion or a timeout could release the service.
            self.assertEqual(panel.reg(ACTIVE), 12)
            self.assertEqual(panel.reg(SLEEPING), 1)
            if paired:
                self.assertEqual(panel.reg(PAUSE_ACK), 1)
            self.assertEqual(panel.reg(ACTIVE), 12)
            if delayed == "confirmed":
                expect(b"POWER resumed")
                self.assertEqual(panel.reg(SLEEPING), 0)
                if paired:
                    panel.wait(PAUSE_ACK, 0)
                self.assertEqual(snapshot(), saved)
                uart.sendall(b"q")
                expect(b"DONE micro")
                return
            panel.interrupt_fault(delayed)
        else:
            self.assertEqual(panel.reg(ACTIVE_HI), 0)
            panel.reg(ACTIVE_HI, 1)
            self.assertEqual(panel.reg(ACTIVE_HI), 1)
            uart.sendall(command)
        self.assertEqual(expect(b"ERROR ", fault=True), b"ERROR display unconfirmed\n")
        self.assertEqual(snapshot(), saved)


if __name__ == "__main__":
    unittest.main()
