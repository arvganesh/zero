#!/usr/bin/env python3
"""Build the complete raw PW7 p1 partition image deterministically.

The p1 partition is 13,631,488 bytes (26,624 512-byte sectors) and holds:

  [0, fit)                     boot-manager FIT (stock signature intact)
  [fit, STOCK_KERNEL_OFFSET)   zero padding
  [STOCK_KERNEL_OFFSET, ...)   stock XZ zImage
  [... , STOCK_INITRD_OFFSET)  zero padding
  [STOCK_INITRD_OFFSET, ...)   stock initrd (XZ)
  [... , P1_BYTES)             zero padding

The manager initramfs embeds the two stock payload offsets/sizes/hashes in
/etc/bootmgr.conf, so the FIT totalsize depends on the manager XZ ramdisk
size, which in turn depends on the decimal offsets.  Offsets are therefore
computed as a monotonic fixed point: start at the first 4096-aligned slot,
rebuild the manager initramfs and FIT with the current offsets, and bump the
kernel offset to align_up(fit_size, 4096) until the FIT fits below the
kernel offset.  Monotonicity guarantees convergence.

The stock kernel XZ zImage and stock initrd XZ are read as raw slices from
p1 by the manager; nothing here accesses a device.
"""
import argparse
import hashlib
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_manager_initramfs as mgr  # noqa: E402
import build_bootmgr_fit as fit  # noqa: E402

WORK = Path("target/gpl-virt")
DEFAULT_STOCK_FIT = fit.DEFAULT_STOCK_FIT
DEFAULT_KERNEL = ROOT / fit.DEFAULT_KERNEL
DEFAULT_OUT_DIR = ROOT / WORK / "bootmgr-prod"
DEFAULT_STOCK_KERNEL = ROOT / mgr.DEFAULT_STOCK_KERNEL
P1_BYTES = 13631488
FDT_MAGIC = 0xD00DFEED
ALIGN = 4096

# Kernel A XZ zImage pins from the deterministic p1-xz build.
KERNEL_A_XZ_SIZE = 4978720
KERNEL_A_XZ_SHA256 = (
    "b91b014d936b6acdb0af77807107ccc3748b9f7624ed5c978c4dbaf9df67357e")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def align_up(value, alignment=ALIGN):
    return (value + alignment - 1) & ~(alignment - 1)


def verify_kernel_a_xz(data):
    if KERNEL_A_XZ_SIZE is None or KERNEL_A_XZ_SHA256 is None:
        raise SystemExit("kernel A XZ pins are not configured")
    if len(data) != KERNEL_A_XZ_SIZE:
        raise SystemExit(
            f"kernel A XZ size {len(data)} != {KERNEL_A_XZ_SIZE}")
    if sha256(data) != KERNEL_A_XZ_SHA256:
        raise SystemExit("kernel A XZ checksum mismatch")
    if len(data) < 64 or data[36:40] != mgr.ZIMAGE_MAGIC:
        raise SystemExit("kernel A XZ zImage magic mismatch")
    return data


def validate_layout(*, off_k, off_r, kernel_len, initrd_len, fit_size,
                    p1_bytes, p1_dev):
    if not p1_dev.startswith("/dev/"):
        raise SystemExit(f"invalid p1 device: {p1_dev}")
    if p1_dev == "/dev/mmcblk0p10":
        raise SystemExit("p1 device must not equal the user-store device")
    if p1_bytes % ALIGN or not (ALIGN <= p1_bytes <= 67108864):
        raise SystemExit(f"invalid p1 bytes: {p1_bytes}")
    if off_k % ALIGN or off_r % ALIGN:
        raise SystemExit("p1 payload offsets must be 4096-aligned")
    if fit_size <= 0 or fit_size > off_k:
        raise SystemExit(
            f"FIT {fit_size} does not fit below kernel offset {off_k}")
    if off_k < ALIGN:
        raise SystemExit("kernel offset overlaps FIT header area")
    if off_k + kernel_len > off_r:
        raise SystemExit(
            f"stock kernel slice [{off_k}, {off_k + kernel_len}) "
            f"overlaps initrd offset {off_r}")
    if off_r + initrd_len > p1_bytes:
        raise SystemExit(
            f"stock initrd slice ends at {off_r + initrd_len}, "
            f"past p1 size {p1_bytes}")


