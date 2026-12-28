"""Generate a disposable ext4 user store with the saved PW7 volume offset.

Only fresh private files are formatted. The geometry, offset and filesystem
family reflect the saved inventory. GPT metadata, ext4 options and contents
are synthetic simulator inputs.
"""
from dataclasses import dataclass, replace
import errno
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import tempfile

from . import book_image, storage_fixture
from stock.arm32 import layout, user_superblock

P10_LBA, END_LBA, _ = layout.CAPTURE[-1]
BLOCK = 4096
GUARD = bytes(range(256)) * 32
FS_LBA = P10_LBA + len(GUARD) // 512
FS_START = FS_LBA * 512
BLOCKS = (END_LBA - FS_LBA) // 8
IMAGE = 3 << 20
INODE = FS_START + 4 * BLOCK + 11 * 256
ROOT = FS_START + 27 * BLOCK
_METADATA = (2, 3, 8, *range(16, 24), 24, 32, *range(216, 224), 37)


@dataclass(frozen=True)
class Fixture:
    path: Path
    order: tuple[int, ...]  # Absolute CMD17 user-store LBAs. GPT is separate.
    sectors: frozenset[int]
    payload_sectors: frozenset[int]
    mutations: dict[str, tuple[int, bytes]]
    depth: int
    extent: int
    inode: int = INODE
    root: int = ROOT
    archive_profile: dict | None = None


def _run(directory, name, *args):
    exe = shutil.which(name)
    if not exe:
        for prefix in ("/opt/homebrew", "/usr/local"):
            path = Path(prefix) / "opt/e2fsprogs/sbin" / name
            if path.is_file():
                exe = str(path)
                break
    if not exe:
        raise ValueError(f"{name} from e2fsprogs is required for the ext4 simulator")
    return subprocess.run([str(Path(exe).absolute()), *args], check=True, cwd=directory,
                          capture_output=True, text=True, timeout=45,
                          env=dict(os.environ, LC_ALL="C")).stdout


def _format(folder, payload, *, archive=False):
    contents = folder / "contents"
    contents.mkdir(mode=0o700)
    destination = contents
    if archive:
        destination = contents / "edata"
        destination.mkdir(mode=0o700)
    with (destination / "ZERO.BIN").open("xb") as stream:
        stream.write(payload)
    volume = folder / "volume"
    with volume.open("xb") as stream:
        stream.truncate(BLOCKS * BLOCK)
    features = "none,extent,filetype,sparse_super,large_file"
    options = ["-N", "32768", "-m", "0"]
    if archive:
        # Model the older firmware's requested capabilities only. No
        # encryption policy or secret is supplied to this synthetic disk.
        features += (",resize_inode,dir_index,ext_attr,has_journal,huge_file,flex_bg,"
                     "metadata_csum,64bit,dir_nlink,extra_isize,encrypt")
        options = ["-i", "32768", "-e", "remount-ro"]
    _run(folder, "mke2fs", "-q", "-F", "-t", "ext4", "-b", str(BLOCK), "-I", "256",
         "-g", "32768", *options, "-O", features, "-E", "nodiscard,lazy_journal_init=1",
         "-d", contents.name, volume.name, str(BLOCKS))
    if archive:
        _run(folder, "tune2fs", "-r", "89600", volume.name)
    _run(folder, "e2fsck", "-fn", volume.name)
    if archive:
        _run(folder, "debugfs", "-R", "dump /edata/ZERO.BIN witness", volume.name)
        with (folder / "witness").open("rb") as stream:
            if stream.read(len(payload) + 1) != payload:
                raise ValueError("Archived layout fixture lost the candidate")
    return volume


