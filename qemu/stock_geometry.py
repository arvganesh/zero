"""Boot the archived Amaro release on fresh PW7-size virtual media only.

The emulator starts at U-Boot. No captured storage, user backup, custom
kernel or device interface is accepted. The model's boot areas are in RAM.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time

from qemu import storage_fixture, user_fixture
from stock.arm32 import gpt, layout, user_area, user_mount
from stock.arm32.amaro_reference import INPUTS


SOURCE = layout.ROOT / "target/firmware/extracted"
SIZE = 15_758_000_128
P1, P8, P10 = (user_area.PARTS[i - 1] for i in (1, 8, 10))
ENTRY = re.compile(rb"^R00=00000000 R01=00000000 R02=44000000 R03=[0-9a-f]{8}\n"
                   rb"R04=[^\n]+\nR08=[^\n]+\nR12=[^\n]+ R15=40008000\n"
                   rb"PSR=[0-9a-f]{6}d3 [^\n]* A NS svc32$", re.M)
IO = re.compile(rb"^blk_co_(preadv|pwritev) blk (0x[0-9a-f]+) bs (0x[0-9a-f]+)"
                rb" offset (\d+) bytes (\d+) flags 0x[0-9a-f]+$", re.M)
MOUNT = b"EXT4-fs (dm-0): mounted filesystem without journal."
LOOP = b"EXT4-fs (loop0): mounted filesystem with ordered data mode."
BLANK = b"ERROR:Unable to mount /dev/mmcblk0p10"
RESERVATION = b"ERROR: reserving fdt memory region failed (addr=5f000000 size=400000)"
# Journal names can have a suffix such as loop0-8. Match complete device
# names, so a failure on another volume is not attributed to this startup.
STOCK_DEVICE = re.compile(rb"\b(?:loop0|dm-0|mmcblk0(?:p[0-9]+|boot[01])?)\b")
STORAGE_FAILURE = re.compile(
    rb"\b(?:EXT4-fs error|remounting filesystem read-only|I/?O errors?|"
    rb"critical medium error|abort(?:ing|ed) journal|journal aborted|failed to load journal|"
    rb"JBD2: error -[0-9]+|error -[0-9]+ transferring data)\b",
    re.I)


def _copy(name, sink):
    size, digest = INPUTS[name]
    path = SOURCE / name if name == "rootfs.img" else SOURCE / "boot_images" / name
    if path.resolve() != path or not path.is_file() or path.stat().st_size != size:
        raise ValueError("Missing or unexpected archived Amaro release component")
    hashed = hashlib.sha256()
    with path.open("rb") as source:
        remaining = size
        while remaining:
            data = source.read(min(remaining, 2 << 20))
            if not data or sink.write(data) != len(data):
                raise OSError("Incomplete virtual media input")
            hashed.update(data)
            remaining -= len(data)
        if source.read(1) or hashed.hexdigest() != digest:
            raise ValueError("Archived Amaro component mismatch")


def _base(folder, formatted):
    # Use only exclusive creation. Build the control and formatted case
    # independently so the first VM cannot prepare the second's user store.
    if (user_area.TOTAL != SIZE or P8.size != INPUTS["rootfs.img"][0]
            or P1.size < INPUTS["boot.img"][0] or P10.start + user_mount.OFFSET != user_fixture.FS_START):
        raise ValueError("Unexpected reference geometry")
    if shutil.disk_usage(folder).free < 3 << 30:
        raise OSError("Stock geometry test requires 3 GiB free on the temporary filesystem")
    for name in ("bl2.img", "u-boot.bin", "tee.img"):
        with (folder / name).open("xb") as out:
            _copy(name, out)
    path = folder / "synthetic.raw"
    with path.open("x+b") as card:
        card.truncate(8 << 20)
        if os.fstat(card.fileno()).st_blocks * 512 >= 8 << 20:
            raise OSError("Stock geometry test requires sparse temporary storage")
        card.truncate(SIZE)
        for pos, data in storage_fixture.make_metadata().items():
            card.seek(pos)
            card.write(data)
        for region, name in [(P1, "boot.img"), (P8, "rootfs.img")]:
            card.seek(region.start)
            _copy(name, card)
        if formatted:
            # Generate a regular file, without mount, encryption policy or
            # imported content. The one text marker is never executed.
            volume = user_fixture._format(folder, b"Zero simulation only\n", archive=True)
            with volume.open("rb") as source:
                user_fixture._copy_sparse(source.fileno(), card)
        card.flush()
        if os.fstat(card.fileno()).st_size != SIZE:
            raise ValueError("Virtual capacity changed")
        gpt.validate(lambda pos, length: os.pread(card.fileno(), length, pos))
        if formatted:
            user_fixture._archive(path)
    path.chmod(0o400)
    return path


def _boot_model(qmp, boot_mib):
    """Check the isolated board's eMMC settings independently of the Linux log."""
    parent = "/machine/unattached"
    paths = [parent + "/" + item["name"] for item in qmp("qom-list", path=parent)
             if item["type"] == "child<emmc>"]
    if len(paths) != 1 or type(boot_mib) is not int or boot_mib not in (4, 8):
        raise RuntimeError("Expected one audited eMMC model")
    size = qmp("qom-get", path=paths[0], property="boot-partition-size")
    ram = qmp("qom-get", path=paths[0], property="boot-partitions-in-memory")
    if size != boot_mib << 20 or ram is not True:
        raise RuntimeError("Unexpected eMMC boot area capacity or backing")
    return dict(boot_area_bytes=size, in_memory=ram)