def build_fixed_point(*, stock_bytes, kernel_bytes, stock_kernel,
                      stock_initrd, p1_dev, p1_bytes, out_dir,
                      stock_sha256=fit.DEFAULT_STOCK_SHA256):
    off_k = ALIGN
    result = None
    manager_result = None
    off_r = None
    iterations = 0
    while True:
        iterations += 1
        if iterations > 4096:
            raise SystemExit("p1 layout fixed point did not converge")
        off_r = align_up(off_k + len(stock_kernel))
        validate_layout(off_k=off_k, off_r=off_r,
                        kernel_len=len(stock_kernel),
                        initrd_len=len(stock_initrd),
                        fit_size=off_k, p1_bytes=p1_bytes, p1_dev=p1_dev)
        conf = mgr.make_config(
            stock_kernel_offset=off_k,
            stock_kernel_bytes=stock_kernel,
            stock_initrd_offset=off_r,
            stock_initrd_bytes=stock_initrd,
            p1_dev=p1_dev, p1_bytes=p1_bytes)
        manager_result = mgr.write_manager_initramfs(out_dir, conf)
        result = fit.build_fit_bytes(
            stock_bytes, kernel_bytes, manager_result["image"], stock_sha256)
        fit_size = len(result["out"])
        required = align_up(fit_size)
        if required <= off_k:
            validate_layout(off_k=off_k, off_r=off_r,
                            kernel_len=len(stock_kernel),
                            initrd_len=len(stock_initrd),
                            fit_size=fit_size, p1_bytes=p1_bytes,
                            p1_dev=p1_dev)
            break
        off_k = required
    # Recompute the final layout values strictly from the converged outputs.
    fit_bytes = result["out"]
    off_r = align_up(off_k + len(stock_kernel))
    validate_layout(off_k=off_k, off_r=off_r,
                    kernel_len=len(stock_kernel),
                    initrd_len=len(stock_initrd),
                    fit_size=len(fit_bytes), p1_bytes=p1_bytes,
                    p1_dev=p1_dev)
    conf_offsets = mgr.make_config(
        stock_kernel_offset=off_k,
        stock_kernel_bytes=stock_kernel,
        stock_initrd_offset=off_r,
        stock_initrd_bytes=stock_initrd,
        p1_dev=p1_dev, p1_bytes=p1_bytes)
    if (out_dir / "bootmgr.conf").read_text() != conf_offsets:
        raise SystemExit("converged config does not match final offsets")
    return {
        "fit_bytes": fit_bytes,
        "fit_result": result,
        "manager": manager_result,
        "off_k": off_k,
        "off_r": off_r,
        "iterations": iterations,
    }


def assemble_image(*, fit_bytes, stock_kernel, stock_initrd,
                   off_k, off_r, p1_bytes):
    if len(fit_bytes) > off_k:
        raise SystemExit("FIT overlaps stock kernel offset")
    if off_k + len(stock_kernel) > off_r:
        raise SystemExit("stock kernel overlaps stock initrd offset")
    if off_r + len(stock_initrd) > p1_bytes:
        raise SystemExit("stock initrd exceeds p1 size")
    parts = (
        fit_bytes,
        bytes(off_k - len(fit_bytes)),
        stock_kernel,
        bytes(off_r - off_k - len(stock_kernel)),
        stock_initrd,
        bytes(p1_bytes - off_r - len(stock_initrd)),
    )
    image = b"".join(parts)
    if len(image) != p1_bytes:
        raise SystemExit(f"assembled p1 image size {len(image)} != {p1_bytes}")
    # Verify the slices landed exactly at the configured offsets.
    if image[:len(fit_bytes)] != fit_bytes:
        raise SystemExit("FIT slice mismatch")
    if any(image[len(fit_bytes):off_k]):
        raise SystemExit("non-zero FIT padding")
    if image[off_k:off_k + len(stock_kernel)] != stock_kernel:
        raise SystemExit("stock kernel slice mismatch")
    if any(image[off_k + len(stock_kernel):off_r]):
        raise SystemExit("non-zero kernel padding")
    if image[off_r:off_r + len(stock_initrd)] != stock_initrd:
        raise SystemExit("stock initrd slice mismatch")
    if any(image[off_r + len(stock_initrd):]):
        raise SystemExit("non-zero initrd padding")
    return image


