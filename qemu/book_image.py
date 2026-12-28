"""Create a temporary sparse eMMC card with a single FAT32 book volume."""
from pathlib import Path
from .boot_fit import MAX_FIT
import stat
import struct
import subprocess

MARKER = b"InkLab QEMU disk only - never flash to a Kindle"
SECTOR = 512
SECTORS = 32 * 1024 * 1024  # virtual 16 GiB
START = 2048
VOLUME = 4 * 1024 * 1024
RESERVED = 32
FAT = 2048
BOOT = START + VOLUME
CLUSTER = 16
DATA = START + RESERVED + FAT * 2
PAGE = CLUSTER * SECTOR
SAMPLE = Path("samples/The-Crossing.epub")


def pages(epub):
    if not epub.is_file():
        raise ValueError(f"Expected a local EPUB file at {epub}")
    raw = subprocess.check_output([
        "cargo", "run", "--quiet", "--locked", "--release", "-p", "reader",
        "--features", "inklab/amaro", "--", epub, "--ao5-pages",
    ])
    pos = 0
    result = []
    while pos < len(raw):
        digest, length = struct.unpack_from("<QH", raw, pos)
        pos += 10
        if not 0 < length < PAGE or pos + length > len(raw):
            raise ValueError("Bad reader page")
        result.append((digest, raw[pos:pos + length]))
        pos += length
    if not 1 <= len(result) <= 16384:
        raise ValueError("Expected 1 to 16384 pages")
    return result


def create(path, epub=SAMPLE, *, fit=None, records=None):
    if fit is not None and not 40 <= len(fit) <= MAX_FIT:
        raise ValueError("Invalid boot partition payload length")
    if records is None:
        records = pages(epub)
    if not 1 <= len(records) <= 16384 or any(len(body) >= PAGE for _, body in records):
        raise ValueError("Book record count or length exceeds card limits")
    count = len(records)
    # Never open an existing file or a device. Only the generated sparse
    # card goes to QEMU. The private EPUB is read by the local importer.
    with path.open("xb") as image:
        image.truncate(SECTOR * SECTORS)

        def put(lba, data):
            image.seek(lba * SECTOR)
            image.write(data)

        mbr = bytearray(SECTOR)
        mbr[:len(MARKER)] = MARKER
        struct.pack_into("<B3sB3sII", mbr, 446, 0, b"\x20\x21\0", 0x0c,
                         b"\xfe\xff\xff", START, VOLUME)
        if fit is not None:
            # Separate raw, non-filesystem partition local to the emulator.
            struct.pack_into("<B3sB3sII", mbr, 462, 0, b"\xfe\xff\xff", 0xda,
                             b"\xfe\xff\xff", BOOT, MAX_FIT // SECTOR)
            put(BOOT, fit)
        mbr[510:] = b"\x55\xaa"
        put(0, mbr)

        boot = bytearray(SECTOR)
        boot[:11] = b"\xeb\x58\x90MSDOS5.0"
        struct.pack_into("<HBHBHHBHHHII", boot, 11, SECTOR, CLUSTER, RESERVED, 2,
                         0, 0, 0xf8, 0, 63, 255, START, VOLUME)
        struct.pack_into("<IHHIHH", boot, 36, FAT, 0, 0, 2, 1, 6)
        struct.pack_into("<BBBI11s8s", boot, 64, 0x80, 0, 0x29, 0x414f3501,
                         b"INKLAB     ", b"FAT32   ")
        boot[510:] = b"\x55\xaa"
        info = bytearray(SECTOR)
        clusters = (VOLUME - RESERVED - 2 * FAT) // CLUSTER
        struct.pack_into("<I", info, 0, 0x41615252)
        struct.pack_into("<III", info, 484, 0x61417272, clusters - count - 1, 3 + count)
        info[510:] = b"\x55\xaa"
        for lba in (START, START + 6):
            put(lba, boot)
            put(lba + 1, info)

        entries = [0x0ffffff8, 0x0fffffff, 0x0fffffff, *range(4, count + 3), 0x0fffffff]
        table = struct.pack(f"<{len(entries)}I", *entries)
        for lba in (START + RESERVED, START + RESERVED + FAT):
            put(lba, table)
        root = bytearray(SECTOR)
        root[:12] = b"INKLAB     \x08"
        root[32:44] = b"BOOK    TXT\x21"
        struct.pack_into("<HHHI", root, 32 + 22, 0, 0x5821, 3, count * PAGE)
        put(DATA, root)
        for n, (_, text) in enumerate(records, 1):
            put(DATA + CLUSTER * n, text.ljust(PAGE - 1, b" ") + b"\x0c")
    return [digest for digest, _ in records]


def drive(path):
    """Only attach a generated regular file. Never open a device for probing."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size != SECTOR * SECTORS:
        raise ValueError("Expected a regular InkLab QEMU card image")
    with path.open("rb") as image:
        if image.read(len(MARKER)) != MARKER:
            raise ValueError("Missing InkLab QEMU card marker")
    escaped = str(path.absolute()).replace(",", ",,")
    return ["-drive", f"if=sd,index=0,format=raw,snapshot=on,file={escaped}"]
