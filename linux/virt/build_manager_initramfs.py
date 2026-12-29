#!/usr/bin/env python3
"""Assemble the production p1 boot-manager initramfs.

The initramfs contains the trusted /init (manager-store-init), the pinned
static busybox + musl kexec stack and a generated /etc/bootmgr.conf. All
policy values are embedded in the signed p1 FIT; the stock kernel and stock
initramfs are read as pinned raw slices from the p1 partition itself, so no
payload has to live on the user store. Nothing is read from the user store
until after the initramfs has verified its configuration and store layout.

The newc archive is compressed deterministically with XZ (crc32 check,
1 MiB dictionary, no BCJ filter).  The resulting manager.cpio.xz is the
ramdisk node inside the active FIT.
"""
import argparse
import hashlib
import lzma
import re
import stat
import struct
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = Path("target/gpl-virt")
CACHE = WORK / "bootmgr-assets"
INIT = Path("linux/virt/bootmgr")

MANAGER_INIT_SIZE = 25029
MANAGER_INIT_SHA256 = (
    "267e2129655275fd0b65869efdfc089148bac0a3873d2bef01aafc02405aa86d")

# Pinned assets copied from the QEMU bootmgr-store test cache.
ASSETS = {
    "/bin/busybox": ("busybox",
                     "9b89dbebc390b4b9174a449df18b422892387bf35717a63cf1e0aef5b4e8dcfe"),
    "/usr/sbin/kexec": ("kexec",
                        "aeaf3d4a99831ff56f3af685095e6d293fd0f7e3f5264cef34ba9246aec57e71"),
    "/lib/ld-musl-armhf.so.1": ("ld-musl-armhf.so.1",
                               "30ad527c462b535e1b83932f70f1b6f3b00d999f95683fc1c3a877d0ac8e779e"),
    "/usr/lib/liblzma.so.5": ("liblzma.so.5",
                              "baba3625e55da21be7f2d654de34b94f6ee35374790f804339ab2a7a412e3c0a"),
    "/usr/lib/libz.so.1": ("libz.so.1",
                           "da5dd062f7bb2334452e6da0fffccdd691a4a478a502c4bdadbb3c29bca0bca1"),
    "/usr/lib/libzstd.so.1": ("libzstd.so.1",
                              "064a6aacc93e846882fd46772b89e6e659c16dfe03d0a2928de53f7f1e69c019"),
}

# Stock payload pins (from the owner device FIT and decompressed Image).
ZIMAGE_MAGIC = bytes.fromhex("18286f01")
STOCK_IMAGE = Path("/tmp/inklab-fit/kernel-image.bin")
STOCK_IMAGE_SIZE = 20351356
STOCK_IMAGE_SHA256 = (
    "602383217aaded436fbdbc9cf78ffeea2a95c8f4eff31397a8e38df412118ff4")
STOCK_INITRD_RAW = Path("/tmp/inklab-fit/rd-dev.cpio")
STOCK_INITRD_RAW_SIZE = 2778624
STOCK_INITRD_RAW_SHA256 = (
    "e483de780be3b6d15fa01500e3a47ab2954edb547108563a1601eec9db196a35")

# Deterministic XZ encoding of the stock initrd (see xz_stock_initrd).
STOCK_INITRD_XZ_SIZE = 1773640
STOCK_INITRD_XZ_SHA256 = (
    "31938389eb4d4bd06b657676f98e33369a80799496e8529d8c15a39b148a694a")

# Stock zImage rebuilt with the stock Image compressed using the kernel's
# ARM XZ settings (scripts/xz_wrap.sh).  Filled in by the stock-xz build.
DEFAULT_STOCK_KERNEL = Path("target/gpl-repro/stock-xz/zImage")
DEFAULT_STOCK_KERNEL_SIZE = 4984144
DEFAULT_STOCK_KERNEL_SHA256 = (
    "2840b3c8ec7fd1464f1b8ac85743db10a7fb95eee8236583e05e3dd53835a5a9")
# The decompressor rodata also contains a false-positive XZ magic at 25,568;
# only the pinned stream offset decodes the stock Image.
STOCK_KERNEL_XZ_OFFSET = 25924

