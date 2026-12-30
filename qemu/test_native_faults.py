"""Direct-load the native reader in QEMU with disposable card fixtures only."""
from pathlib import Path
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import book_image as card, ram_map

# Minimal amaro32 test resources. Never read a private device tree or load a
# boot image from the card. The missing-card case must reach the reader.
DTS = """
/dts-v1/;
/memreserve/ 0x44000000 0x10000;
/memreserve/ 0x44080000 0x2a6600;
/ {
    #address-cells = <2>; #size-cells = <2>;
    compatible = "mediatek,mt8110", "mediatek,mt8512";
    interrupt-parent = <1>;
    psci { compatible = "arm,psci-0.2"; method = "smc"; };
    chosen {
        linux,initrd-start = <0 0x44080000>;
        linux,initrd-end = <0 0x44326600>;
    };
    memory@40000000 { device_type = "memory"; reg = <0 0x40000000 0 0x40000000>; };
    serial@11002000 { compatible = "mediatek,mt8512-uart", "mediatek,mt6577-uart"; reg = <0 0x11002000 0 0x1000>; interrupts = <0 24 8>; };
    pinctrl@1000b000 {
        compatible = "mediatek,mt8512-pinctrl", "mediatek,mt8113-pinctrl";
        interrupt-controller; #interrupt-cells = <2>;
        reg = <0 0x1000b000 0 0x1000>; interrupts = <0 86 4>; phandle = <0x16>; };
    i2c@1001e000 {
        compatible = "mediatek,mt8512-i2c";
        reg = <0 0x1001e000 0 0x100 0 0x11000180 0 0x80>; interrupts = <0 117 8>;
        #address-cells = <1>; #size-cells = <0>;
        focaltech@38 {
            compatible = "focaltech,fts";
            reg = <0x38>; interrupt-parent = <0x16>; interrupts = <15 2>;
            focaltech,display-coords = <0 0 1272 1696>; focaltech,max-touch-number = <2>;
        };
    };
    mmc@11230000 {
        compatible = "falcon_blk";
        reg = <0 0x11230000 0 0x1000 0 0x11cd0000 0 0x1000>;
        interrupts = <0 20 8>; bus-width = <8>; non-removable;
    };
    falcon { max_blk_size = <512>; };
    timer {
        compatible = "arm,armv8-timer"; interrupt-parent = <4>;
        clock-frequency = <13000000>;
        interrupts = <1 13 0xf08 1 14 0xf08 1 11 0xf08 1 10 0xf08>;
    };
    interrupt-controller@10200a80 {
        compatible = "mediatek,mt8512-sysirq", "mediatek,mt6577-sysirq";
        reg = <0 0x10200a80 0 0x50>;
        interrupt-parent = <4>; interrupt-controller; #interrupt-cells = <3>; phandle = <1>;
    };
    interrupt-controller@0c000000 {
        compatible = "arm,gic-v3"; interrupt-controller; #interrupt-cells = <3>;
        interrupts = <1 9 0xf04>; interrupt-parent = <4>; phandle = <4>;
        reg = <0 0xc000000 0 0x40000 0 0xc080000 0 0x200000>; };
    reserved-memory {
        #address-cells = <2>; #size-cells = <2>; ranges;
        STATIC_REGIONS
    };
    iommu@10209000 {
        compatible = "mediatek,mt8512-m4u";
        reg = <0 0x10209000 0 0x1000>; interrupts = <0 75 8>;
        #iommu-cells = <1>; mediatek,larbs = <0x2c 0x2d>; phandle = <0x3d>;
    };
    smi@14002000 {
        compatible = "mediatek,mt8512-smi-common", "syscon";
        reg = <0 0x14002000 0 0x1000>; phandle = <9>;
    };
    larb@14003000 {
        compatible = "mediatek,mt8512-smi-larb";
        reg = <0 0x14003000 0 0x1000>; mediatek,smi = <9>; phandle = <0x2c>;
    };
    larb@15002000 {
        compatible = "mediatek,mt8512-smi-larb";
        reg = <0 0x15002000 0 0x1000>; mediatek,smi = <9>; phandle = <0x2d>;
    };
    mdp_larb1 {
        compatible = "mediatek,mdp-larb"; mediatek,larb-id = <1>;
        dma_mask_bit = <34>; dma-ranges = <2 0 0 0x40000000 1 0>;
        iommus = <0x3d 32 0x3d 33>;
    };
    rdma@15007000 {
        compatible = "mediatek,mt8512-mdp-rdma", "mediatek,mt8512-mdp";
        reg = <0 0x15007000 0 0x1000>; interrupts = <0 147 8>;
        iommus = <0x3d 32>; mediatek,larb = <0x2d>;
    };
    wrot@1500a000 {
        compatible = "mediatek,mt8512-mdp-wrot";
        reg = <0 0x1500a000 0 0x1000>; interrupts = <0 150 8>;
        iommus = <0x3d 33>; mediatek,larb = <0x2d>; phandle = <0x49>;
    };
    rdma0@15007000 {
        compatible = "mediatek,mdp"; interrupts = <0 147 8>;
        iommus = <0x3d 32>; mediatek,mdp_larb = <0x2d>;
        mdp_rdma = <0x46>; mdp_wrot0 = <0x49>; phandle = <0x46>;
    };
    hwtcon_v2@14000000 {
        compatible = "mediatek,hwtcon_v2";
        reg = <0 0x14000000 0 0x10000 0 0x15000000 0 0x10000>;
        interrupts = <0 172 8 0 184 8 0 183 8 0 195 8 0 197 8 0 179 8 0 180 8>;
        iommus = <0x3d 0 0x3d 1 0x3d 2 0x3d 3 0x3d 4 0x3d 5 0x3d 6 0x3d 8 0x3d 9 0x3d 7>;
        mediatek,larb = <0x2c>; memory-region = <0x3e>;
        epd {
            dual_mode = <1>; cfa_panel = <0>;
            display_width = <1272>; display_height = <1696>;
            panel_width = <1272>; panel_height = <1696>;
        };
    };
    cpus {
        #address-cells = <1>; #size-cells = <0>;
        cpu@0 { reg = <0>; device_type = "cpu"; compatible = "arm,cortex-a53"; enable-method = "psci"; };
        cpu@1 { reg = <1>; device_type = "cpu"; compatible = "arm,cortex-a53"; enable-method = "psci"; };
    };
};
""".replace("STATIC_REGIONS", "\n".join(
    f"{name} {{ reg = <0 {a:#x} 0 {b-a:#x}>; "
    + ('compatible = "mediatek,pipeline-reserved-memory"; phandle = <0x3e>; '
       if name == "pipeline_region" else "")
    + ("" if any(lo <= a < b <= hi for lo, hi in ram_map.BANKS) else "no-map;") + " };"
    for name, (a, b) in ram_map.STATIC.items()))


