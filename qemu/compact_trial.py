"""Run the AO5 compact export under the archived ARM32 shell, entirely in QEMU RAM.

The Linux test VM has no disk, network backend, USB device or host directory.
The initramfs includes only generated data, test tools and checked local programs.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from . import stock_geometry, storage_fixture, user_fixture
from stock.arm32 import compact, layout, user_area


ROOT = layout.ROOT
KERNEL = ROOT / "target/Image"
AUX = ROOT / "target/ko/lib/busybox"
TOOLS = ("bin/busybox.nosuid", "lib/ld-linux-armhf.so.3", "lib/libm.so.6", "lib/libc.so.6")
APPLETS = "sh cat tr dd stat df awk mktemp wc sha256sum".split()


def _checked(path, size, expected):
    if path.resolve() != path or not path.is_file() or path.stat().st_size != size:
        raise ValueError("Missing local simulation prerequisite")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError("Unexpected local simulation input")


def _programs(root):
    image = stock_geometry.SOURCE / "rootfs.img"
    _checked(image, *stock_geometry.INPUTS["rootfs.img"])
    tools = {}
    for name in TOOLS:
        target = Path(name).name
        user_fixture._run(root, "debugfs", "-R", f"dump /{name} {target}", image)
        data = (root / target).read_bytes()
        if not data.startswith(b"\x7fELF\x01\x01") or data[18:20] != b"\x28\0":
            raise ValueError("Expected an archived ARM32 utility or library")
        tools[name] = data
    return tools


def _script():
    text = (ROOT / "stock/arm32/compact.sh").read_text()
    # Replace device and mount inputs only. Keep the loader's stock shell,
    # every utility, region sizes, source rereads and all checksum commands.
    for old, new in (("disk=/dev/mmcblk0", "disk=/test/card"),
                     ("sys=/sys/block/mmcblk0", "sys=/fixture/sys"),
                     ("model=/sys/firmware/devicetree/base/model", "model=/fixture/model"),
                     ("mounts=/proc/mounts", "mounts=/fixture/mounts"),
                     ("shared=/mnt/us", "shared=/test/shared"),
                     ('[ -b "$disk" ]', '[ -f "$disk" ]'),
                     (" = fc:0 ]", " = 0:0 ]")):
        if text.count(old) != 1:
            raise ValueError("Unexpected shell fixture")
        text = text.replace(old, new)
    if "/dev/mmc" in text:
        raise ValueError("Unexpected remaining disk reference")
    return text.encode()


def _inputs():
    files = {"fixture/model": b"MT8113 Bellatrix device for AO5\0",
             "fixture/mounts": b"fsp /test/shared fuse.fsp rw,nosuid,nodev,noexec 0 0\n",
             "fixture/sys/size": f"{layout.CAPACITY}\n".encode(),
             "fixture/sys/dev": b"252:0\n", "fixture/sys/queue/logical_block_size": b"512\n"}
    for i, (start, end, name) in enumerate(layout.CAPTURE, 1):
        for k, v in (("dev", f"252:{i}"), ("size", end-start), ("start", start),
                     ("uevent", f"DEVNAME=mmcblk0p{i}\nPARTNAME={name}")):
            files[f"fixture/sys/mmcblk0p{i}/{k}"] = f"{v}\n".encode()
    script = ["#!/bin/sh", "set -e", "export PATH=/bin", "/aux/busybox mount -t proc proc /proc",
              "/aux/busybox mount -t tmpfs -o size=96m tmpfs /test",
              "/aux/busybox mkdir /test/shared",
              f"/aux/busybox truncate -s {user_area.TOTAL} /test/card"]
    metadata = storage_fixture.make_metadata()
    sums = bytearray()
    for i, region in enumerate(compact.REGIONS):
        contents = bytearray(region.size)
        for offset, data in metadata.items():
            if region.start <= offset < region.end:
                pos = offset - region.start
                contents[pos:pos + len(data)] = data
        if i < 3:
            contents[-512:] = bytes([81+i]) * 512
        if i in (1, 2):
            contents[:512] = bytes([41+i]) * 512
        # Encode the nonzero pages only. Never read or package private images.
        for off in range(0, len(contents), 4096):
            page = bytes(contents[off:off+4096])
            if not any(page):
                continue
            lba = (region.start + off) // 512
            files[f"fixture/page-{lba}"] = page
            script.append(f"/aux/busybox dd if=/fixture/page-{lba} of=/test/card bs=512 "
                          f"seek={lba} conv=notrunc 2>/dev/null")
        sums.extend(f"{hashlib.sha256(contents).hexdigest()}  {region.name}\n".encode())
    files["fixture/expected"] = bytes(sums)
    files["etc/passwd"] = b"root:x:0:0::/:/bin/sh\nreader:x:9000:9000::/:/bin/sh\n"
    files["etc/group"] = b"root:x:0:\ndisk:x:6:\nreader:x:9000:\n"
    files["fixture/check"] = _script()
    # The saved framework identity lacks disk group membership. Verify
    # that a process with those basic Unix permissions exits before output.
    script += ["echo BEGIN-AO5", "/aux/busybox chown 0:6 /test/card",
               "/aux/busybox chmod 660 /test/card", "/aux/busybox chown 0:9000 /test/shared",
               "/aux/busybox chmod 770 /test/shared",
               """if /aux/busybox su -s /bin/sh -c '/bin/sh /fixture/check --export' reader 2>/test/error; then exit 1; fi""",
               """[ "$(cat /test/error)" = "Stopped because current user cannot read disk" ]""",
               """[ -z "$(/aux/busybox ls -A /test/shared)" ]""",
               "echo DENIED-AO5", "/bin/sh /fixture/check --check", "/bin/sh /fixture/check --export",
               "cd /test/shared/Zero-AO5-*", "/aux/busybox cmp /fixture/expected SHA256SUMS",
               "/aux/busybox sha256sum -c SHA256SUMS", "echo PASS-AO5", "/aux/busybox poweroff -f"]
    files["init"] = ("\n".join(script) + "\n").encode()
    return files


def _ramdisk(programs):
    out, seen = bytearray(), set()

    def add(name, data=b"", mode=0o40755, dev=(0, 0)):
        if name in seen:
            return
        if "/" in name:
            add(name.rsplit("/", 1)[0])
        seen.add(name)
        fields = [len(seen), mode, 0, 0, 1, 0, len(data), 0, 0, *dev, len(name)+1, 0]
        out.extend(("070701" + "".join(f"{v:08x}" for v in fields) + name + "\0").encode())
        out.extend(bytes(-len(out) % 4))
        out.extend(data)
        out.extend(bytes(-len(out) % 4))

    add("dev/console", mode=0o20600, dev=(5, 1))
    add("dev/null", mode=0o20666, dev=(1, 3))
    add("proc")
    add("test")
    add("aux/busybox", AUX.read_bytes(), 0o100755)
    for name, data in programs.items():
        add(name, data, 0o100755)
    for name in APPLETS:
        add("bin/" + name, b"busybox.nosuid", 0o120777)
    for name, data in _inputs().items():
        add(name, data, 0o100755 if name == "init" else 0o100444)
    add("TRAILER!!!", mode=0)
    out.extend(bytes(-len(out) % 512))
    return out


def _verify(log):
    lines = log.replace(b"\r", b"").splitlines()
    expected = [b"BEGIN-AO5", b"DENIED-AO5", b"AO5 metadata checks passed. No partition bytes read.",
                b"Complete. Verify all five files independently on the Mac.",
                *[(p.name + ": OK").encode() for p in compact.REGIONS], b"PASS-AO5"]
    previous = -1
    for line in expected:
        if lines.count(line) != 1 or lines.index(line) <= previous:
            raise RuntimeError("Missing, repeated or out-of-order compact export evidence")
        previous = lines.index(line)
    if b"Kernel panic" in log or b"Stopped because" in log:
        raise RuntimeError("Compact export failed in ARM Linux")


def run():
    _checked(KERNEL, 34734080, "ee66670649107e2efe319a436c9b9caf84b093d471f73577d54292e5c081b80b")
    _checked(AUX, 1846504, "61781806ad3650b0b9d2b3fc6971e2bffdca967af1a95375abd0578bafff14fb")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "initramfs").write_bytes(_ramdisk(_programs(root)))
        args = ["qemu-system-aarch64", "-no-user-config", "-nodefaults", "-M", "virt",
                "-cpu", "cortex-a53", "-accel", "tcg", "-m", "512M", "-display", "none",
                "-serial", "stdio", "-monitor", "none", "-nic", "none", "-no-reboot",
                "-kernel", KERNEL, "-initrd", "initramfs", "-append", "console=ttyAMA0 quiet panic=1"]
        result = subprocess.run(args, cwd=root, input=b"", capture_output=True, timeout=75, check=True)
        _verify(result.stdout)
    return dict(simulation="passed", synthetic=True, hardware_ready=False, recovery="unverified",
                verified_backup_bytes=0, utilities="5.20.3 ARM32", disk="generated tmpfs file",
                user_area_bytes=user_area.TOTAL, payload_bytes=compact.PAYLOAD,
                denied_without_disk_group=True, denied_output_files=0,
                receipt_bytes=compact.SIZES["SHA256SUMS"], regions=4, source_rereads=4,
                final_sector=layout.CAPACITY - 1, checksums_matched=True)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