def _init_position(log):
    """Count MMC milestones preceding /init in an already validated log."""
    before = log.split(b"Run /init as init process", 1)[0]
    return sum(key in before for key in (b"mmcblk0: mmc0:0001 QEMU!!", b"mmcblk0: p1 p2 p3",
                                          b"mmcblk0boot0: mmc0:0001", b"mmcblk0boot1: mmc0:0001"))


def _serial(log, formatted, *, boot_mib=8, stop_at_loop=False):
    if type(stop_at_loop) is not bool or (stop_at_loop and (not formatted or MOUNT in log)):
        raise RuntimeError("Expected interruption before the system mount")
    if type(boot_mib) is not int or boot_mib not in (4, 8):
        raise ValueError("Expected an audited simulated boot area size")
    if b"Kernel panic" in log or b"reboot: Restarting system" in log:
        raise RuntimeError("Stock guest failed during startup")
    lines = [re.sub(rb"^\[ *[0-9]+\.[0-9]+\] +", b"", line.strip()) for line in log.splitlines()]
    if (b"Failed to execute /init" in log
            or b"kinit: /sbin/init:" in log
            or b"error while loading shared libraries:" in log
            or re.search(rb"\bOops:|Internal error:|Attempted to kill init!", log)):
        raise RuntimeError("Stock init failed")
    # A mount message can precede a failed write or a read-only remount.
    # Check the entire observation window, including the blank p10 control.
    # Its expected mount failure alone is not a block or journal error.
    if any(STOCK_DEVICE.search(line) and STORAGE_FAILURE.search(line) for line in lines):
        raise RuntimeError("Stock storage failure during startup")

    def once(prefix):
        matches = [i for i, line in enumerate(lines) if line.startswith(prefix)]
        if len(matches) != 1:
            raise RuntimeError("Missing or repeated stock milestone at " + prefix.decode())
        return matches[0]

    def ordered(*positions):
        if any(a >= b for a, b in zip(positions, positions[1:])):
            raise RuntimeError("Out-of-order stock startup")

    version = once(b"Linux version ")
    if not lines[version].startswith(b"Linux version 5.15.41-lab126 "):
        raise RuntimeError("Unexpected stock kernel version")
    ordered(once(b"U-Boot 2019.04-"), once(b"Starting kernel ..."),
            once(b"Booting Linux on physical CPU"), version)

    # Initramfs /init and the MMC rescan worker can run concurrently.
    # Keep ordering within each branch and require both before loop setup.
    init = once(b"Run /init as init process")
    parts = once(b"mmcblk0: p1")
    if lines[parts] != b"mmcblk0: p1 p2 p3 p4 p5 p6 p7 p8 p9 p10":
        raise RuntimeError("Unexpected partition count")
    system = len(lines) if stop_at_loop else once(MOUNT)
    boot = [once(f"mmcblk0boot{i}:".encode()) for i in (0, 1)]
    sizes = []
    for i, position in enumerate(boot):
        match = re.fullmatch(rb"mmcblk0boot%d: mmc0:0001 QEMU!! ([48])\.00 MiB" % i, lines[position])
        if not match or int(match[1]) != boot_mib:
            raise RuntimeError("Simulated boot area does not match the selected geometry")
        sizes.append(int(match[1]) << 20)
    ordered(version, once(b"mmcblk0: mmc0:0001 QEMU!! 14.7 GiB"), parts, *boot, system)
    full = P10.size // 512
    loop = once(f"loop0: detected capacity change from 0 to {full}".encode())
    ordered(version, init, loop)
    ordered(parts, loop, once(f"loop0: detected capacity change from {full} to {user_mount.LOOP_SECTORS}".encode()),
            once(LOOP if formatted else BLANK), system)
    if (BLANK if formatted else LOOP) in log:
        raise RuntimeError("Conflicting user-store mount evidence")
    # Preserve the published stock control schema for the original model.
    areas = dict(linux_boot_areas=sizes) if boot_mib == 4 else {}
    return dict(**areas, linux="5.15.41-lab126", partitions=10, init_started=True, dm0_mounted=not stop_at_loop,
                loop_sectors=user_mount.LOOP_SECTORS,
                user_store="mounted" if formatted else "mount failed",
                reservation_warning=RESERVATION in log,
                waveform_warning=b"Trouble unmounting waveform partition" in log)


