"""Exercise simulated cable changes over the Mac viewer protocol without a window."""
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from . import native_image, ram_map, usb_books, usb_live, usb_view


class Menu(unittest.TestCase):
    def test_detector_identity(self):
        port = dict(name="charger", type="child<max20342>")
        for matches, address in (([], 0x35), ([port, port], 0x35), ([port], 0x34)):
            with self.assertRaises(RuntimeError):
                usb_view.detector(Mock(side_effect=[matches, address]))
        self.assertEqual(usb_view.detector(Mock(side_effect=[[port], 0x35])),
                         "/machine/unattached/charger")

    def test_events(self):
        host = Mock()
        uart = Mock()
        notifications = []
        uart.sendall.side_effect = lambda byte: notifications.append((host.sendall.call_count, byte))
        wire = io.BytesIO(b"OK\n" * 24)
        with patch.object(usb_view.pmic_trial, "primary", return_value="/battery"), \
                patch.object(usb_view, "detector", return_value="/detector"):
            port = usb_view.Connector(host, wire, None, uart)
        self.assertEqual(port.mode, 3)
        port.change(b"cable 3\n")
        self.assertEqual(host.sendall.call_count, 4)
        uart.sendall.assert_not_called()
        with self.assertRaises(ValueError):
            usb_view.input_event(b"key 128\n", None, uart)
        for line in (b"cable 2\n", b"cable 03\n", b"cable -1\n", b"cable 0", b"cable 3\nclose\n"):
            with self.assertRaises(ValueError):
                port.change(line)
        for mode in (4, 0, 1, 3):
            port.change(f"cable {mode}\n".encode())
            calls = [c.args[0] for c in host.sendall.call_args_list[-4:]]
            self.assertEqual(calls[0], b"writel 0x42011000 0\n")
            self.assertEqual(calls[1], b"set_irq_in /battery vbus 0 " + (b"1\n" if mode in (1,3) else b"0\n"))
            self.assertEqual(calls[2], b"set_irq_in /detector vbus 0 " + (b"1\n" if mode == 3 else b"0\n"))
            code = 2 if mode == 3 else mode
            self.assertEqual(calls[3], f"writel 0x42011000 0x5a43{port.generation:02x}{code:02x}\n".encode())
        port.generation = 255
        with self.assertRaises(RuntimeError):
            port.change(b"cable 0\n")
        self.assertEqual(host.sendall.call_args.args[0], b"writel 0x42011000 0\n")
        self.assertEqual(notifications, [(n, b"\x80") for n in (8, 12, 16, 20)])


@unittest.skipUnless(os.getenv("ZERO_BELLATRIX_QEMU") and
                     Path("../pw7-diagnostics/live/hardware.dtb").is_file(),
                     "Requires a local Bellatrix4 build and the saved tree")
class Window(unittest.TestCase):
    def test_local_boot_and_cable_menu(self):
        import amaro
        script = r"""
import sys, struct, signal
signal.alarm(40)
def frame():
    n, = struct.unpack(">I",sys.stdin.buffer.read(4))
    png = sys.stdin.buffer.read(n)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack_from(">II", png, 16)==(1272,1696)
    return png
home = frame()
print("key 122", flush=True)
asleep = frame()
print("cable 0", flush=True)
detached = frame()
assert len({home, asleep, detached}) == 3
print("cable 3", flush=True)
assert frame() == asleep
print("key 85", flush=True)
assert frame() == home
screens = {home}
for mode in (0, 1, 4):
    print("cable", mode)
    print("key 85", flush=True)
    screens.add(frame())
assert len(screens)==4
print("cable 3")
print("tap 704 828", flush=True)
frame()
if sys.argv[1]=="drop":
    print("cable 0",flush=True)
frame()
print("key 114", flush=True)
frame()
print("close",flush=True)
"""
        for drop in (False, True):
            with self.subTest(drop=drop), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                args, data, kernel = usb_books.prepare(folder, Path(os.environ["ZERO_BELLATRIX_QEMU"]),
                                                       amaro.DEMO_SHELF, power=True, cable=True)
                with self.assertRaisesRegex(ValueError, "Cable policy marker"):
                    native_image.audit(kernel, ram_shelf=True, bellatrix=True, usb=True, power=True)
                mapping = ram_map.validate(amaro.LIVE_DTB.read_bytes(), kernel, len(data),
                                           bellatrix=True, usb=True, power=True, cable=True)
                self.assertIn(dict(name="Read-only connector state", start=0x42011000, end=0x42012000),
                              mapping["work"])
                disconnected = threading.Event()
                transfer = usb_books.transfer
                change = usb_view.Connector.change

                def signal_change(port, line):
                    change(port, line)
                    if port.generation == 8 and port.mode == 0:
                        disconnected.set()

                def slow_sender(link, payload, **kwargs):
                    def ready():
                        if drop and not disconnected.wait(1.5):
                            raise RuntimeError("Menu blocked during transfer")
                    return transfer(link, payload, ready=ready, **kwargs)

                with (subprocess.Popen([sys.executable, "-c", script, "drop" if drop else "accept"],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as viewer,
                      patch.object(usb_view.Connector, "change", signal_change),
                      patch.object(usb_books, "transfer", slow_sender)):
                    usb_view.session(folder, args, usb_live.prefix(data,1), data, viewer, local=True)
                    self.assertEqual(viewer.wait(timeout=5), 0)
                self.assertEqual(disconnected.is_set(), drop)
                if drop:
                    self.assertFalse((folder/"accepted.bin").exists())
                else:
                    self.assertEqual((folder/"accepted.bin").read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