def _block_map(volume, payload):
    """Use e2fsprogs as an independent witness of the file's physical blocks."""
    def debug(command):
        return _run(volume.parent, "debugfs", "-R", command, volume.name)

    if debug("blocks <2>").split() != ["27"]:
        raise ValueError("Unexpected ext4 root allocation")
    extents = debug("extents /ZERO.BIN").splitlines()
    leaves, data = [], {}
    for line in extents[1:]:
        # Rows use "level/depth entry/count logical - last disk [- last] length".
        fields = re.fullmatch(r"\s*(\d+)/\s*(\d+)\s+\d+/\s*\d+\s+(\d+)\s+-\s+(\d+)"
                              r"\s+(\d+)(?:\s+-\s+(\d+))?\s+(\d+)\s*", line)
        if not fields:
            raise ValueError("Unexpected debugfs extent listing")
        level, depth, start, end, block, last, size = map(int, fields.groups("0"))
        if depth > 1 or level > depth or not 32 <= block < 4900:
            raise ValueError("Unsupported ext4 allocation")
        if level < depth:
            leaves.append(block)
            continue
        if (not size or size != end - start + 1 or size != last - block + 1
                or end >= len(payload) // BLOCK or last >= 4900):
            raise ValueError("Unexpected ext4 data range")
        for i in range(size):
            data[start + i] = block + i
    blocks = [*leaves, *data.values()]
    if (not data or len(leaves) > 4 or len(set(blocks)) != len(blocks)
            or list(data) != sorted(data)
            or sorted(blocks) != sorted(map(int, debug("blocks /ZERO.BIN").split()))):
        raise ValueError("Inconsistent ext4 block witnesses")
    return leaves, data


def _copy_sparse(source, target):
    # A full ext4 volume is over 11 GiB. Fail instead of silently copying
    # the entire image on filesystems without useful sparse-file support.
    cursor = copied = 0
    while cursor < BLOCKS * BLOCK:
        try:
            start = os.lseek(source, cursor, os.SEEK_DATA)
        except OSError as error:
            if error.errno == errno.ENXIO:
                break
            raise
        end = os.lseek(source, start, os.SEEK_HOLE)
        copied += end - start
        if not cursor <= start < end <= BLOCKS * BLOCK or copied > 128 << 20:
            raise ValueError("Expected sparse ext4 fixture storage")
        target.seek(FS_START + start)
        while start < end:
            chunk = os.pread(source, min(1 << 20, end - start), start)
            if not chunk:
                raise OSError("Truncated ext4 fixture")
            target.write(chunk)
            start += len(chunk)
        cursor = end


def _inspect(path, payload, leaves, data):
    depth = int(bool(leaves))
    extent = FS_START + leaves[0] * BLOCK + 12 if leaves else INODE + 52
    with path.open("rb") as stream:
        def read(pos, length):
            return os.pread(stream.fileno(), length, pos)
        if (read(P10_LBA * 512, len(GUARD)) != GUARD
                or read(FS_START + 1024 + 4, 4) != struct.pack("<I", BLOCKS)
                or read(FS_START + BLOCK, 12) != struct.pack("<3I", 2, 3, 4)
                or read(ROOT + 44, 16) != struct.pack("<IHBB8s", 12, 4052, 8, 1, b"ZERO.BIN")
                or read(INODE + 46, 2) != struct.pack("<H", depth)):
            raise ValueError("Unexpected generated ext4 layout")
        # Verify every file byte in the final card, reconstructing sparse holes.
        blank = bytes(BLOCK)
        for i in range(len(payload) // BLOCK):
            block = read(FS_START + data[i] * BLOCK, BLOCK) if i in data else blank
            if block != payload[i*BLOCK:(i+1)*BLOCK]:
                raise ValueError("File differs from input on the synthetic card")
        first = data[min(data)]
        bitmap = FS_START + 2 * BLOCK + first // 8
        byte = read(bitmap, 1)[0]
        if not {8, IMAGE // BLOCK, len(payload) // BLOCK - 1}.issubset(data):
            raise ValueError("Missing executable or shelf data")

        def flip(offset):
            return offset, bytes([read(offset, 1)[0] ^ 1])

        mutations = {
            "dirty": (FS_START + 1024 + 58, bytes(2)),
            "incompatible": (FS_START + 1024 + 96, struct.pack("<I", 0x46)),
            "wrong_name": (ROOT + 52, b"X"),
            "bad_inode": (INODE, struct.pack("<H", 0xA1FF)),
            "escaped_extent": (extent + 8, struct.pack("<I", BLOCKS)),
            "damaged_payload": flip(FS_START + first * BLOCK),
            "damaged_shelf": flip(FS_START + data[IMAGE // BLOCK] * BLOCK + 16),
            "truncated": (INODE + 4, struct.pack("<I", len(payload) - 1)),
            "missing_bitmap": (bitmap, bytes([byte & ~(1 << (first % 8))])),
            "bad_root": (ROOT + 4, bytes(2)),
        }
        if any(read(pos, len(b)) == b for pos, b in mutations.values()):
            raise ValueError("Fixture mutation would leave bytes unchanged")

    def sectors(blocks):
        return tuple(FS_LBA + b * 8 + j for b in blocks for j in range(8))
    payload_sectors = sectors(data.values())
    order = tuple(FS_LBA + i for i in _METADATA) + sectors(leaves) + payload_sectors
    return Fixture(path, order, frozenset(order), frozenset(payload_sectors), mutations, depth, extent)


def _archive(path):
    with path.open("rb") as stream:
        info = user_superblock.inspect(lambda pos, n: os.pread(
            stream.fileno(), n, P10_LBA * 512 + pos))
    if (info["status"] != "matched" or not info["archive_settings_match"]
            or info["demo_geometry_match"]):
        raise ValueError("Expected both 5.20.3 model headers to match")
    # A correct rejection reads the primary superblock and nothing else
    # inside the filesystem. No metadata supplied by the guest expands this list.
    order = (FS_LBA + 2, FS_LBA + 3)
    return Fixture(path, order, frozenset(order), frozenset(), {}, 0, 0, archive_profile=info)


def build(folder: Path, payload: bytes, *, damage=None, archive=False) -> Fixture:
    """Create a synthetic card only in a fresh, private temporary directory."""
    info = folder.lstat()
    if (not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700
            or info.st_uid != os.getuid() or any(folder.iterdir())):
        raise ValueError("Expected an empty private fixture directory")
    if (not isinstance(payload, bytes) or not IMAGE + 3 * BLOCK <= len(payload) <= IMAGE + (16 << 20)
            or len(payload) % (2 * BLOCK) != BLOCK):
        raise ValueError("Expected an aligned 3 MiB reader and bounded shelf")
    path = folder / "guest.raw"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        if archive and damage is not None:
            raise ValueError("Archived layout uses an intact filesystem")
        volume = _format(Path(tmp), payload, archive=archive)
        if not archive:
            leaves, data = _block_map(volume, payload)
        staging = Path(tmp) / "card"
        with volume.open("rb") as source, staging.open("x+b") as card:
            card.truncate(book_image.SECTORS * 512)
            for offset, region in storage_fixture.make_metadata().items():
                card.seek(offset)
                card.write(region)
            card.seek(0)
            card.write(book_image.MARKER)
            card.seek(P10_LBA * 512)
            card.write(GUARD)
            _copy_sparse(source.fileno(), card)
            card.flush()
            result = _archive(staging) if archive else _inspect(staging, payload, leaves, data)
            # Faults are applied only to this still-open new fixture, never
            # to an existing file or through a caller-provided offset.
            if damage is not None:
                if damage == "bad_table":
                    position, value = storage_fixture.ALTERNATE, b"X"
                elif damage in result.mutations:
                    position, value = result.mutations[damage]
                else:
                    raise ValueError("Unknown simulated media fault")
                card.seek(position)
                if card.write(value) != len(value):
                    raise OSError("Short fixture fault injection")
                card.flush()
                if os.pread(card.fileno(), len(value), position) != value:
                    raise OSError("Fixture fault injection failed")
            os.fchmod(card.fileno(), 0o400)
        # Publish only the requested fixture. Never replace another file.
        os.link(staging, path)
        return replace(result, path=path)