def _io(log, formatted, *, stop_at_loop=False):
    if type(stop_at_loop) is not bool or (stop_at_loop and not formatted):
        raise ValueError("Expected a formatted volume for early interruption")
    # The stock trace can show adjacent visits to the same PC with
    # different scratch registers. Require one contiguous group with the
    # same boot arguments, and one Linux startup in the serial log.
    visits = list(ENTRY.finditer(log))
    if (not visits or any(log[a.end():b.start()] != b"\n"
                          for a, b in zip(visits, visits[1:]))):
        raise RuntimeError("Expected one group of masked ARM32 kernel entries")
    entry = visits[0]
    # Six CPU-stopped controls on this build produced these two initial
    # writes before guest execution. The setup handle belongs to QEMU.
    # Its pointer values may be reused when the guest drive is opened.
    rows = [(m.start() < entry.start(), m[1], (m[2], m[3]), int(m[4]), int(m[5]))
            for m in IO.finditer(log)]
    if len(rows) != log.count(b"blk_co_p"):
        raise RuntimeError("Incomplete block trace")
    if (len(rows) < 3 or rows[0][2] != rows[1][2]
            or [(early, op, offset, length) for early, op, _, offset, length in rows[:2]]
            != [(True, b"pwritev", 0, 65536), (True, b"pwritev", 65536, 131072)]):
        raise RuntimeError("Unexpected QEMU snapshot initialization")
    rows = rows[2:]
    devices = {dev for early, op, dev, offset, _ in rows
               if early and op == b"preadv" and offset == P1.start}
    if len(devices) != 1:
        raise RuntimeError("Ambiguous virtual storage trace")
    media = devices.pop()
    start = P1.start
    end = start + INPUTS["boot.img"][0]
    ranges = []
    system = header = False
    written = set()
    for early, op, dev, offset, count in rows:
        if dev != media:
            raise RuntimeError("Unexpected additional media handle")
        stop = offset + count
        if offset % 512 or not count or count % 512 or stop > SIZE:
            raise RuntimeError("Invalid virtual media extent")
        if op == b"pwritev":
            if not P10.start <= offset < stop <= P10.end or early or not formatted:
                raise RuntimeError("Unexpected guest write in early stock startup")
            written.add(10)
        elif early and offset < end and stop > start:
            ranges.append((offset, stop))
        elif not early:
            if stop_at_loop and offset < P8.end and stop > P8.start:
                raise RuntimeError("Linux reached the system partition before the early reset")
            system |= P8.start <= offset < stop <= P8.end
            superblock = user_fixture.FS_START + 1024
            header |= offset <= superblock and stop >= superblock + 512
    cursor = start
    for left, right in sorted(ranges):
        if left > cursor:
            break
        cursor = max(cursor, right)
    if cursor < end or system == stop_at_loop or not header or bool(written) != formatted:
        raise RuntimeError("Incomplete stock storage evidence")
    return dict(kernel_read_bytes=end - start, stock_arm32_entry=True, p8_read_after_entry=system,
                p10_header_read=header, overlay_write_partitions=sorted(written))


