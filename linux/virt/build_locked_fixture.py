#!/usr/bin/env python3
"""Rebuild the locked-manager selftest FIT fixture.

The fixture exercises the same production boot manager and layout pins as the
real locked device, but prepends a tiny /init wrapper (``wrapper-init``) that
opens /dev/ttyS0 and execs the manager as /real-init, so QEMU runs with the
device's locked console policy.  Its /etc/bootmgr.conf is the exact production
config, and its archive uses the same deterministic newc + XZ encoding as the
production manager initramfs.

Outputs under target/gpl-virt/bootmgr-prod/selftest-locked/:
  wrapper-init, wrapper.list, wrapper.cpio, wrapper.cpio.xz,
  selftest-locked.itb (+ .hashed-nodes / .hashed-strings-len),
  bootmgr-fit.sha256, SHA256SUMS
"""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from build_manager_initramfs import (  # noqa: E402
    ASSETS, CACHE, GEN_INIT_CPIO, INIT, ROOT, WORK, base_entries,
    digest, normalize_newc_mtimes, xz_manager)
from build_bootmgr_fit import (  # noqa: E402
    DEFAULT_STOCK_FIT, DEFAULT_STOCK_SHA256, build_fit_bytes, write_fit)

LOCKED_WRAPPER_INIT = (
    b"#!/bin/busybox sh\n"
    b"if [ ! -e /dev/ttyS0 ]; then\n"
    b"    mknod /dev/ttyS0 c 4 64 || exit 1\n"
    b"fi\n"
    b"exec /real-init >/dev/ttyS0 2>&1\n"
)
LOCKED_WRAPPER_INIT_SHA256 = (
    "d324ffd365f8632171b2957cb9b07af0d6258c8c8f442ed0fa64ae7f3d061b21")

DEFAULT_PROD_DIR = WORK / "bootmgr-prod"
DEFAULT_OUT_DIR = DEFAULT_PROD_DIR / "selftest-locked"
DEFAULT_KERNEL = Path("target/gpl-repro/kernel-a-xz/zImage")


def manifest_path(path):
    """Return a gen_init_cpio manifest path relative to ROOT when possible."""
    path = Path(path)
    resolved = (ROOT / path).resolve() if not path.is_absolute() else path.resolve()
    try:
        return resolved.relative_to(ROOT).as_posix()
    except ValueError:
        return resolved.as_posix()


def asset_path(name, expected):
    path = (ROOT / CACHE / name).resolve()
    if not path.is_file():
        raise SystemExit(f"missing asset: {path}")
    if digest(path.read_bytes()) != expected:
        raise SystemExit(f"asset checksum mismatch: {path}")
    return path


def parse_conf(data):
    values = {}
    text = data.decode("ascii")
    for line in text.split("\n")[:-1]:
        key, value = line.split("=", 1)
        if key in values:
            raise SystemExit(f"duplicate bootmgr.conf key: {key}")
        values[key] = value
    required = (
        "STORE_DEV", "STORE_OFFSET", "STORE_MOUNT", "LIMIT", "STATE_FILE",
        "REQUEST_FILE", "TARGET_CONFIG", "P1_DEV", "P1_BYTES",
        "STOCK_KERNEL_OFFSET", "STOCK_KERNEL_SIZE", "STOCK_KERNEL_SHA256",
        "STOCK_INITRD_OFFSET", "STOCK_INITRD_SIZE", "STOCK_INITRD_SHA256")
    if tuple(values) != required:
        raise SystemExit("production bootmgr.conf keys/order mismatch")
    return values


