#!/usr/bin/env python3
"""Assemble the production p1 boot-manager initramfs.

The initramfs contains the trusted /init (manager-store-init), the pinned
static busybox + musl kexec stack and a generated /etc/bootmgr.conf. All
policy values are embedded in the signed p1 FIT; nothing is read from the
user store until after the initramfs has verified the store layout.
"""
import argparse
import gzip
import hashlib
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
# Paths inside the gen_init_cpio manifest must not contain spaces, so they
# are relative to the repository root (subprocess runs with cwd=ROOT).
WORK = Path("target/gpl-virt")
CACHE = WORK / "bootmgr-assets"
INIT = Path("linux/virt/bootmgr")
GEN_INIT_CPIO = WORK / "bootmgr-out/usr/gen_init_cpio"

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

# Current retail device p1 payloads (fit-stock-dev.itb): dev kernel and
# dev ramdisk, matching the FIT dumped from the owner device.
DEFAULT_STOCK_KERNEL = Path("/tmp/inklab-fit/kernel-dev.bin")
DEFAULT_STOCK_KERNEL_SIZE = 7801896
DEFAULT_STOCK_KERNEL_SHA256 = (
    "71260c63882d8da79cd44afcebaafe654b675a017768c4a6d386b897cc2dc433")
DEFAULT_STOCK_INITRD = Path("/tmp/inklab-fit/rd-dev.cpio")
DEFAULT_STOCK_INITRD_SIZE = 2778624
DEFAULT_STOCK_INITRD_SHA256 = (
    "e483de780be3b6d15fa01500e3a47ab2954edb547108563a1601eec9db196a35")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_asset(name, expected):
    path = CACHE / name
    data = path.read_bytes()
    if digest(data) != expected:
        raise SystemExit(f"asset checksum mismatch: {path}")
    return path


def base_entries():
    entries = [f"dir /{d} 0755 0 0" for d in
               "bin dev etc lib mnt proc sbin sys tmp usr usr/sbin usr/lib".split()]
    entries += ["nod /dev/console 0600 0 0 c 5 1", "nod /dev/null 0666 0 0 c 1 3"]
    return entries


