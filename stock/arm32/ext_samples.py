"""Synthetic ext4 superblocks for offline tests of the AO5 user store."""
from pathlib import Path
import tempfile

from qemu.user_fixture import _run
from . import layout, user_mount


_BLOCK = {"modern": 4096, "sim": 4096, "1k": 1024, "2k": 2048, "archive": 4096}
_SIZE = user_mount.LOOP_SECTORS * layout.SECTOR


def sample(profile: str) -> bytes:
    """Return the 1024-byte primary superblock from a fresh checked volume."""
    return headers(profile)[0]


def headers(profile: str) -> tuple[bytes, bytes]:
    """Read both copies from disk independently of the verification code."""
    if not isinstance(profile, str) or profile not in _BLOCK:
        raise ValueError("Unknown synthetic ext4 profile")
    block = _BLOCK[profile]
    features = "none,extent,filetype,sparse_super,large_file"
    options = ["-N", "32768", "-m", "0"]
    if profile == "archive":
        # Model the archived 5.20.3 option set. The encrypt flag only
        # advertises support, with no keys or encryption policies installed.
        features += (",resize_inode,dir_index,ext_attr,has_journal,huge_file,flex_bg,"
                     "metadata_csum,64bit,dir_nlink,extra_isize,encrypt")
        options = ["-i", "32768", "-e", "remount-ro"]
    elif profile != "sim":
        features += ",64bit,metadata_csum,has_journal"
        options += ["-J", "size=8"]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        volume = folder / "volume"
        with volume.open("xb") as stream:
            volume.chmod(0o600)
            stream.truncate(_SIZE)
        # Keep the entire post-offset span, including the partial trailing
        # block. Only complete blocks belong to the filesystem.
        _run(folder, "mke2fs", "-q", "-F", "-t", "ext4", "-b", str(block),
             "-I", "256", "-g", str(8 * block), *options,
             "-O", features, "-E", "nodiscard,lazy_itable_init=1,lazy_journal_init=1",
             volume.name, str(_SIZE // block))
        if profile == "archive":
            _run(folder, "tune2fs", "-r", "89600", volume.name)
        info = volume.stat()
        if info.st_size != _SIZE or info.st_blocks * 512 > 64 << 20:
            raise ValueError("Expected a sparse full-length synthetic user store")
        _run(folder, "e2fsck", "-fn", volume.name)
        with volume.open("rb", buffering=0) as stream:
            stream.seek(1024)
            data = stream.read(1024)
            # Offsets for these explicit e2fsprogs profiles in filesystem bytes.
            stream.seek({1024: 8193, 2048: 16384, 4096: 32768}[block] * block)
            second = stream.read(1024)
        if len(data) != 1024 or len(second) != 1024:
            raise ValueError("Short synthetic superblock")
        return data, second
