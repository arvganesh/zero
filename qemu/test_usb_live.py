"""Running shelf replacement, retry identity and headless Mac window tests."""
import io
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from . import ram_shelf, usb_books, usb_live, usb_view

ROOT = Path(__file__).resolve().parents[1]
BELLATRIX = os.getenv("ZERO_BELLATRIX_QEMU") and (ROOT.parent/"pw7-diagnostics/live/hardware.dtb").is_file()


def fixture():
    header = b"INKSHLF2" + struct.pack("<5H", 3, 1, 2, 3, 5) + bytes([2, 0, 1])
    return ram_shelf.pack([(0, header), (1, b"One"), (2, b"Two"), (3, b"Three"), (4, b"Page")])


class Protocol(unittest.TestCase):
    def test_prefix(self):
        data = fixture()
        for n in (1,2):
            base = usb_live.prefix(data,n)
            bounds, order = usb_live.catalog(base)
            self.assertEqual(bounds,tuple(range(1,n+2)))
            self.assertEqual(order,bytes(range(n)))
            self.assertEqual(base[12288:], data[12288:len(base)])
            self.assertEqual(struct.unpack_from("<I",base,16)[0],zlib.crc32(base[4096:]))
        for n in (0,3,4):
            with self.assertRaises(ValueError):
                usb_live.prefix(data, n)
        for i in [0,4096,4104,4106,4108,4112,4114]:
            bad = data.copy()
            bad[i] ^= 0x80
            with self.assertRaises(ValueError):
                usb_live.prefix(bad,1)

    def test_transport_damage_and_semantic_damage_differ(self):
        data = fixture()
        for invalid in (usb_books.invalid_catalog, usb_live.altered_cover):
            candidate = invalid(data)
            self.assertNotEqual(data, candidate)
            self.assertEqual(len(data), len(candidate))
            self.assertEqual(zlib.crc32(candidate[4096:]),struct.unpack_from("<I",candidate,16)[0])
            self.assertEqual(usb_live.catalog(data),usb_live.catalog(candidate))

    def test_receiver_driven_restarts(self):
        data = fixture()
        for append in (False, True):
            first = 128 if append else 0
            sent=[]
            def ready(tag):
                return usb_books.HOST + usb_books.GUEST + usb_books.TYPE + bytes([0,tag]) + bytes(40)

            class Link:
                def settimeout(self, t):
                    pass

                def send(self, frame):
                    sent.append(frame)
                    return len(frame)

                def recv(self, size):
                    if not sent:
                        return ready(first)
                    _, tag, pos, total, crc = struct.unpack_from("<BBIII", sent[-1],18)
                    if pos==1024 and tag < first+2:
                        return ready(tag+1)
                    end = pos+1024
                    return (usb_books.HOST + usb_books.GUEST + usb_books.TYPE +
                            struct.pack("<BBIII",3 if end==total else 2,tag,end,total,crc) + bytes(28))
            chunks = usb_books.deliver(Link(), data, append=append)
            self.assertEqual(chunks,len(data)//1024)
            self.assertEqual([f[19] for f in sent[:5]], [first,first,first+1,first+1,first+2])
            self.assertEqual(b"".join(f[32:] for f in sent[4:]),data)
            for bad_id in (first ^ 128, first+3):
                class Bad(Link):
                    def recv(self, n):
                        return ready(bad_id)
                with self.assertRaises(RuntimeError):
                    usb_books.deliver(Bad(), data, append=append)

    def test_coordinates_and_keys(self):
        commands = []
        class Keys:
            def sendall(self, b):
                commands.append(b)
        def qmp(name, **kwargs):
            self.assertEqual(name,"input-send-event")
            commands.append(kwargs["events"])
        for line in [b"tap 1272 10\n", b"drag 1 1 0 -1\n", b"tap 1 1 extra\n", b"key 0\n",
                     b"key 256\n", b"key 12", b"other 2\n"]:
            with self.assertRaises(ValueError):
                usb_view.input_event(line, qmp, Keys())
        self.assertFalse(commands)
        self.assertTrue(usb_view.input_event(b"tap 636 848\n", qmp, Keys()))
        self.assertEqual([event[2]["data"]["down"] for event in commands], [True,False])
        self.assertEqual(commands[0][0]["data"]["value"],16383)
        self.assertTrue(usb_view.input_event(b"drag 1240 0 1 1695\n", qmp, Keys()))
        self.assertEqual([event[2]["data"]["down"] for event in commands[-3:]], [True,True,False])
        self.assertTrue(usb_view.input_event(b"key 85\n",qmp,Keys()))
        self.assertEqual(commands[-1],b"U")
        self.assertFalse(usb_view.input_event(b"close\n", qmp, Keys()))

    def test_short_frame_writes(self):
        class Short(io.BytesIO):
            def write(self, data):
                return super().write(data[:5])
        png = b"\x89PNG\r\n\x1a\n" + bytes(60)
        def qmp(name, filename, format):
            Path(filename).write_bytes(png)
        with tempfile.TemporaryDirectory() as folder:
            pipe=Short()
            usb_view.frame(Path(folder),qmp,pipe)
            self.assertEqual(pipe.getvalue(),struct.pack(">I",len(png))+png)

    @unittest.skipUnless(sys.platform=="darwin", "Cocoa requires macOS")
    def test_viewer_codec(self):
        with tempfile.TemporaryDirectory() as folder:
            binary = usb_view.compile_viewer(Path(folder))
            subprocess.run([binary, "--self-test"],check=True,timeout=10)


@unittest.skipUnless(BELLATRIX, "requires Bellatrix4 and the local AO5 tree")
class RunningReader(unittest.TestCase):
    def test_running_reader(self):
        with tempfile.TemporaryDirectory() as folder:
            report = usb_live.run(Path(folder),Path(os.environ["ZERO_BELLATRIX_QEMU"]))
            self.assertEqual(report["simulation"],"passed")
            self.assertFalse(report["hardware_ready"])
            self.assertEqual((report["resets"],report["block_devices"]), (0,0))
            for key,total in [("preserved",1), ("appended",3)]:
                row=report[key]
                self.assertTrue(row["original_unchanged"])
                self.assertEqual((row["original_page"],row["original_marks"],row["cover_restores"]), (2,1,2))
                self.assertEqual((row["before"],row["after"],row["added"]), (1,total,total-1))
                self.assertEqual(row["new_book_open"], total==3)
                self.assertEqual(row["temperature_deci_c"],250)
            self.assertEqual([r["reason"] for r in report["preserved"]["rejected"]],
                             ["rewrite","corrupt","boot_frame"])
            self.assertEqual([r["reason"] for r in report["appended"]["rejected"]],
                             ["disconnect","stale"])

    def test_headless_window_protocol(self):
        import amaro
        script = r"""
import sys, struct, signal
signal.alarm(35)
for command in ("tap 704 828", None, "key 108", "key 50", "key 114", "close"):
    size, = struct.unpack(">I",sys.stdin.buffer.read(4))
    png = sys.stdin.buffer.read(size)
    assert png[:8]==b"\x89PNG\r\n\x1a\n" and struct.unpack_from(">II", png, 16)==(1272,1696)
    if command:
        print(command,flush=True)
"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            args, data, _ = usb_books.prepare(folder,Path(os.environ["ZERO_BELLATRIX_QEMU"]),
                                              amaro.DEMO_SHELF,power=True)
            with subprocess.Popen([sys.executable, "-c", script],stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,bufsize=0) as viewer:
                # Lose a complete datagram without notifying the application.
                # The next READY must cause automatic replay from byte zero.
                deliver = usb_books.deliver
                dropped = []
                def lossy(link, payload, **kwargs):
                    if not kwargs.get("append"):
                        return deliver(link, payload, **kwargs)
                    class Link:
                        recv, settimeout = link.recv, link.settimeout
                        def send(self, frame):
                            if not dropped and frame[19] == 128 and frame[20:24]==struct.pack("<I",4096):
                                dropped.append(True)
                                return len(frame)
                            return link.send(frame)
                    return deliver(Link(), payload, **kwargs)
                with patch.object(usb_books,"deliver",lossy):
                    usb_view.session(folder,args,usb_live.prefix(data,1),data,viewer)
                self.assertEqual(dropped,[True])
                self.assertEqual(viewer.wait(timeout=5),0)
                self.assertEqual((folder/"accepted.bin").read_bytes(), data)


if __name__=="__main__":
    unittest.main()