DEFAULT_P1_DEV = "/dev/mmcblk0p1"
DEFAULT_P1_BYTES = 13631488


def digest(data):
    return hashlib.sha256(data).hexdigest()


def xz_manager(data):
    return lzma.compress(
        data, format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC32,
        filters=[{"id": lzma.FILTER_LZMA2,
                  "preset": 9 | lzma.PRESET_EXTREME,
                  "dict_size": 1 << 20}])


def xz_stock_initrd():
    """Return the deterministic XZ encoding of the pinned stock initrd raw."""
    raw = STOCK_INITRD_RAW.read_bytes()
    if len(raw) != STOCK_INITRD_RAW_SIZE or digest(raw) != STOCK_INITRD_RAW_SHA256:
        raise SystemExit(f"stock initrd raw pin mismatch: {STOCK_INITRD_RAW}")
    data = lzma.compress(
        raw, format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC32,
        filters=[{"id": lzma.FILTER_LZMA2,
                  "preset": 9 | lzma.PRESET_EXTREME,
                  "dict_size": 1 << 20}])
    if (len(data) != STOCK_INITRD_XZ_SIZE or
            digest(data) != STOCK_INITRD_XZ_SHA256):
        raise SystemExit("stock initrd XZ pin mismatch (encoder changed?)")
    return data


def decode_xz_strict(data, expected_size=None, expected_sha256=None):
    """Decode exactly one XZ stream and verify optional size/hash pins."""
    obj = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
    try:
        out = obj.decompress(data)
    except lzma.LZMAError as error:
        raise SystemExit(f"XZ decode error: {error}")
    if not obj.eof:
        raise SystemExit("truncated XZ stream")
    if obj.unused_data:
        raise SystemExit("trailing bytes after XZ stream")
    if expected_size is not None and len(out) != expected_size:
        raise SystemExit(f"XZ output size {len(out)} != {expected_size}")
    if expected_sha256 is not None and digest(out) != expected_sha256:
        raise SystemExit("XZ output checksum mismatch")
    return out


def verify_stock_kernel_xz(data):
    """Strictly validate the stock XZ zImage rebuilt from the stock Image."""
    if DEFAULT_STOCK_KERNEL_SIZE is None or DEFAULT_STOCK_KERNEL_SHA256 is None:
        raise SystemExit("stock XZ kernel pins are not configured")
    if len(data) != DEFAULT_STOCK_KERNEL_SIZE:
        raise SystemExit(
            f"stock kernel XZ size {len(data)} != {DEFAULT_STOCK_KERNEL_SIZE}")
    if digest(data) != DEFAULT_STOCK_KERNEL_SHA256:
        raise SystemExit("stock kernel XZ checksum mismatch")
    if len(data) < 64 or data[36:40] != ZIMAGE_MAGIC:
        raise SystemExit("stock kernel XZ zImage magic mismatch")
    xz_magic = b"\xfd7zXZ\x00"
    pinned = STOCK_KERNEL_XZ_OFFSET
    if pinned is None:
        raise SystemExit("stock kernel XZ offset pin is not configured")
    if data[pinned:pinned + len(xz_magic)] != xz_magic:
        raise SystemExit(f"stock kernel missing XZ magic at offset {pinned}")
    # The decompressor rodata contains a false-positive XZ magic earlier in
    # the zImage; only the pinned stream offset may decode the stock Image.
    obj = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
    try:
        image = obj.decompress(data[pinned:])
    except lzma.LZMAError as error:
        raise SystemExit(f"stock kernel embedded XZ error: {error}")
    if not obj.eof:
        raise SystemExit("stock kernel embedded XZ stream truncated")
    tail = obj.unused_data
    if len(tail) < 4:
        raise SystemExit("stock kernel missing piggy size trailer")
    size_trailer = struct.unpack("<I", tail[:4])[0]
    if size_trailer != len(image):
        raise SystemExit(
            f"stock kernel size trailer {size_trailer} != {len(image)}")
    if len(image) != STOCK_IMAGE_SIZE or digest(image) != STOCK_IMAGE_SHA256:
        raise SystemExit("stock kernel decompressed Image pin mismatch")
    return {"xz_offset": pinned, "image_size": len(image)}


