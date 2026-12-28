"""Pack InkLab's own test kernel and local DTB for the QEMU reset ROM."""
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib

from .inspect_ao5 import inspect_elf

ENTRY = 0x40008000
DTB = 0x44000000
MAX_FIT = 4 * 1024 * 1024


def flatten(elf):
    """Map initialized PT_LOAD bytes exactly as they appear in guest RAM."""
    if inspect_elf(elf) != ("arm", ENTRY):
        raise ValueError("AO5 requires the ARM32 entry at 0x40008000")
    if struct.unpack_from("<H", elf, 16)[0] != 2:
        raise ValueError("Expected an ELF executable")
    phoff, = struct.unpack_from("<I", elf, 28)
    stride, count = struct.unpack_from("<HH", elf, 42)
    flat = bytearray()
    previous = ENTRY
    for i in range(count):
        kind, off, _, pa, size, mem, flags, _ = struct.unpack_from("<8I", elf, phoff + stride*i)
        if kind != 1:
            continue
        if pa < previous or flags & 3 == 3:
            raise ValueError("Overlapping, unordered or writable executable segments")
        if flags & 2:
            if pa < 0x40200000:
                raise ValueError("Writable segment outside the kernel data block")
        elif pa + mem > 0x40200000:
            raise ValueError("Read-only segment exceeds the shared image block")
        previous = pa + mem
        if size:
            flat.extend(bytes(pa - ENTRY - len(flat)))
            flat.extend(elf[off:off+size])
    if len(flat) < 4:
        raise ValueError("Missing ARM32 entry instruction")
    return bytes(flat)


def pack(kernel_path, tree_path):
    source = kernel_path.read_bytes()
    if b"ZERO-HIGH-RAM" in source:
        raise ValueError("The relocated reader is a direct-load simulation only")
    if b"ZERO-USB-ECM" in source:
        raise ValueError("USB shelf import is a direct-load simulation only")
    if b"ZERO-GPT-RO" in source:
        raise ValueError("The GPT inspector is a direct-load simulation only")
    kernel = flatten(source)
    tree = tree_path.read_bytes()
    if not 40 <= len(tree) <= 0x80000 or struct.unpack_from(">II", tree) != (0xd00dfeed, len(tree)):
        raise ValueError("Invalid AO5 device tree")
    # Use fixed incbin names in a private directory, never interpolate paths
    # provided by the user into device tree source. Neither image is retained.
    source = f"""
/dts-v1/;
/ {{
    description = "InkLab QEMU test only";
    #address-cells = <1>;
    images {{
        inklab {{
            data = /incbin/("micro.bin");
            type = "kernel";
            arch = "arm";
            os = "inklab";
            compression = "none";
            load = <{ENTRY:#x}>;
            entry = <{ENTRY:#x}>;
            hash-1 {{ algo = "crc32"; value = <{zlib.crc32(kernel):#x}>; }};
        }};
        ao5 {{
            data = /incbin/("board.dtb");
            type = "flat_dt";
            arch = "arm";
            compression = "none";
            load = <{DTB:#x}>;
            hash-1 {{ algo = "crc32"; value = <{zlib.crc32(tree):#x}>; }};
        }};
    }};
    configurations {{
        default = "inklab-qemu";
        inklab-qemu {{ kernel = "inklab"; fdt = "ao5"; }};
    }};
}};
"""
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        (directory / "micro.bin").write_bytes(kernel)
        (directory / "board.dtb").write_bytes(tree)
        (directory / "test.dts").write_text(source)
        result = subprocess.check_output(["dtc", "-I", "dts", "-O", "dtb", "-V", "17",
                                          "test.dts"], cwd=directory)
    if len(result) > MAX_FIT:
        raise ValueError("Test FIT exceeds the ROM staging area")
    return result
