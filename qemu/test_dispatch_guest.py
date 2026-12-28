"""Run the ARM dispatcher with synthetic RAM only on QEMU's standard virt board."""
import mmap
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
import zlib

from . import dispatch_image as image, dispatch_return as trial, entry_audit

QEMU = shutil.which("qemu-system-arm")
START = 0x41000000
ENTRY = 0x46008000
SIZES = {"minimum": (40, 1), "unaligned": (81, 4099), "maximum": (512 << 10, 16 << 20)}


def _inputs(tree_size, shelf_size):
    # Check the loader as a byte transport independently of the AO5 packer.
    # The "reader" is one ARM branch to itself, so the test can inspect the
    # entry registers and every copied byte before any reader code runs.
    kernel = bytearray(bytes(range(256)) * (image.KERNEL_SIZE // 256))
    struct.pack_into("<I", kernel, ENTRY - image.ACTIVE, 0xeafffffe)
    tree, shelf = b"T" * tree_size, b"S" * shelf_size
    header = struct.pack("<8I", 0x314d525a, 1, len(kernel), len(tree), len(shelf),
                         zlib.crc32(kernel), zlib.crc32(tree), zlib.crc32(shelf))
    return header.ljust(512, b"\0"), (
        (image.KERNEL_OFFSET, image.ACTIVE, bytes(kernel)),
        (image.TREE_OFFSET, 0x44000000, tree),
        (image.SHELF_OFFSET, 0x48000000, shelf),
    )


def _stage(memory, loader, header, parts, code):
    # ldr r0, bootargs / ldr r1, dispatcher / bx r1. The invalid handoff
    # deliberately supplies the wrong bootargs address before stack setup.
    stub = struct.pack("<5I", 0xe59f0004, 0xe59f1004, 0xe12fff11,
                       0x40000200 if code < 0 else 0x40000100, image.LOADER)
    trial._place(memory, START, stub)
    trial._place(memory, image.LOADER, loader)
    trial._place(memory, image.BASE, header)
    for offset, address, data in parts:
        trial._place(memory, image.BASE + offset, data)
        trial._place(memory, address, trial.FILL * len(data))
    if 1 <= code <= 4:
        # Challenge the final byte of each protected range, including the
        # unused header padding and the odd-length tail of each data block.
        offset, _, data = ((0, None, header), *parts)[code - 1]
        memory[image.BASE - 0x40000000 + offset + len(data) - 1] ^= 1


def _run(folder):
    args = [QEMU, "-machine", "virt,memory-backend=memory", "-cpu", "cortex-a15",
            "-m", "256M", "-accel", "tcg", "-nodefaults", "-display", "none",
            "-no-reboot", "-nic", "none", "-qmp", "stdio",
            "-object", "memory-backend-file,id=memory,size=256M,mem-path=ram,share=on",
            "-device", f"loader,addr={START},cpu-num=0"]
    with subprocess.Popen(args, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          bufsize=0) as vm:
        try:
            mon = entry_audit.Monitor(vm, seconds=10)
            if mon.command("query-block"):
                raise RuntimeError("Unexpected attached storage")
            while True:
                regs = {name: int(value, 16) for name, value in
                        re.findall(r"\b(R\d\d)=([0-9a-fA-F]+)", mon.regs())}
                if regs["R15"] in (trial.PARK, ENTRY):
                    break
                time.sleep(.005)
            mon.command("quit")
            if vm.wait(timeout=5) or mon.resets:
                raise RuntimeError("Unexpected exit or reset")
            return regs
        finally:
            if vm.poll() is None:
                vm.kill()
                vm.wait(timeout=5)


@unittest.skipUnless(QEMU and shutil.which("rustc"), "needs qemu-system-arm and rustc")
class DispatchGuest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = subprocess.check_output(
            ["rustc", "--print", "target-libdir", "--target", "armv7a-none-eabi"], text=True)
        if not any(Path(target.strip()).glob("libcore-*.rlib")):
            raise unittest.SkipTest("needs Rust armv7a-none-eabi")

    def test_dispatch(self):
        for size, pair in SIZES.items():
            header, parts = _inputs(*pair)
            for cfg, codes in ((None, (-1, 0, 1, 2, 3, 4)), ("bad_copy", (5,)), ("cut_copy", (6,))):
                loader = trial._loader(header, cfg)
                for code in codes:
                    with self.subTest(size=size, code=code), tempfile.TemporaryDirectory() as tmp:
                        # A fresh sparse file exposes only simulated RAM to the observer.
                        with (Path(tmp) / "ram").open("x+b") as ram:
                            ram.truncate(256 << 20)
                            with mmap.mmap(ram.fileno(), 0) as memory:
                                _stage(memory, loader, header, parts, code)
                                regs = _run(tmp)
                                self._check(memory, regs, parts, code)

    def _check(self, memory, regs, parts, code):
        self.assertEqual(regs["R15"], ENTRY if code == 0 else trial.PARK)
        if code == 0:
            self.assertEqual((regs["R00"], regs["R01"], regs["R02"]), (0, 0, 0x44000000))
        marker = bytes(16) if code < 0 else trial._record(code)
        self.assertEqual(trial._span(memory, trial.RECORD, 4096), marker.ljust(4096, b"\0"))
        if code < 0:
            self.assertEqual(trial._span(memory, trial.STACK, 0xf000), bytes(0xf000))
        for _, address, data in parts:
            length = len(data) if code in (0, 5) else 0
            if code == 6 and address == image.ACTIVE:
                length = 0x180000
            expected = bytearray(data[:length] + trial.FILL * (len(data) - length))
            if code == 5 and address == image.ACTIVE:
                expected[ENTRY - image.ACTIVE] ^= 1
            # Check the adjacent bytes too, especially for unaligned copies.
            got = trial._span(memory, address - 4, len(data) + 8)
            self.assertTrue(got == bytes(4) + expected + bytes(4), f"Wrong copy at {address:#x}")


if __name__ == "__main__":
    unittest.main()