def verify_stock_initrd_xz(data):
    if len(data) != STOCK_INITRD_XZ_SIZE or digest(data) != STOCK_INITRD_XZ_SHA256:
        raise SystemExit("stock initrd XZ pin mismatch")
    decode_xz_strict(data, STOCK_INITRD_RAW_SIZE, STOCK_INITRD_RAW_SHA256)


def check_asset(name, expected):
    path = ROOT / CACHE / name
    data = path.read_bytes()
    if digest(data) != expected:
        raise SystemExit(f"asset checksum mismatch: {path}")
    return path


def manifest_path(path):
    """Return a printable ASCII path without whitespace, relative inside ROOT."""
    path = Path(path)
    resolved = (ROOT / path).resolve() if not path.is_absolute() else path.resolve()
    try:
        token = resolved.relative_to(ROOT).as_posix()
    except ValueError:
        token = str(resolved)
    if not re.fullmatch(r"[!-~]+", token):
        raise SystemExit(f"invalid manifest path: {token!r}")
    return token


def base_entries():
    entries = [f"dir /{d} 0755 0 0" for d in
               "bin dev etc lib mnt proc sbin sys tmp usr usr/sbin usr/lib".split()]
    entries += ["nod /dev/console 0600 0 0 c 5 1", "nod /dev/null 0666 0 0 c 1 3"]
    return entries


def write_newc(entries, *, pins=None):
    """Encode the dir, character node and file entries used by both profiles."""
    data = bytearray()

    def emit(name, ino, mode, uid, gid, links, payload, major, minor, dev):
        filename = name.encode("ascii") + b"\0"
        fields = (ino, mode, uid, gid, links, 0, len(payload), *dev,
                  major, minor, len(filename), 0)
        if any(not 0 <= value <= 0xffffffff for value in fields):
            raise ValueError("newc field out of range")
        data.extend(b"070701" + b"".join(b"%08X" % value for value in fields))
        data.extend(filename)
        data.extend(bytes(-len(data) % 4))
        data.extend(payload)
        data.extend(bytes(-len(data) % 4))

    # Match the kernel generator's inode sequence and synthetic device.
    for ino, entry in enumerate(entries, 721):
        kind, dest, rest = entry.split(maxsplit=2)
        payload = b""
        major = minor = 0
        if kind == "file":
            if pins is not None and dest not in pins:
                raise SystemExit(f"unpinned archive file: {dest}")
            source, perms, uid, gid = rest.rsplit(maxsplit=3)
            payload = (ROOT / source).read_bytes()
            if pins is not None and digest(payload) != pins[dest]:
                raise SystemExit(f"archive checksum mismatch: {dest}")
            file_type = stat.S_IFREG
        elif kind == "dir":
            perms, uid, gid = rest.split()
            file_type = stat.S_IFDIR
        elif kind == "nod":
            perms, uid, gid, node, major, minor = rest.split()
            if node != "c":
                raise ValueError(f"unsupported node: {entry}")
            file_type = stat.S_IFCHR
        else:
            raise ValueError(f"unsupported manifest entry: {entry}")
        emit(dest.removeprefix("/"), ino, file_type | int(perms, 8),
             int(uid), int(gid), 2 if kind == "dir" else 1, payload,
             int(major), int(minor), (3, 1))
    emit("TRAILER!!!", 0, 0, 0, 0, 1, b"", 0, 0, (0, 0))
    data.extend(bytes(-len(data) % 512))
    return normalize_newc_mtimes(data)