def normalize_newc_mtimes(raw):
    """Zero every newc header's mtime field for reproducible output.

    gen_init_cpio applies ``-t 0`` only to directories and special nodes and
    copies the on-disk mtime for regular files; since the generated
    /etc/bootmgr.conf is rewritten on each build, its mtime would otherwise
    change the archive (and gzip) hash on every run.
    """
    data = bytearray(raw)
    pos = 0
    seen_trailer = False
    while pos + 110 <= len(data):
        if data[pos:pos + 6] != b"070701":
            raise SystemExit(f"unexpected newc magic at offset {pos}")
        fields = []
        for i in range(13):
            field = data[pos + 6 + i * 8:pos + 6 + (i + 1) * 8]
            try:
                fields.append(int(field, 16))
            except ValueError:
                raise SystemExit(f"invalid newc field {i} at offset {pos}")
        namesize, filesize = fields[11], fields[6]
        if namesize < 1:
            raise SystemExit(f"invalid newc namesize at offset {pos}")
        name_start = pos + 110
        name_end = name_start + namesize
        name_raw = bytes(data[name_start:name_end])
        if not name_raw.endswith(b"\x00"):
            raise SystemExit(f"unterminated newc name at offset {pos}")
        name = name_raw[:-1].decode("ascii")
        data[pos + 6 + 5 * 8:pos + 6 + 6 * 8] = b"00000000"
        data_start = (name_end + 3) & ~3
        data_end = data_start + filesize
        pos = (data_end + 3) & ~3
        if name == "TRAILER!!!":
            seen_trailer = True
            break
    if not seen_trailer:
        raise SystemExit("missing newc trailer")
    return bytes(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-kernel", type=Path, default=DEFAULT_STOCK_KERNEL)
    parser.add_argument("--stock-initrd", type=Path, default=DEFAULT_STOCK_INITRD)
    parser.add_argument("--store-dev", default="/dev/mmcblk0p10")
    parser.add_argument("--store-offset", default="8192")
    parser.add_argument("--store-mount", default="/mnt/userstore")
    parser.add_argument("--limit", default="3")
    parser.add_argument("--out-dir", type=Path, default=WORK / "bootmgr-prod")
    args = parser.parse_args()

    stock_kernel = args.stock_kernel.read_bytes()
    stock_initrd = args.stock_initrd.read_bytes()
    if (args.stock_kernel == DEFAULT_STOCK_KERNEL and
            digest(stock_kernel) != DEFAULT_STOCK_KERNEL_SHA256):
        raise SystemExit("default stock kernel checksum mismatch")
    if (args.stock_initrd == DEFAULT_STOCK_INITRD and
            digest(stock_initrd) != DEFAULT_STOCK_INITRD_SHA256):
        raise SystemExit("default stock initrd checksum mismatch")
    if len(stock_kernel) != DEFAULT_STOCK_KERNEL_SIZE and args.stock_kernel == DEFAULT_STOCK_KERNEL:
        raise SystemExit("default stock kernel size mismatch")
    if len(stock_initrd) != DEFAULT_STOCK_INITRD_SIZE and args.stock_initrd == DEFAULT_STOCK_INITRD:
        raise SystemExit("default stock initrd size mismatch")

    init_src = ROOT / INIT / "manager-store-init"
    if not init_src.is_file() or init_src.is_symlink():
        raise SystemExit(f"missing manager init: {init_src}")
    if not (ROOT / GEN_INIT_CPIO).is_file():
        raise SystemExit(f"missing gen_init_cpio: {GEN_INIT_CPIO}")

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    conf = (
        f"STORE_DEV={args.store_dev}\n"
        f"STORE_OFFSET={args.store_offset}\n"
        f"STORE_MOUNT={args.store_mount}\n"
        f"LIMIT={args.limit}\n"
        "STATE_FILE=inklab/bootmgr.state\n"
        "REQUEST_FILE=inklab/request\n"
        "TARGET_CONFIG=inklab/target.conf\n"
        "STOCK_KERNEL=inklab/stock/zImage\n"
        f"STOCK_KERNEL_SIZE={len(stock_kernel)}\n"
        f"STOCK_KERNEL_SHA256={digest(stock_kernel)}\n"
        "STOCK_INITRD=inklab/stock/initrd\n"
        f"STOCK_INITRD_SIZE={len(stock_initrd)}\n"
        f"STOCK_INITRD_SHA256={digest(stock_initrd)}\n"
    )
    conf_path = out_dir / "bootmgr.conf"
    conf_path.write_text(conf)

    entries = base_entries()
    entries.append(f"file /init {INIT / 'manager-store-init'} 0755 0 0")
    for dest, (name, expected) in ASSETS.items():
        entries.append(f"file {dest} {check_asset(name, expected)} 0755 0 0")
    entries.append(f"file /etc/bootmgr.conf {conf_path} 0644 0 0")
    manifest = out_dir / "manager.list"
    manifest.write_text("\n".join(entries) + "\n")

    archive = normalize_newc_mtimes(subprocess.check_output(
        [str(GEN_INIT_CPIO), "-t", "0", str(manifest.resolve())], cwd=ROOT))
    image = gzip.compress(archive, mtime=0)
    out = out_dir / "manager.cpio.gz"
    out.write_bytes(image)
    (out_dir / "SHA256SUMS").write_text(
        f"{digest(image)}  manager.cpio.gz\n"
        f"{digest(conf_path.read_bytes())}  bootmgr.conf\n"
        f"{digest(manifest.read_bytes())}  manager.list\n")
    print(f"wrote {out} ({len(image)} bytes)")
    print(f"stock kernel: {len(stock_kernel)} bytes sha256={digest(stock_kernel)}")
    print(f"stock initrd: {len(stock_initrd)} bytes sha256={digest(stock_initrd)}")
    print(f"config: {conf_path}")


if __name__ == "__main__":
    main()