def reader_dtb(folder):
    """Opt into the synthetic AO5 tree for reader and scheduler tests only."""
    if os.getenv("ZERO_SYNTHETIC_DTB") != "1":
        return amaro.LIVE_DTB
    dtb = Path(folder) / "synthetic.dtb"
    subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", dtb],
                   input=DTS.encode(), check=True)
    return dtb


def records():
    header = b"INKROOM1" + struct.pack("<5H", 1, 0, 1, 1, 1) + b"Fixture\0Zero\0"
    anchor = struct.pack("<4H", 1, 1, 1, 0)
    volume = [header, anchor + b"Chapter one\0\0"] + [anchor + b"A page of text.\0\0"] * 3
    volume += [bytes(6912)] * 8
    index = b"INKSHLF2" + struct.pack("<3HB", 1, 1, 1 + len(volume), 0)
    # Ask for checkpoints. None may be sent for an unreadable screen.
    index = index.ljust(128, b"\0") + b"INKSAVE1" + bytes(4)
    return [(0, data) for data in [index, *volume]]


@unittest.skipUnless(sys.platform == "darwin", "Mac QEMU and native font atlas required")
class NativeFaults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        atlas, _ = amaro.room.fonts(amaro.OUT)
        tmp = tempfile.TemporaryDirectory(dir=amaro.OUT)
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        dtb = cls.root / "fixture.dtb"
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", dtb],
                       input=DTS.encode(), check=True)
        cls.args = amaro.build(True, dtb=dtb, book=True, atlas=atlas)
        assert "-kernel" in cls.args and "-bios" not in cls.args

    def launch(self, damage=None, *, missing=False, keys=b"rq"):
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            drive = []
            if not missing:
                path = Path(tmp) / "fixture.raw"
                card.create(path, records=records())
                if damage:
                    offset, replacement = damage
                    with path.open("r+b") as file:
                        file.seek(offset)
                        file.write(replacement)
                path.chmod(0o400)
                before = path.stat()
                drive = card.drive(path)
                self.assertIn("snapshot=on", drive[1])
            cmd = self.args + drive + ["-display", "none", "-serial", "stdio"]
            result = subprocess.run(cmd, input=keys, capture_output=True, timeout=15, check=True)
            if not missing:
                after = path.stat()
                self.assertEqual((before.st_size, before.st_mtime_ns, before.st_blocks),
                                 (after.st_size, after.st_mtime_ns, after.st_blocks))
            output = result.stdout.decode()
            self.assertIn("PASS AO5", output)
            self.assertTrue(output.endswith("DONE micro\n"), output)
            return output

    def test_transient_shelf_read(self):
        # Inject one host EIO on the first sector of the shelf. QEMU's
        # SD model logs the read failure without propagating an error bit.
        # The reader must reject the invalid data and reread it on Retry.
        path = self.root / "transient.raw"
        card.create(path, records=records())
        path.chmod(0o400)
        before = path.stat()
        drive = card.drive(path)
        rules = self.root / "once.conf"
        rules.write_text('[inject-error]\nevent = "none"\nerrno = "5"\n'
                         f'sector = "{card.DATA + card.CLUSTER}"\n'
                         'once = "on"\nimmediately = "on"\n')
        config = str(rules.absolute()).replace(",", ",,")
        drive[1] = drive[1].replace("file=", f"file=blkdebug:{config}:", 1)
        uart, guest = socket.socketpair()
        uart.settimeout(10)
        with uart, guest, uart.makefile("rb") as console:
            fd = guest.fileno()
            args = self.args + drive + ["-display", "none", "-qmp", "stdio",
                                       "-chardev", f"socket,id=uart,fd={fd}",
                                       "-serial", "chardev:uart"]
            with subprocess.Popen(args, pass_fds=(fd,), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as vm:
                guest.close()

                def qmp(name, **arguments):
                    print(json.dumps(dict(execute=name, arguments=arguments)), file=vm.stdin, flush=True)
                    while True:
                        msg = json.loads(vm.stdout.readline())
                        if "event" not in msg:
                            self.assertNotIn("error", msg)
                            return msg["return"]

                try:
                    self.assertIn("QMP", json.loads(vm.stdout.readline()))
                    qmp("qmp_capabilities")
                    for prefix in (b"PASS EL0", b"PASS ARM32", b"PASS AO5", b"ERROR eMMC shelf"):
                        line = console.readline()
                        self.assertTrue(line.startswith(prefix), line)
                    screen = self.root / "unavailable.ppm"
                    qmp("screendump", filename=str(screen.absolute()))
                    fmt, dims, depth, data = screen.read_bytes().split(b"\n", 3)
                    self.assertEqual((fmt, dims, depth), (b"P6", b"1272 1696", b"255"))
                    for top, bottom in [(734, 797), (958, 1054)]:
                        region = data[top*1272*3:bottom*1272*3]
                        self.assertGreater(max(region) - min(region), 128)
                    for down in (True, False):
                        qmp("input-send-event", events=[
                            {"type": "abs", "data": {"axis": "x", "value": 809*32767//1272}},
                            {"type": "abs", "data": {"axis": "y", "value": 1006*32767//1696}},
                            {"type": "btn", "data": {"button": "left", "down": down}},
                        ])
                    self.assertTrue(console.readline().startswith(b"INKSAVE1 0 1 1 0 0 0"))
                    self.assertTrue(console.readline().startswith(b"ROOM Home page=1 "))
                    uart.sendall(b"q")
                    self.assertEqual(console.readline().strip(), b"DONE micro")
                    self.assertEqual(vm.wait(timeout=5), 0)
                    self.assertEqual(vm.stderr.read().count("sd_blk_read: read error"), 1)
                finally:
                    if vm.poll() is None:
                        vm.kill()
        self.assertEqual(before.st_mtime_ns, path.stat().st_mtime_ns)

    def test_missing_card(self):
        output = self.launch(missing=True)
        self.assertEqual(output.count("ERROR eMMC volume"), 2, output)
        self.assertNotIn("ROOM ", output)

    def test_bad_records(self):
        base = (card.DATA + card.CLUSTER) * card.SECTOR
        for offset, data, reason in [
            (510, b"XX", "volume"),
            (base, b"X", "shelf"),
            (base + 8, b"\xff\xff", "shelf"),
            (base + 14, b"\x01", "shelf"),
            (base + card.PAGE - 1, b"X", "shelf"),
            (base + card.PAGE + 8, b"\x00\x00", "book"),
            (base + card.PAGE + 18, b"\xff", "book"),
            (base + 2*card.PAGE + 6, b"\xff\xff", "record"),
            (base + 3*card.PAGE - 1, b"X", "record"),
        ]:
            with self.subTest(offset=offset):
                output = self.launch((offset, data))
                self.assertEqual(output.count("ERROR eMMC " + reason), 2, output)
                self.assertNotIn("ROOM ", output)
                self.assertNotIn("INKSAVE1 ", output)

    def test_first_page_failure_keeps_previous_position(self):
        page = (card.DATA + card.CLUSTER) * card.SECTOR + 4*card.PAGE
        output = self.launch((page + 8, b"\xff"), keys=b"rrq")
        self.assertIn("ROOM Home ", output)
        self.assertNotIn("ROOM Read ", output)
        self.assertEqual(output.count("ERROR eMMC record"), 2, output)
        self.assertEqual(output.count("INKSAVE1 "), 1, output)

    def test_valid_book(self):
        output = self.launch(keys=b"rq")
        self.assertIn("ROOM Home ", output)
        self.assertIn("ROOM Read ", output)
        self.assertNotIn("ERROR", output)


if __name__ == "__main__":
    unittest.main()