def normalize_newc_mtimes(raw):
    """Validate one block-padded newc archive and zero all header mtimes."""
    data = bytearray(raw)

    def padded(end, alignment):
        pos = end + (-end % alignment)
        if pos > len(data) or any(data[end:pos]):
            raise SystemExit(f"truncated newc record or invalid padding at {end}")
        return pos

    pos = 0
    while pos + 110 <= len(data):
        header = data[pos:pos + 110]
        if not re.fullmatch(rb"070701[0-9a-fA-F]{104}", header):
            raise SystemExit(f"invalid newc header at offset {pos}")
        namesize = int(header[94:102], 16)
        filesize = int(header[54:62], 16)
        name_end = pos + 110 + namesize
        name = data[pos + 110:name_end]
        if namesize < 2 or not name.endswith(b"\0") or b"\0" in name[:-1]:
            raise SystemExit(f"invalid newc name at offset {pos}")
        data[pos + 46:pos + 54] = b"00000000"
        start = padded(name_end, 4)
        if name == b"TRAILER!!!\0":
            if filesize or padded(start, 512) != len(data):
                raise SystemExit("invalid newc trailer or trailing data")
            return bytes(data)
        pos = padded(start + filesize, 4)
    raise SystemExit("missing newc trailer")


def make_config(*, stock_kernel_offset, stock_kernel_bytes, stock_initrd_offset,
                stock_initrd_bytes, p1_dev=DEFAULT_P1_DEV,
                p1_bytes=DEFAULT_P1_BYTES):
    """Return the production /etc/bootmgr.conf text for the given layout."""
    if p1_dev != DEFAULT_P1_DEV:
        raise SystemExit("invalid p1 device")
    if type(p1_bytes) is not int or p1_bytes % 4096 or not 4096 <= p1_bytes <= 67108864:
        raise SystemExit("invalid p1 bytes")
    for offset, payload in ((stock_kernel_offset, stock_kernel_bytes),
                            (stock_initrd_offset, stock_initrd_bytes)):
        if type(offset) is not int or offset < 0 or offset % 4096:
            raise SystemExit("p1 offsets must be nonnegative and 4096-aligned")
        if not 1 <= len(payload) <= 25165824 or offset + len(payload) > p1_bytes:
            raise SystemExit("invalid stock payload size or bounds")
    if (stock_kernel_offset < stock_initrd_offset + len(stock_initrd_bytes) and
            stock_initrd_offset < stock_kernel_offset + len(stock_kernel_bytes)):
        raise SystemExit("overlapping stock payload slices")
    return (
        "STORE_DEV=/dev/mmcblk0p10\n"
        "STORE_OFFSET=8192\n"
        "STORE_MOUNT=/mnt/userstore\n"
        "LIMIT=3\n"
        "STATE_FILE=inklab/bootmgr.state\n"
        "REQUEST_FILE=inklab/request\n"
        "TARGET_CONFIG=inklab/target.conf\n"
        f"P1_DEV={p1_dev}\n"
        f"P1_BYTES={p1_bytes}\n"
        f"STOCK_KERNEL_OFFSET={stock_kernel_offset}\n"
        f"STOCK_KERNEL_SIZE={len(stock_kernel_bytes)}\n"
        f"STOCK_KERNEL_SHA256={digest(stock_kernel_bytes)}\n"
        f"STOCK_INITRD_OFFSET={stock_initrd_offset}\n"
        f"STOCK_INITRD_SIZE={len(stock_initrd_bytes)}\n"
        f"STOCK_INITRD_SHA256={digest(stock_initrd_bytes)}\n"
    )