def write_bytes(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prod-dir", type=Path,
                        default=ROOT / DEFAULT_PROD_DIR)
    parser.add_argument("--out-dir", type=Path,
                        default=ROOT / DEFAULT_OUT_DIR)
    parser.add_argument("--stock-fit", type=Path, default=DEFAULT_STOCK_FIT)
    parser.add_argument("--kernel", type=Path, default=ROOT / DEFAULT_KERNEL)
    parser.add_argument("--conf", type=Path, default=None)
    args = parser.parse_args()

    out_dir = args.out_dir.resolve()
    conf_path = args.conf
    if conf_path is None:
        conf_path = (args.prod_dir / "bootmgr.conf").resolve()
    if not conf_path.is_file():
        raise SystemExit(f"production bootmgr.conf missing: {conf_path}")
    conf_bytes = conf_path.read_bytes()
    conf = parse_conf(conf_bytes)
    off_k = int(conf["STOCK_KERNEL_OFFSET"])
    p1_bytes = int(conf["P1_BYTES"])

    if digest(LOCKED_WRAPPER_INIT) != LOCKED_WRAPPER_INIT_SHA256:
        raise SystemExit("locked wrapper init constant changed")
    init_path = out_dir / "wrapper-init"
    write_bytes(init_path, LOCKED_WRAPPER_INIT)

    if not (ROOT / GEN_INIT_CPIO).is_file():
        raise SystemExit(f"missing gen_init_cpio: {ROOT / GEN_INIT_CPIO}")
    entries = base_entries()
    entries.append(
        f"file /init {manifest_path(init_path)} 0755 0 0")
    entries.append(
        f"file /real-init {manifest_path(INIT / 'manager-store-init')} "
        f"0755 0 0")
    for dest, (name, expected) in ASSETS.items():
        entries.append(
            f"file {dest} {manifest_path(asset_path(name, expected))} 0755 0 0")
    entries.append(
        f"file /etc/bootmgr.conf {manifest_path(conf_path)} 0644 0 0")
    manifest = out_dir / "wrapper.list"
    manifest.write_text("\n".join(entries) + "\n")

    archive = normalize_newc_mtimes(subprocess.check_output(
        [str(GEN_INIT_CPIO), "-t", "0", str(manifest.resolve())], cwd=ROOT))
    write_bytes(out_dir / "wrapper.cpio", archive)
    image = xz_manager(archive)
    write_bytes(out_dir / "wrapper.cpio.xz", image)
    stale = out_dir / "wrapper.cpio.gz"
    if stale.exists():
        stale.unlink()

    stock_bytes = args.stock_fit.read_bytes()
    kernel = args.kernel.read_bytes()
    result = build_fit_bytes(stock_bytes, kernel, image,
                             stock_sha256=DEFAULT_STOCK_SHA256)
    fit_path = out_dir / "selftest-locked.itb"
    write_fit(fit_path, result)

    sidecar = out_dir / "bootmgr-fit.sha256"
    sidecar.write_text(
        f"{digest(result['out'])}  {fit_path.name}\n"
        f"{digest(kernel)}  kernel\n"
        f"{digest(image)}  ramdisk\n"
        f"{DEFAULT_STOCK_SHA256}  stock-fit\n")

    listed = (
        "wrapper.cpio", "wrapper.cpio.xz", "wrapper.list", "wrapper-init",
        "selftest-locked.itb", "selftest-locked.itb.hashed-nodes",
        "selftest-locked.itb.hashed-strings-len", "bootmgr-fit.sha256",
    )
    sums = []
    for name in listed:
        path = out_dir / name
        sums.append(f"{digest(path.read_bytes())}  {manifest_path(path)}")
    (out_dir / "SHA256SUMS").write_text("\n".join(sums) + "\n")

    if len(result["out"]) > off_k:
        raise SystemExit(
            f"locked FIT {len(result['out'])} overlaps stock kernel offset "
            f"{off_k} (p1={p1_bytes})")
    print(f"wrapper archive: {len(archive)} bytes "
          f"sha256={digest(archive)}")
    print(f"wrapper XZ: {len(image)} bytes sha256={digest(image)}")
    print(f"locked FIT: {len(result['out'])} bytes "
          f"sha256={digest(result['out'])} "
          f"margin_below_off_k={off_k - len(result['out'])}")
    print(f"kernel: {len(kernel)} bytes sha256={digest(kernel)}")
    print(f"conf: {len(conf_bytes)} bytes sha256={digest(conf_bytes)}")
    print(f"wrote {out_dir}")


if __name__ == "__main__":
    main()
