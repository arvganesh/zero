"""Build and compare the sample reader locally and under ARM Linux."""
import argparse
import os
from pathlib import Path
import selectors
import struct
import subprocess
import sys
import tempfile
import time
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from qemu.book_image import SAMPLE, pages
from run import ramdisk

OUT = ROOT / "target/stock-arm32"
ARM = "armv7-unknown-linux-musleabihf"


def verify_png(path, signature):
    image = path.read_bytes()
    assert image[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    blocks = {}
    while pos < len(image):
        size, kind = struct.unpack_from(">I4s", image, pos)
        end = pos + 8 + size
        assert zlib.crc32(image[pos+4:end]) == struct.unpack_from(">I", image, end)[0]
        blocks[kind] = image[pos+8:end]
        pos = end + 4
    assert blocks[b"IHDR"] == struct.pack(">IIBBBBB", 1272, 1696, 1, 0, 0, 0, 0)
    assert not blocks[b"IEND"]
    rows = zlib.decompress(blocks[b"IDAT"])
    assert len(rows) == 160 * 1696 and not any(rows[::160])
    h = 0xcbf29ce484222325
    for i in range(0, 1272 * 1696, 1009):
        y, x = divmod(i, 1272)
        pixel = 255 if rows[y * 160 + 1 + x // 8] & (128 >> (x % 8)) else 0
        h = ((h ^ pixel) * 0x100000001b3) & ((1 << 64) - 1)
    assert h == signature


def linux(binary, expected):
    initrd = OUT / "reader.cpio"
    initrd.write_bytes(ramdisk(binary.read_bytes()))
    args = ["qemu-system-aarch64", "-M", "virt", "-cpu", "cortex-a53",
            "-m", "512M", "-accel", "tcg", "-nographic", "-monitor", "none",
            "-nic", "none", "-no-reboot", "-kernel", "target/Image",
            "-initrd", initrd, "-append", "console=ttyAMA0 quiet panic=1 rdinit=/init"]
    output = bytearray()
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as vm:
        try:
            deadline = time.monotonic() + 45
            with selectors.DefaultSelector() as sel:
                sel.register(vm.stdout, selectors.EVENT_READ)
                while b"DONE stock" not in output and sel.select(max(0, deadline - time.monotonic())):
                    data = os.read(vm.stdout.fileno(), 4096)
                    if not data:
                        break
                    output.extend(data)
        finally:
            if vm.poll() is None:
                vm.terminate()
    (OUT / "linux.log").write_bytes(output)
    if expected.strip() not in output.decode(errors="replace").replace("\r", ""):
        raise RuntimeError(output.decode(errors="replace")[-1800:] or "No ARM guest output")
    print("PASS ARM32 Linux guest matches native signatures")


def main():
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("--qemu", action="store_true", help="requires target/Image")
    args = options.parse_args()
    OUT.mkdir(exist_ok=True, parents=True)
    os.environ.update(CARGO_TARGET_DIR=str(OUT), INKLAB_PAGES=str(OUT / "book.bin"),
                      CARGO_TARGET_ARMV7_UNKNOWN_LINUX_MUSLEABIHF_LINKER="rust-lld",
                      TMPDIR=str(OUT))
    records = pages(SAMPLE)
    (OUT / "book.bin").write_bytes(b"".join(
        struct.pack("<QH", sig, len(text)) + text for sig, text in records))
    flags = ["--manifest-path", "stock/arm32/Cargo.toml", "--locked", "--release"]
    for cmd in [["test", *flags], ["build", *flags], ["build", *flags, "--target", ARM]]:
        subprocess.run(["cargo", *cmd], check=True)
    native = OUT / "release/inklab-stock"
    binary = OUT / ARM / "release/inklab-stock"
    elf = binary.read_bytes()
    assert elf[:6] == b"\x7fELF\x01\x01" and elf[18:20] == b"\x28\0"
    offset, = struct.unpack_from("<I", elf, 28)
    stride, count = struct.unpack_from("<HH", elf, 42)
    assert all(struct.unpack_from("<I", elf, offset + i * stride)[0] not in (2, 3)
               for i in range(count))
    expected = "".join(f"PAGE {i} {sig:016x}\n" for i, (sig, _) in enumerate(records, 1))
    expected += f"PASS pages={len(records)} size=1272x1696\nDONE stock\n"
    assert subprocess.check_output([native], text=True) == expected
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        for i, (signature, _) in enumerate(records, 1):
            name = Path(tmp) / f"page-{i}.png"
            cmd = [native, "--png", str(i), name]
            assert subprocess.check_output(cmd, text=True) == expected
            verify_png(name, signature)
            assert subprocess.run(cmd, capture_output=True).returncode != 0
            name.replace(OUT / name.name)
    print(f"PASS {len(records)} native PNGs and static ARM32 ELF at {binary}")
    if args.qemu:
        linux(binary, expected)


if __name__ == "__main__":
    main()