def _command(qemu, folder, disk):
    # Relative names are fixed, so the QEMU option parser never sees an
    # externally supplied image name, protocol, comma or backing device.
    if disk != folder / "synthetic.raw" or not stat.S_ISREG(disk.lstat().st_mode):
        raise ValueError("Expected a generated regular file")
    return [qemu, "-no-user-config", "-nodefaults", "-display", "none", "-nic", "none",
            "-monitor", "none", "-no-reboot", "-m", "1G", "-accel", "tcg,thread=multi",
            "-M", "mt8113-bellatrix4,board=amaro,boot-stage=u-boot,device-profile=production,"
            "bl2=bl2.img,tee=tee.img", "-bios", "u-boot.bin", "-serial", "file:uart",
            "-drive", "file=synthetic.raw,format=raw,snapshot=on,if=sd,index=0",
            "-trace", "enable=blk_co_p*", "-d", "cpu", "-dfilter", "0x40008000..0x40008007",
            "-D", "trace"]


def _digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").digest()


def _boot(qemu, formatted):
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory).resolve()
        disk = _base(folder, formatted)
        before = _digest(disk)
        return _start_stock(qemu, folder, disk, formatted, before)


def _counted(args, shift):
    """Step a private simulator clock by 1 or 16 ns per virtual instruction."""
    if type(shift) is not int or shift not in (0, 4) or args.count("tcg,thread=multi") != 1 or "-icount" in args:
        raise ValueError("Unexpected simulated clock mode")
    args = list(args)
    args[args.index("tcg,thread=multi")] = "tcg,thread=single"
    return [*args, "-icount", f"shift={shift},sleep=off"]


def _start_stock(qemu, folder, disk, formatted, before, *, counted_control=False, boot_mib=8):
    """Start the stock VM with a fresh overlay and fresh boot evidence."""
    if any(os.path.lexists(folder / name) for name in ("uart", "trace")):
        raise RuntimeError("Stale stock startup evidence")
    uart, trace = folder / "uart", folder / "trace"
    args = _command(qemu, folder, disk)
    if counted_control:
        args = _counted(args, 0)
    with subprocess.Popen(args, cwd=folder,
                          env=dict(os.environ, TMPDIR=str(folder)),
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as vm:
        start = time.monotonic()
        deadline = start + (210 if counted_control else 55)
        try:
            while vm.poll() is None and time.monotonic() < deadline:
                if ((trace.exists() and trace.stat().st_size > 16 << 20) or
                        (uart.exists() and uart.stat().st_size > 1 << 20)):
                    raise RuntimeError("Oversized stock startup trace")
                if uart.exists() and MOUNT in uart.read_bytes():
                    elapsed = round((time.monotonic() - start) * 1000)
                    break
                time.sleep(.05)
            else:
                raise RuntimeError("Stock trial stopped before the dm-0 mount")
        finally:
            if vm.poll() is None:
                vm.terminate()
            try:
                vm.wait(timeout=5)
            except subprocess.TimeoutExpired:
                vm.kill()
                vm.wait()
                raise RuntimeError("Could not stop the stock VM cleanly") from None
    if vm.returncode or _digest(disk) != before:
        raise RuntimeError("Guest failed or changed its base disk")
    result = dict(**_serial(uart.read_bytes(), formatted, boot_mib=boot_mib), **_io(trace.read_bytes(), formatted),
                  base_unchanged=True)
    if counted_control:
        return dict(stock=result, clock_shift=0, host_wait_ms=elapsed, mmc_before_init=_init_position(uart.read_bytes()))
    return result


def run(qemu):
    layout.audit(stock_report=None, partition_report=None)
    qemu = Path(qemu).resolve(strict=True)
    return dict(simulation="passed", hardware_ready=False, recovery="unverified",
                temporary_boot="unverified", verified_backup_bytes=0, synthetic=True,
                user_area_bytes=SIZE, emulated_boot_area_bytes=8 << 20, firmware="5.20.3",
                start_stage="U-Boot", stop_stage="dm-0 mounted",
                blank=_boot(qemu, False), ext4=_boot(qemu, True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