def write_manager_initramfs(out_dir, conf_text):
    """Write bootmgr.conf, manager.list, manager.cpio.xz and SHA256SUMS.

    Returns a dict with the XZ image bytes and hashes for the FIT builder.
    The caller is responsible for validating the layout values in conf_text.
    """
    out_dir = Path(out_dir)
    if out_dir.is_symlink():
        raise SystemExit(f"refusing symlink output directory: {out_dir}")
    conf_path = out_dir / "bootmgr.conf"
    init_src = ROOT / INIT / "manager-store-init"
    if not init_src.is_file() or init_src.is_symlink():
        raise SystemExit(f"missing manager init: {init_src}")

    init_data = init_src.read_bytes()
    if len(init_data) != MANAGER_INIT_SIZE or digest(init_data) != MANAGER_INIT_SHA256:
        raise SystemExit(f"manager init pin mismatch: {init_src}")

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = out_dir / "manager.list"
    out = out_dir / "manager.cpio.xz"
    sums = out_dir / "SHA256SUMS"
    modes = {}
    for path in (conf_path, manifest, out, sums):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise SystemExit(f"refusing unsafe output: {path}")
        modes[path] = info.st_mode & 0o777
    conf_source = manifest_path(conf_path.absolute())
    conf = conf_text.encode("ascii")
    pins = {dest: expected for dest, (_, expected) in ASSETS.items()}
    pins["/init"] = MANAGER_INIT_SHA256
    pins["/etc/bootmgr.conf"] = digest(conf)

    entries = base_entries()
    entries.append(
        f"file /init {manifest_path(INIT / 'manager-store-init')} 0755 0 0")
    for dest, (name, expected) in ASSETS.items():
        entries.append(
            f"file {dest} {manifest_path(check_asset(name, expected))} "
            f"0755 0 0")
    entries.append(
        f"file /etc/bootmgr.conf {conf_source} 0644 0 0")
    if any(len(entry.splitlines()) != 1 for entry in entries):
        raise SystemExit("invalid line break in manifest path")
    manifest_data = ("\n".join(entries) + "\n").encode()
    with tempfile.TemporaryDirectory(dir=out_dir) as tmp:
        stage = Path(tmp).absolute()
        staged_conf = stage / conf_path.name
        staged_conf.write_bytes(conf)
        # Keep the published manifest stable while archiving the private copy.
        archive_entries = entries[:-1] + [
            f"file /etc/bootmgr.conf {staged_conf} 0644 0 0"]
        archive = write_newc(archive_entries, pins=pins)
        image = xz_manager(archive)
        (stage / manifest.name).write_bytes(manifest_data)
        (stage / out.name).write_bytes(image)
        (stage / sums.name).write_text(
            f"{digest(image)}  manager.cpio.xz\n"
            f"{digest(conf)}  bootmgr.conf\n"
            f"{digest(manifest_data)}  manager.list\n")
        for path, mode in modes.items():
            (stage / path.name).chmod(mode)
        for path in (conf_path, manifest, out, sums):
            (stage / path.name).replace(path)
    return {
        "image": image,
        "image_size": len(image),
        "image_sha256": digest(image),
        "archive_size": len(archive),
        "archive_sha256": digest(archive),
        "conf_sha256": digest(conf),
        "manifest_sha256": digest(manifest_data),
        "path": out,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-kernel", type=Path, default=ROOT / DEFAULT_STOCK_KERNEL)
    parser.add_argument("--stock-kernel-offset", type=int, default=None)
    parser.add_argument("--stock-initrd-offset", type=int, default=None)
    parser.add_argument("--p1-dev", default=DEFAULT_P1_DEV)
    parser.add_argument("--p1-bytes", type=int, default=DEFAULT_P1_BYTES)
    parser.add_argument("--out-dir", type=Path, default=WORK / "bootmgr-prod")
    args = parser.parse_args()

    stock_kernel = args.stock_kernel.read_bytes()
    verify_stock_kernel_xz(stock_kernel)
    stock_initrd = xz_stock_initrd()
    verify_stock_initrd_xz(stock_initrd)

    kernel_offset = args.stock_kernel_offset
    if kernel_offset is None:
        kernel_offset = 0
    initrd_offset = args.stock_initrd_offset
    if initrd_offset is None:
        initrd_offset = (kernel_offset + len(stock_kernel) + 4095) & ~4095
    conf = make_config(
        stock_kernel_offset=kernel_offset,
        stock_kernel_bytes=stock_kernel,
        stock_initrd_offset=initrd_offset,
        stock_initrd_bytes=stock_initrd,
        p1_dev=args.p1_dev,
        p1_bytes=args.p1_bytes)
    result = write_manager_initramfs(args.out_dir, conf)
    print(f"wrote {result['path'].absolute()} ({result['image_size']} bytes)")
    print(f"manager XZ sha256={result['image_sha256']} raw={result['archive_size']}")
    print(f"stock kernel: {len(stock_kernel)} bytes sha256={digest(stock_kernel)}")
    print(f"stock initrd: {len(stock_initrd)} bytes sha256={digest(stock_initrd)}")
    print(f"config: {args.out_dir / 'bootmgr.conf'}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, lzma.LZMAError) as error:
        raise SystemExit(f"manager build failed: {error}")