def build(*, stock_fit_path, kernel_path, stock_kernel_path, out_dir,
          p1_dev=mgr.DEFAULT_P1_DEV, p1_bytes=P1_BYTES,
          stock_sha256=fit.DEFAULT_STOCK_SHA256):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stock_bytes = Path(stock_fit_path).read_bytes()
    if sha256(stock_bytes) != stock_sha256:
        raise SystemExit(f"stock FIT checksum mismatch: {stock_fit_path}")
    kernel_bytes = verify_kernel_a_xz(Path(kernel_path).read_bytes())
    stock_kernel = Path(stock_kernel_path).read_bytes()
    mgr.verify_stock_kernel_xz(stock_kernel)
    stock_initrd = mgr.xz_stock_initrd()
    mgr.verify_stock_initrd_xz(stock_initrd)

    layout = build_fixed_point(
        stock_bytes=stock_bytes, kernel_bytes=kernel_bytes,
        stock_kernel=stock_kernel, stock_initrd=stock_initrd,
        p1_dev=p1_dev, p1_bytes=p1_bytes, out_dir=out_dir,
        stock_sha256=stock_sha256)
    fit_bytes = layout["fit_bytes"]
    off_k = layout["off_k"]
    off_r = layout["off_r"]

    fit_path = out_dir / "bootmgr.itb"
    fit.write_fit(fit_path, layout["fit_result"])
    if fit_path.read_bytes() != fit_bytes:
        raise SystemExit("written FIT does not match built FIT")
    sidecar = out_dir / "bootmgr-fit.sha256"
    sidecar.write_text(
        f"{sha256(fit_bytes)}  {fit_path.name}\n"
        f"{sha256(kernel_bytes)}  kernel\n"
        f"{sha256(layout['manager']['image'])}  ramdisk\n"
        f"{stock_sha256}  stock-fit\n")

    image = assemble_image(
        fit_bytes=fit_bytes, stock_kernel=stock_kernel,
        stock_initrd=stock_initrd, off_k=off_k, off_r=off_r,
        p1_bytes=p1_bytes)
    out_path = out_dir / "p1-bootmgr.img"
    out_path.write_bytes(image)
    image_sha = sha256(image)
    out_path.with_name(out_path.name + ".sha256").write_text(
        f"{image_sha}  {out_path.name}\n")
    return {
        "image_sha256": image_sha,
        "image_size": len(image),
        "fit_sha256": sha256(fit_bytes),
        "fit_size": len(fit_bytes),
        "off_k": off_k,
        "off_r": off_r,
        "iterations": layout["iterations"],
        "manager": layout["manager"],
        "fit_result": layout["fit_result"],
        "stock_kernel_size": len(stock_kernel),
        "stock_kernel_sha256": sha256(stock_kernel),
        "stock_initrd_size": len(stock_initrd),
        "stock_initrd_sha256": sha256(stock_initrd),
        "slack": p1_bytes - off_r - len(stock_initrd),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-fit", type=Path, default=DEFAULT_STOCK_FIT)
    parser.add_argument("--kernel", type=Path, default=DEFAULT_KERNEL)
    parser.add_argument("--stock-kernel", type=Path, default=DEFAULT_STOCK_KERNEL)
    parser.add_argument("--p1-dev", default=mgr.DEFAULT_P1_DEV)
    parser.add_argument("--p1-bytes", type=int, default=P1_BYTES)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()

    result = build(
        stock_fit_path=args.stock_fit, kernel_path=args.kernel,
        stock_kernel_path=args.stock_kernel, out_dir=args.out_dir,
        p1_dev=args.p1_dev, p1_bytes=args.p1_bytes)
    print(f"p1 image: {args.out_dir / 'p1-bootmgr.img'}")
    print(f"  size={result['image_size']} sha256={result['image_sha256']}")
    print(f"  FIT size={result['fit_size']} sha256={result['fit_sha256']}")
    print(f"  layout iterations={result['iterations']} "
          f"off_k={result['off_k']} off_r={result['off_r']} "
          f"slack={result['slack']}")
    print(f"  manager XZ {result['manager']['image_size']} bytes "
          f"sha256={result['manager']['image_sha256']} "
          f"raw={result['manager']['archive_size']}")
    print(f"  stock kernel {result['stock_kernel_size']} bytes "
          f"sha256={result['stock_kernel_sha256']}")
    print(f"  stock initrd {result['stock_initrd_size']} bytes "
          f"sha256={result['stock_initrd_sha256']}")
    print(f"  checksum file: {args.out_dir / 'p1-bootmgr.img.sha256'}")


if __name__ == "__main__":
    main()
