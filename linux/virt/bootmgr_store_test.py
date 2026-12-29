"""Exercise the store-backed p1 boot-manager profile on QEMU virt."""
import argparse
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
WORK = Path("target/gpl-virt")
OUT = WORK / "bootmgr-store-test"
CACHE = WORK / "bootmgr-assets"
INIT = Path("linux/virt/bootmgr")
BASE_CMDLINE = 'console=ttyAMA0 earlycon=pl011,0x09000000 rdinit=/init panic=1 loglevel=7 test.bootmgr.role=keep test.note="a  bootmgr.role=keep b"'
BOOTMGR_MARKER = "INKLAB_BOOT_MANAGER_START:p1-kexec-boot-manager"
MARKER_ARG = "inklab.bootmgr.marker=" + BOOTMGR_MARKER
INPUT_CMDLINE = ("bootmgr.role=stock inklab.bootmgr.marker=OLD " +
                 BASE_CMDLINE +
                 " bootmgr.role=target inklab.bootmgr.marker=OLDER bootmgr.role=old")
STORE_RELEASE = "5.15.41-zero-store"
STOCK_RELEASE = "5.15.41-zero-stock"
KERNELS = {
    "store": (WORK / "bootmgr-store-out",
              "2a8cb41aced942076a5c5b011d9a4a6d0fa8c84c9d09fd711047f1bd3fec4c4f"),
    "stock": (WORK / "bootmgr-stock-out",
              "df153055e54b9a5dc1932e6a100f26189486d03d18dd83361fb296138302b766"),
}
ASSETS = {
    "/bin/busybox": ("busybox/bin/busybox",
                     "9b89dbebc390b4b9174a449df18b422892387bf35717a63cf1e0aef5b4e8dcfe"),
    "/usr/sbin/kexec": ("kexec-apk/kexec/usr/sbin/kexec",
                        "aeaf3d4a99831ff56f3af685095e6d293fd0f7e3f5264cef34ba9246aec57e71"),
    "/lib/ld-musl-armhf.so.1": ("kexec-apk/musl/lib/ld-musl-armhf.so.1",
                               "30ad527c462b535e1b83932f70f1b6f3b00d999f95683fc1c3a877d0ac8e779e"),
    "/usr/lib/liblzma.so.5": ("kexec-apk/xz-libs-5.8.5-r0/usr/lib/liblzma.so.5.8.5",
                              "baba3625e55da21be7f2d654de34b94f6ee35374790f804339ab2a7a412e3c0a"),
    "/usr/lib/libz.so.1": ("kexec-apk/zlib-1.4-r0/usr/lib/libz.so.1.4",
                           "da5dd062f7bb2334452e6da0fffccdd691a4a478a502c4bdadbb3c29bca0bca1"),
    "/usr/lib/libzstd.so.1": ("kexec-apk/zstd-libs/usr/lib/libzstd.so.1.6.0",
                              "064a6aacc93e846882fd46772b89e6e659c16dfe03d0a2928de53f7f1e69c019"),
}
STORE_OFFSET = 8192
FS_BLOCKS = 8192
PREFIX = bytes((i * 37 + 11) & 0xFF for i in range(STORE_OFFSET))
STATE_MAGIC = "INKLAB-BOOTMGR-2"
LIMIT = 3
BAD_KERNEL = b"INKLAB-BAD-KERNEL " * 4096
P1_DEV = "/dev/vdb"
P1_ALIGN = 4096
P1_KERNEL_OFFSET = 4096

SHIM_SCRIPT = """#!/bin/busybox sh
out() { echo "$@" > /dev/console; }
mount_state=0
loop_state=0
if grep -q ' /mnt/store ' /proc/mounts 2>/dev/null; then mount_state=1; fi
if [ -e /sys/block/loop0/loop/backing_file ]; then loop_state=1; fi
out "KEXEC_SHIM_CHECK mount=$mount_state loop=$loop_state"
for a in "$@"; do
    out "KEXEC_SHIM_ARG $a"
done
dtb=$(sha256sum /tmp/dtb 2>/dev/null)
out "KEXEC_SHIM_DTB ${dtb%% *}"
src=$(sha256sum /sys/firmware/fdt 2>/dev/null)
out "KEXEC_SHIM_DTB_SOURCE ${src%% *}"
if [ -e /etc/fail-target-load ]; then
    for a in "$@"; do
        case "$a" in /tmp/target.kernel)
            echo "simulated target load failure" >&2
            exit 1;;
        esac
    done
fi
exec /usr/sbin/kexec.real "$@"
"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def find_tools():
    tools = {}
    for name in ("mke2fs", "debugfs", "e2fsck"):
        for directory in ("/opt/homebrew/opt/e2fsprogs/sbin",
                          "/usr/local/opt/e2fsprogs/sbin"):
            candidate = Path(directory) / name
            if candidate.exists():
                tools[name] = str(candidate)
                break
        else:
            found = shutil.which(name)
            if not found:
                raise ValueError(f"missing e2fsprogs tool: {name}")
            tools[name] = found
    return tools


def verify_inputs():
    kernels = {}
    for role, (directory, expected) in KERNELS.items():
        path = directory / "arch/arm/boot/zImage"
        data = path.read_bytes()
        if digest(data) != expected:
            raise ValueError(f"kernel checksum mismatch: {path}")
        kernels[role] = data
    CACHE.mkdir(parents=True, exist_ok=True)
    for dest, (source, expected) in ASSETS.items():
        cached = CACHE / Path(dest).name
        path = cached if cached.exists() else Path("/private/tmp/inklab-" + source)
        data = path.read_bytes()
        if digest(data) != expected:
            raise ValueError(f"asset checksum mismatch: {path}")
        if path != cached:
            cached.write_bytes(data)
    return kernels


def base_entries():
    entries = [f"dir /{d} 0755 0 0" for d in
               "bin dev etc lib mnt proc sbin sys tmp usr usr/sbin usr/lib".split()]
    entries += ["nod /dev/console 0600 0 0 c 5 1", "nod /dev/null 0666 0 0 c 1 3"]
    return entries


def align_up(value, alignment=P1_ALIGN):
    return (value + alignment - 1) & ~(alignment - 1)


def cpio_xz(manifest):
    from build_manager_initramfs import write_newc, xz_manager

    pins = {dest: sha for dest, (_, sha) in ASSETS.items()}
    pins["/usr/sbin/kexec.real"] = pins.pop("/usr/sbin/kexec")
    entries = manifest.read_text().splitlines()
    for entry in entries:
        kind, dest, rest = entry.split(maxsplit=2)
        if kind == "file" and dest not in pins:
            source = rest.rsplit(maxsplit=3)[0]
            pins[dest] = digest((ROOT / source).read_bytes())
    return xz_manager(write_newc(entries, pins=pins))


def manager_initrd(directory, conf_text, fail_target_load):
    entries = base_entries()
    entries.append(f"file /init {INIT / 'manager-store-init'} 0755 0 0")
    for dest in ASSETS:
        # Keep the real binary off PATH so the shim must be resolved by name
        # exactly as /usr/sbin/kexec is in the production initramfs.
        real_dest = "/usr/sbin/kexec.real" if dest == "/usr/sbin/kexec" else dest
        entries.append(f"file {real_dest} {CACHE / Path(dest).name} 0755 0 0")
    conf = directory / "bootmgr.conf"
    conf.write_text(conf_text)
    entries.append(f"file /etc/bootmgr.conf {conf} 0644 0 0")
    shim = directory / "kexec-shim"
    shim.write_text(SHIM_SCRIPT)
    entries.append(f"file /usr/sbin/kexec {shim} 0755 0 0")
    if fail_target_load:
        marker = directory / "fail-target-load"
        marker.write_bytes(b"")
        entries.append(f"file /etc/fail-target-load {marker} 0644 0 0")
    manifest = directory / "manager.list"
    manifest.write_text("\n".join(entries) + "\n")
    return cpio_xz(manifest)


def payload_initrd(directory, kind, conf_text, fixture, target_fail=False):
    entries = base_entries()
    entries.append(f"file /init {INIT / 'target-store-init'} 0755 0 0")
    entries.append(f"file /bin/busybox {CACHE / 'busybox'} 0755 0 0")
    conf = directory / f"{kind}.conf"
    conf.write_text(conf_text)
    entries.append(f"file /etc/bootmgr.conf {conf} 0644 0 0")
    fix = directory / f"{kind}.fixture"
    fix.write_text(fixture)
    entries.append(f"file /etc/fixture {fix} 0644 0 0")
    if target_fail:
        marker = directory / f"{kind}.target-fail"
        marker.write_bytes(b"")
        entries.append(f"file /etc/target-fail {marker} 0644 0 0")
    manifest = directory / f"{kind}.list"
    manifest.write_text("\n".join(entries) + "\n")
    return cpio_xz(manifest)


def store_conf(stock_bytes, stock_initrd, kernel_offset, initrd_offset, p1_bytes):
    return (
        "STORE_DEV=/dev/vda\n"
        f"STORE_OFFSET={STORE_OFFSET}\n"
        "STORE_MOUNT=/mnt/store\n"
        f"LIMIT={LIMIT}\n"
        "STATE_FILE=inklab/bootmgr.state\n"
        "REQUEST_FILE=inklab/request\n"
        "TARGET_CONFIG=inklab/target.conf\n"
        f"P1_DEV={P1_DEV}\n"
        f"P1_BYTES={p1_bytes}\n"
        f"STOCK_KERNEL_OFFSET={kernel_offset}\n"
        f"STOCK_KERNEL_SIZE={len(stock_bytes)}\n"
        f"STOCK_KERNEL_SHA256={digest(stock_bytes)}\n"
        f"STOCK_INITRD_OFFSET={initrd_offset}\n"
        f"STOCK_INITRD_SIZE={len(stock_initrd)}\n"
        f"STOCK_INITRD_SHA256={digest(stock_initrd)}\n"
    )


def target_conf(kernel_path, kernel_bytes, initrd_bytes, kernel_sha=None, initrd_sha=None):
    return (
        f"TARGET_KERNEL={kernel_path}\n"
        f"TARGET_KERNEL_SIZE={len(kernel_bytes)}\n"
        f"TARGET_KERNEL_SHA256={kernel_sha or digest(kernel_bytes)}\n"
        "TARGET_INITRD=/inklab/astra/initrd\n"
        f"TARGET_INITRD_SIZE={len(initrd_bytes)}\n"
        f"TARGET_INITRD_SHA256={initrd_sha or digest(initrd_bytes)}\n"
    )


def state_bytes(mode, attempts):
    return f"magic={STATE_MAGIC}\nmode={mode}\nattempts={attempts}\n".encode()


INITIAL = {
    "invalid_mount": (None, b"target"),
    "target_request_alias": (None, b"target"),
    "default_stock": (None, None),
    "request_target_ok": (("normal", 2), b"target"),
    "request_invalid": (None, b"target\n"),
    "target_missing_config": (None, b"target"),
    "target_bad_hash": (None, b"target"),
    "target_bad_image": (None, b"target"),
    "target_bad_initrd": (None, b"target"),
    "target_symlink": (None, b"target"),
    "target_bad_path": (None, b"target"),
    "target_load_fail": (None, b"target"),
    "target_hardlink": (None, b"target"),
    "target_nul": (None, b"target"),
    "target_duplicate": (None, b"target"),
    "state_invalid": (("normal", 2), b"target"),
    "request_immutable": (None, b"target"),
    "state_write_fail": (None, b"target"),
    "safe_transition": (("normal", 3), b"target"),
    "safe_hold": (("safe", 3), b"target"),
    "safe_persist_fail": (("normal", 3), b"target"),
    "attempts_accumulate": (None, b"target"),
    "stock_bad_image": (None, None),
    "stock_missing": (None, None),
    "store_bad": (None, None),
}


def shim_token(args):
    return ("shim", "mount=0 loop=0", tuple(args), True)


def load_shim(role):
    if role == "stock":
        kernel, initrd = "/tmp/stock.kernel", "/tmp/stock.initrd"
        cmdline = BASE_CMDLINE + " " + MARKER_ARG
    else:
        kernel = "/tmp/target.kernel"
        initrd = "/tmp/target.initrd"
        cmdline = BASE_CMDLINE + " " + MARKER_ARG + " bootmgr.role=target"
    return shim_token(["-c", "-l", kernel, f"--initrd={initrd}",
                       "--dtb=/tmp/dtb", f"--command-line={cmdline}"])


def exec_shim():
    return shim_token(["-c", "-e"])


def header(state_source, mode, attempts, request):
    return [
        f"Linux version {STORE_RELEASE} ",
        "BOOTMGR_STORE_MOUNT mode=ro ok",
        f"BOOTMGR_REQUEST content={request}",
        f"BOOTMGR_START kernel={STORE_RELEASE} state_source={state_source} "
        f"mode={mode} attempts={attempts} limit={LIMIT}",
    ]


def stock_tail(reason):
    return [
        f"BOOTMGR_DECISION select=stock reason={reason}",
        load_shim("stock"),
        "BOOTMGR_KEXEC_LOAD role=stock ok",
        "BOOTMGR_KEXEC_EXEC role=stock",
        exec_shim(),
        f"Linux version {STOCK_RELEASE} ",
        "BOOTMGR_TARGET role=stock mark=ok",
        "BOOTMGR_TARGET_DONE",
        "reboot: Power down",
    ]


def target_ok_tail(attempts):
    return [
        "BOOTMGR_DECISION select=target reason=request_target",
        load_shim("target"),
        "BOOTMGR_KEXEC_LOAD role=target ok",
        "BOOTMGR_KEXEC_EXEC role=target",
        exec_shim(),
        f"Linux version {STORE_RELEASE} ",
        f"BOOTMGR_TARGET_STATE stage=before mode=normal attempts={attempts} limit={LIMIT}",
        f"BOOTMGR_TARGET_STATE stage=after mode=normal attempts=0 limit={LIMIT}",
        "BOOTMGR_TARGET_SAVED",
        "BOOTMGR_TARGET role=target mark=ok",
        "BOOTMGR_TARGET_DONE",
        "reboot: Power down",
    ]


def target_fail_tail(attempts):
    return [
        "BOOTMGR_DECISION select=target reason=request_target",
        load_shim("target"),
        "BOOTMGR_KEXEC_LOAD role=target ok",
        "BOOTMGR_KEXEC_EXEC role=target",
        exec_shim(),
        f"Linux version {STORE_RELEASE} ",
        f"BOOTMGR_TARGET_STATE stage=before mode=normal attempts={attempts} limit={LIMIT}",
        "BOOTMGR_TARGET role=target mark=fail",
        "BOOTMGR_TARGET_FAILED",
        "reboot: Power down",
    ]


def target_invalid_tail(part):
    return [
        f"BOOTMGR_TARGET_INVALID part={part}",
        "BOOTMGR_REQUEST_CONSUME ok",
        "BOOTMGR_FALLBACK select=stock reason=target_invalid",
    ] + stock_tail("target_invalid")


@dataclass(frozen=True)
class BootCase:
    expected_events: tuple
    final_state: object
    final_request: object
    readonly: bool = False
    readd_request: bool = False


def build_boot_cases(name):
    if name == "invalid_mount":
        return [BootCase((f"Linux version {STORE_RELEASE} ",
                          "BOOTMGR_FATAL no_bootable_payload",
                          "reboot: Power down"), None, b"target")]
    if name == "default_stock":
        return [BootCase(tuple(header("default", "normal", 0, "none") +
                               stock_tail("no_request")), None, None)]
    if name == "request_target_ok":
        events = (header("disk", "normal", 2, "target") +
                  ["BOOTMGR_STATE_SAVE mode=normal attempts=3 limit=3",
                   "BOOTMGR_REQUEST_CONSUME ok"] +
                  target_ok_tail(3))
        return [BootCase(tuple(events), ("normal", 0), None)]
    if name == "request_invalid":
        events = (header("default", "normal", 0, "invalid") +
                  ["BOOTMGR_REQUEST_INVALID",
                   "BOOTMGR_REQUEST_CONSUME ok",
                   "BOOTMGR_FALLBACK select=stock reason=request_invalid"] +
                  stock_tail("request_invalid"))
        return [BootCase(tuple(events), None, None)]
    if name == "state_invalid":
        events = (header("invalid", "safe", 0, "target") +
                  ["BOOTMGR_REQUEST_CONSUME ok"] + stock_tail("safe_mode"))
        return [BootCase(tuple(events), state_bytes("normal", 2) + b"mode=safe\n", None)]
    if name == "request_immutable":
        events = (header("default", "normal", 0, "target") +
                  ["BOOTMGR_STATE_SAVE mode=normal attempts=1 limit=3",
                   "BOOTMGR_REQUEST_CONSUME failed",
                   "BOOTMGR_FALLBACK select=stock reason=request_consume_failed"] +
                  stock_tail("request_consume_failed"))
        return [BootCase(tuple(events), ("normal", 1), b"target")]
    if name in ("target_request_alias", "target_hardlink", "target_duplicate", "target_nul",
                "target_missing_config", "target_bad_hash", "target_bad_image",
                "target_bad_initrd", "target_symlink", "target_bad_path"):
        part = {
            "target_request_alias": "config",
            "target_missing_config": "config",
            "target_nul": "config",
            "target_duplicate": "config",
            "target_hardlink": "kernel",
            "target_bad_hash": "kernel",
            "target_bad_image": "kernel",
            "target_bad_initrd": "initrd",
            "target_symlink": "kernel",
            "target_bad_path": "config",
        }[name]
        events = header("default", "normal", 0, "target") + target_invalid_tail(part)
        return [BootCase(tuple(events), None, None)]
    if name == "target_load_fail":
        events = (header("default", "normal", 0, "target") +
                  ["BOOTMGR_STATE_SAVE mode=normal attempts=1 limit=3",
                   "BOOTMGR_REQUEST_CONSUME ok",
                   "BOOTMGR_DECISION select=target reason=request_target",
                   load_shim("target"),
                   "BOOTMGR_KEXEC_LOAD role=target failed rc=1",
                   "BOOTMGR_TARGET_LOAD_FAILED attempts=1",
                   "BOOTMGR_FALLBACK select=stock reason=target_load_failed"] +
                  stock_tail("target_load_failed"))
        return [BootCase(tuple(events), ("normal", 1), None)]
    if name == "state_write_fail":
        events = (header("default", "normal", 0, "target") +
                  ["BOOTMGR_STORE_OPEN_FAILED mode=rw",
                   "BOOTMGR_STATE_FAILED reason=target_attempt",
                   "BOOTMGR_FALLBACK select=stock reason=state_write_failed"] +
                  stock_tail("state_write_failed"))
        return [BootCase(tuple(events), None, b"target", readonly=True)]
    if name == "safe_transition":
        events = (header("disk", "normal", 3, "target") +
                  ["BOOTMGR_STATE_SAVE mode=safe attempts=3 limit=3",
                   "BOOTMGR_REQUEST_CONSUME ok",
                   "BOOTMGR_SAFE_MODE attempts=3 limit=3"] +
                  stock_tail("safe_mode"))
        return [BootCase(tuple(events), ("safe", 3), None)]
    if name == "safe_hold":
        events = (header("disk", "safe", 3, "target") +
                  ["BOOTMGR_REQUEST_CONSUME ok"] +
                  stock_tail("safe_mode"))
        return [BootCase(tuple(events), ("safe", 3), None)]
    if name == "safe_persist_fail":
        events = (header("disk", "normal", 3, "target") +
                  ["BOOTMGR_STORE_OPEN_FAILED mode=rw",
                   "BOOTMGR_STATE_FAILED reason=safe_mode",
                   "BOOTMGR_REQUEST_CONSUME failed",
                   "BOOTMGR_SAFE_MODE attempts=3 limit=3"] +
                  stock_tail("safe_mode"))
        return [BootCase(tuple(events), ("normal", 3), b"target", readonly=True)]
    if name == "attempts_accumulate":
        cases = []
        for attempts in (1, 2, 3):
            source = "default" if attempts == 1 else "disk"
            events = (header(source, "normal", attempts - 1, "target") +
                      [f"BOOTMGR_STATE_SAVE mode=normal attempts={attempts} limit={LIMIT}",
                       "BOOTMGR_REQUEST_CONSUME ok"] +
                      target_fail_tail(attempts))
            cases.append(BootCase(tuple(events), ("normal", attempts), None,
                                  readd_request=True))
        events = (header("disk", "normal", 3, "target") +
                  ["BOOTMGR_STATE_SAVE mode=safe attempts=3 limit=3",
                   "BOOTMGR_REQUEST_CONSUME ok",
                   "BOOTMGR_SAFE_MODE attempts=3 limit=3"] +
                  stock_tail("safe_mode"))
        cases.append(BootCase(tuple(events), ("safe", 3), None))
        return cases
    if name in ("stock_bad_image", "stock_missing"):
        events = header("default", "normal", 0, "none") + [
            "BOOTMGR_DECISION select=stock reason=no_request",
            "BOOTMGR_STOCK_INVALID part=kernel",
            "BOOTMGR_FATAL no_bootable_payload",
            "reboot: Power down",
        ]
        return [BootCase(tuple(events), None, None)]
    if name == "store_bad":
        events = ([f"Linux version {STORE_RELEASE} ",
                   "BOOTMGR_STORE_FAILED stage=open",
                   "BOOTMGR_FALLBACK select=stock reason=store_open_failed"] +
                  stock_tail("store_open_failed"))
        return [BootCase(tuple(events), None, None)]
    raise ValueError(f"unknown scenario: {name}")


SCENARIOS = {name: build_boot_cases(name) for name in INITIAL}


def prepare(name, directory, kernels, tools):
    root = directory / "root"
    astra_dir = root / "inklab/astra"
    astra_dir.mkdir(parents=True)
    target_kernel_file = kernels["store"]
    target_kernel_conf_bytes = kernels["store"]
    target_kernel_path = "/inklab/astra/zImage"
    target_kernel_sha = None
    target_initrd_file = None
    target_initrd_conf_bytes = None
    target_initrd_sha = None
    target_initrd_fail = False
    target_conf_present = True
    target_kernel_symlink = False
    target_initrd_present = True
    manager_fail_target = name == "target_load_fail"

    if name == "target_missing_config":
        target_conf_present = False
    elif name == "target_bad_hash":
        target_kernel_sha = digest(b"wrong-target-kernel")
    elif name == "target_bad_image":
        target_kernel_file = BAD_KERNEL
        target_kernel_conf_bytes = BAD_KERNEL
    elif name == "target_bad_initrd":
        pass
    elif name == "target_symlink":
        target_kernel_symlink = True
        target_kernel_conf_bytes = kernels["stock"]
    elif name == "target_bad_path":
        target_kernel_path = "/inklab/../etc/passwd"
        target_kernel_conf_bytes = kernels["store"]
    elif name == "attempts_accumulate":
        target_initrd_fail = True

    # The stock initrd is built first because its digest and length are pinned
    # in the manager's trusted configuration and determine the p1 layout.
    placeholder_conf = store_conf(b"x", b"y", 4096, 8192, 12288)
    stock_initrd = payload_initrd(directory, "stock", placeholder_conf, "stock")
    p1_kernel = kernels["stock"]
    kernel_offset = P1_KERNEL_OFFSET
    initrd_offset = align_up(kernel_offset + len(p1_kernel))
    p1_bytes = align_up(initrd_offset + len(stock_initrd))
    conf_text = store_conf(p1_kernel, stock_initrd, kernel_offset, initrd_offset,
                           p1_bytes)
    target_initrd = payload_initrd(directory, "target", conf_text,
                                   "target-fail" if target_initrd_fail else "target",
                                   target_fail=target_initrd_fail)
    if target_initrd_file is None:
        target_initrd_file = target_initrd
    if target_initrd_conf_bytes is None:
        target_initrd_conf_bytes = target_initrd
    if name == "target_bad_initrd":
        target_initrd_file = target_initrd[:-1] + bytes([target_initrd[-1] ^ 1])

    if target_kernel_symlink:
        (astra_dir / "real.zImage").write_bytes(target_kernel_conf_bytes)
        os.symlink("real.zImage", astra_dir / "zImage")
    else:
        (astra_dir / "zImage").write_bytes(target_kernel_file)
    if target_initrd_present:
        (astra_dir / "initrd").write_bytes(target_initrd_file)
    if target_conf_present:
        (root / "inklab/target.conf").write_text(
            target_conf(target_kernel_path, target_kernel_conf_bytes,
                        target_initrd_conf_bytes,
                        kernel_sha=target_kernel_sha, initrd_sha=target_initrd_sha))

    config = root / "inklab/target.conf"
    if name == "invalid_mount":
        conf_text = conf_text.replace("STORE_MOUNT=/mnt/store", "STORE_MOUNT=/tmp")
    elif name == "target_request_alias":
        config.write_text(target_conf(target_kernel_path, target_kernel_conf_bytes, b"target")
                          .replace("/inklab/astra/initrd", "/inklab/request"))
    elif name == "target_hardlink":
        os.link(astra_dir / "zImage", astra_dir / "alias")
    elif name == "target_duplicate":
        config.write_bytes(config.read_bytes() + b"TARGET_KERNEL=/inklab/astra/zImage\n")
    elif name == "target_nul":
        config.write_bytes(config.read_bytes().replace(b"zImage", b"z\0Image"))

    initial_state, initial_request = INITIAL[name]
    if initial_state is not None:
        (root / "inklab/bootmgr.state").write_bytes(state_bytes(*initial_state))
    if name == "state_invalid":
        (root / "inklab/bootmgr.state").write_bytes(SCENARIOS[name][0].final_state)
    if initial_request is not None:
        (root / "inklab/request").write_bytes(initial_request)

    p1_image = bytearray(p1_bytes)
    p1_image[kernel_offset:kernel_offset + len(p1_kernel)] = p1_kernel
    p1_image[initrd_offset:initrd_offset + len(stock_initrd)] = stock_initrd
    if name == "stock_bad_image":
        p1_image[kernel_offset + 100] ^= 0xFF
    elif name == "stock_missing":
        p1_image = bytearray(kernel_offset)
    p1_disk = directory / "p1.raw"
    p1_disk.write_bytes(bytes(p1_image))

    disk = directory / "disk.raw"
    if name == "store_bad":
        disk.write_bytes(PREFIX + bytes(1 << 20))
    else:
        fs_img = directory / "base.fs"
        command = [
            tools["mke2fs"], "-q", "-F", "-t", "ext4", "-b", "4096",
            "-I", "256", "-i", "32768",
            "-U", "11111111-2222-3333-4444-555555555555",
            "-O", "^orphan_file,^metadata_csum_seed,^casefold",
            "-E", "root_owner=0:0", "-d", "root", "base.fs", str(FS_BLOCKS),
        ]
        result = subprocess.run(command, cwd=directory, capture_output=True)
        if result.returncode != 0:
            raise ValueError(f"mke2fs failed: {result.stderr.decode(errors='replace')}")
        if name == "request_immutable":
            debugfs(tools, fs_img, "set_inode_field /inklab/request flags 0x80010", write=True)
        fs_bytes = fs_img.read_bytes()
        if len(fs_bytes) != FS_BLOCKS * 4096:
            raise ValueError(f"unexpected fs image size: {len(fs_bytes)}")
        disk.write_bytes(PREFIX + fs_bytes)

    ramdisk = directory / "manager.cpio.xz"
    ramdisk.write_bytes(manager_initrd(directory, conf_text, manager_fail_target))
    return disk, p1_disk, ramdisk, SCENARIOS[name], name != "store_bad"


def run(kernel, ramdisk, disk, p1_disk, log, readonly=False):
    command = [
        "qemu-system-arm", "-machine", "virt,highmem=off", "-cpu", "cortex-a15",
        "-accel", "tcg", "-smp", "1", "-m", "1024M", "-display", "none",
        "-monitor", "none", "-nic", "none", "-no-reboot", "-serial", "stdio",
        "-drive", f"file={p1_disk},format=raw,if=none,id=vd1,readonly=on",
        "-device", "virtio-blk-device,drive=vd1",
        "-drive", f"file={disk},format=raw,if=none,id=vd0,readonly={'on' if readonly else 'off'}",
        "-device", "virtio-blk-device,drive=vd0", "-kernel", str(kernel),
        "-initrd", str(ramdisk), "-append", INPUT_CMDLINE,
    ]
    deadline = time.monotonic() + 45
    serial = bytearray()
    with log.open("wb") as output, subprocess.Popen(
        command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    ) as proc:
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([proc.stdout], [], [], remaining)[0]:
                    raise TimeoutError("QEMU timed out")
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                output.write(chunk)
                serial.extend(chunk)
            if proc.wait(timeout=max(0, deadline - time.monotonic())):
                raise ValueError(f"QEMU exited with {proc.returncode}")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    return serial.decode(errors="replace")


def parse_events(serial):
    events = []
    shim_lines = []
    hex_digest = re.compile(r"^[0-9a-f]{64}$")

    def flush_shim():
        nonlocal shim_lines
        if not shim_lines:
            return
        if shim_lines[0] != "KEXEC_SHIM_CHECK mount=0 loop=0":
            raise ValueError(f"bad shim check line: {shim_lines[0]!r}")
        args = []
        dtb = source = None
        for line in shim_lines[1:]:
            if line.startswith("KEXEC_SHIM_ARG "):
                args.append(line[len("KEXEC_SHIM_ARG "):])
            elif dtb is None and line.startswith("KEXEC_SHIM_DTB "):
                dtb = line[len("KEXEC_SHIM_DTB "):]
            elif source is None and line.startswith("KEXEC_SHIM_DTB_SOURCE "):
                source = line[len("KEXEC_SHIM_DTB_SOURCE "):]
            else:
                raise ValueError(f"unexpected shim line: {line!r}")
        if not dtb or not hex_digest.match(dtb) or dtb != source:
            raise ValueError(f"shim DTB hashes missing or differ: {dtb!r} vs {source!r}")
        events.append(("shim", "mount=0 loop=0", tuple(args), True))
        shim_lines = []

    for raw in serial.splitlines():
        line = raw.strip("\r")
        if line.startswith("KEXEC_SHIM_"):
            shim_lines.append(line)
            continue
        if line.startswith("BOOTMGR_KEXEC_OUT "):
            continue
        if line.startswith("BOOTMGR_"):
            flush_shim()
            events.append(line)
        elif "Linux version " in line:
            flush_shim()
            events.append("Linux version " + line.split("Linux version ")[1].split()[0] + " ")
        elif "reboot: Power down" in line:
            flush_shim()
            events.append("reboot: Power down")
    flush_shim()
    return events


def debugfs(tools, fs_img, command, *, write=False):
    args = [tools["debugfs"]] + (["-w"] if write else [])
    result = subprocess.run(args + ["-R", command, fs_img.name],
                            cwd=fs_img.parent, capture_output=True,
                            env=dict(os.environ, LC_ALL="C"))
    errors = [line for line in result.stderr.decode(errors="replace").splitlines()
              if line and not re.match(r"debugfs [0-9]+\.", line)]
    if (not result.returncode and not write and not result.stdout and
            command.startswith("cat ") and len(errors) == 1 and
            errors[0].rstrip() == command[4:] + ": File not found by ext2_lookup"):
        return None
    if result.returncode or errors:
        raise ValueError(f"debugfs {command} failed: {errors!r}")
    return result.stdout


def debugfs_cat(tools, fs_img, path):
    return debugfs(tools, fs_img, f"cat {path}")


def run_e2fsck(tools, fs_img):
    result = subprocess.run([tools["e2fsck"], "-fn", str(fs_img)], capture_output=True)
    if result.returncode != 0:
        raise ValueError(
            f"e2fsck failed rc={result.returncode}: "
            f"{result.stdout.decode(errors='replace')} {result.stderr.decode(errors='replace')}")


def verify(serial, boot, disk, directory, has_fs, tools):
    for fault in ("Kernel panic", "Oops:", "Internal error:", "BUG:", "Call trace:", "Call Trace:",
                  "WARNING: CPU:", "Unable to handle kernel", "EXT4-fs error", "Backtrace:"):
        if fault in serial:
            raise ValueError(f"kernel fault: {fault}")
    events = parse_events(serial)
    wanted = list(boot.expected_events)
    for i in range(max(len(wanted), len(events))):
        if wanted[i:i+1] != events[i:i+1]:
            raise ValueError(f"event mismatch at {i}: expected {wanted[i:i+1]!r}, got {events[i:i+1]!r}")
    data = disk.read_bytes()
    if data[:STORE_OFFSET] != PREFIX:
        raise ValueError("store prefix changed")
    if not has_fs:
        if data != PREFIX + bytes(1 << 20):
            raise ValueError("invalid store modified")
        return
    if len(data) != STORE_OFFSET + FS_BLOCKS * 4096:
        raise ValueError("store size changed")
    fs_img = directory / "check.fs"
    fs_img.write_bytes(data[STORE_OFFSET:])
    run_e2fsck(tools, fs_img)
    state = debugfs_cat(tools, fs_img, "/inklab/bootmgr.state")
    if boot.final_state is None or isinstance(boot.final_state, bytes):
        expected_state = boot.final_state
    else:
        expected_state = state_bytes(*boot.final_state)
    if state != expected_state:
        raise ValueError(f"state mismatch: expected {expected_state!r}, got {state!r}")
    request = debugfs_cat(tools, fs_img, "/inklab/request")
    if request != boot.final_request:
        raise ValueError(f"request mismatch: expected {boot.final_request!r}, got {request!r}")
    tmp = debugfs_cat(tools, fs_img, "/inklab/bootmgr.state.tmp")
    if tmp is not None:
        raise ValueError(f"stray state tmp file: {tmp!r}")


def debugfs_write_file(disk, path, content, directory, tools):
    data = disk.read_bytes()
    if data[:STORE_OFFSET] != PREFIX:
        raise ValueError("store prefix changed before host edit")
    directory = directory.resolve()
    fs_img = directory / "edit.fs"
    fs_img.write_bytes(data[STORE_OFFSET:])
    local = directory / "edit.local"
    local.write_bytes(content)
    if debugfs_cat(tools, fs_img, path) is not None:
        raise ValueError("previous request was not consumed")
    debugfs(tools, fs_img, f"write {local.name} {path}", write=True)
    if debugfs_cat(tools, fs_img, path) != content:
        raise ValueError("debugfs write did not round-trip")
    run_e2fsck(tools, fs_img)
    disk.write_bytes(PREFIX + fs_img.read_bytes())


def check_builder_layout():
    from build_manager_initramfs import make_config

    layout = dict(stock_kernel_offset=0, stock_kernel_bytes=b"k" * 4097,
                  stock_initrd_offset=8192, stock_initrd_bytes=b"i", p1_bytes=12288)
    expected = store_conf(b"k" * 4097, b"i", 0, 8192, 12288)
    expected = (expected.replace("/dev/vda", "/dev/mmcblk0p10")
                .replace("/dev/vdb", "/dev/mmcblk0p1")
                .replace("/mnt/store", "/mnt/userstore"))
    if len(expected.splitlines()) != 15 or make_config(**layout) != expected:
        raise ValueError("unexpected production config schema")
    for invalid in (dict(stock_kernel_offset=-4096), dict(stock_initrd_offset=4096),
                    dict(stock_initrd_offset=12288), dict(stock_kernel_offset=1),
                    dict(p1_dev="/dev/mmcblk0"), dict(p1_dev="/dev/mmcblk0p10"),
                    dict(p1_dev="/dev/../tmp"), dict(stock_kernel_offset=False),
                    dict(stock_initrd_offset=8192.0), dict(p1_bytes=12288.0),
                    dict(stock_initrd_bytes=b""), dict(p1_bytes=12289)):
        try:
            make_config(**(layout | invalid))
        except SystemExit:
            continue
        raise ValueError(f"builder accepted invalid layout: {invalid}")


def snapshot_manager_kernel(out, kernels):
    path = out / "manager.zImage"
    with path.open("xb") as stream:
        stream.write(kernels["store"])
    return path


def check_publication():
    from unittest.mock import patch
    import build_manager_initramfs as builder
    import prepare as source

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        original = root / "zImage"
        original.write_bytes(b"verified")
        kernels = {"store": original.read_bytes()}
        original.write_bytes(b"rebuilt")
        snapshot = snapshot_manager_kernel(root, kernels)
        if snapshot.parent != root or snapshot.read_bytes() != b"verified":
            raise ValueError("manager kernel did not use verified bytes")

        init = root / "manager-store-init"
        init.write_bytes(b"init")
        out = root / "out"
        with patch.multiple(builder, ROOT=root, INIT=Path("."), ASSETS={},
                            MANAGER_INIT_SIZE=4, MANAGER_INIT_SHA256=digest(b"init")):
            first = builder.write_manager_initramfs(out, "config")
            image = first["path"]
            image.chmod(0o640)
            with image.open("rb") as old:
                second = builder.write_manager_initramfs(out, "config")
                if (first != second or image.read_bytes() != first["image"] or
                        image.stat().st_mode & 0o777 != 0o640 or
                        os.fstat(old.fileno()).st_ino == image.stat().st_ino):
                    raise ValueError("manager replacement changed output or reused inode")
            sums = out / "SHA256SUMS"
            sums.unlink()
            os.link(image, sums)
            try:
                builder.write_manager_initramfs(out, "changed")
            except SystemExit as error:
                if "unsafe output" not in str(error):
                    raise
            else:
                raise ValueError("accepted linked manager outputs")
            if image.read_bytes() != first["image"] or (out / "bootmgr.conf").read_text() != "config":
                raise ValueError("linked output rejection modified previous build")

        config = root / "captured.config"
        checksum = root / "source.sha256"
        config.write_bytes(b"previous")
        for link in (os.symlink, os.link):
            link(config, checksum)
            with tempfile.TemporaryDirectory(dir=root) as stage:
                try:
                    source.publish_metadata(Path(stage), root, b"new")
                except ValueError as error:
                    if "unsafe metadata" not in str(error):
                        raise
                else:
                    raise ValueError("accepted linked metadata")
            if config.read_bytes() != b"previous":
                raise ValueError("linked metadata corrupted config")
            checksum.unlink()
        with tempfile.TemporaryDirectory(dir=root) as stage:
            source.publish_metadata(Path(stage), root, b"new")
        if config.read_bytes() != b"new" or checksum.read_text() != source.SOURCE_SHA + "\n":
            raise ValueError("incorrect preparation metadata")


def check_preparation_cleanup():
    import gzip
    import io
    from unittest.mock import patch
    import prepare as source

    cleanup = tempfile.TemporaryDirectory.cleanup

    def fail_cleanup(directory):
        cleanup(directory)
        raise OSError("injected cleanup failure")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        archive = root / "archive"
        archive.write_bytes(b"source")
        config = root / "config.gz"
        config.write_bytes(gzip.compress(b"config"))
        work = root / "work"
        with (patch.multiple(source, SOURCE_SHA=digest(b"source"), CONFIG_SHA=digest(b"config")),
              patch.object(source.platform, "system", return_value="Linux"),
              patch.object(source.subprocess, "run"),
              patch.object(source, "virt_poweroff"),
              patch.object(source, "change"),
              patch.object(tempfile.TemporaryDirectory, "cleanup", fail_cleanup)):
            with patch.object(Path, "rename", side_effect=OSError("rename failed")) as rename:
                try:
                    source.prepare(archive, config, work)
                except OSError as error:
                    if "injected cleanup failure" not in str(error):
                        raise
                    rename.assert_called_once_with(work / "src")
                else:
                    raise ValueError("ignored failure before publication")
            if (work / "src").exists():
                raise ValueError("published src after failed rename")

            with patch.object(sys, "stderr", new=io.StringIO()) as stderr:
                source.prepare(archive, config, work)
            if (not (work / "src").is_dir() or
                    (work / "captured.config").read_bytes() != b"config" or
                    (work / "source.sha256").read_text() != source.SOURCE_SHA + "\n"):
                raise ValueError("cleanup failure affected published preparation")
            if "warning" not in stderr.getvalue() or "injected cleanup failure" not in stderr.getvalue():
                raise ValueError("missing preparation cleanup warning")


def check_newc():
    from build_manager_initramfs import decode_xz_strict, normalize_newc_mtimes, write_newc

    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "regular file"
        source.write_bytes(b"abc")
        manifest = Path(tmp) / "fixture.list"
        manifest.write_text(f"file /init {source} 0755 0 0\n")
        os.utime(source, (100, 100))
        first = cpio_xz(manifest)
        try:
            write_newc(manifest.read_text().splitlines(), pins={"/init": digest(b"other")})
        except SystemExit:
            pass
        else:
            raise ValueError("accepted changed archive input")
        try:
            write_newc(manifest.read_text().splitlines(), pins={})
        except SystemExit:
            pass
        else:
            raise ValueError("accepted unpinned archive input")
        os.utime(source, (200, 200))
        if first != cpio_xz(manifest):
            raise ValueError("regular-file mtime changed compressed archive")
    raw = decode_xz_strict(first)
    if (len(raw) != 512 or raw[46:54] != b"00000000" or
            raw[110:120] != b"init\0\0abc\0" or raw[230:241] != b"TRAILER!!!\0" or
            normalize_newc_mtimes(raw[:46] + b"00000001" + raw[54:]) != raw):
        raise ValueError("newc round trip failed")
    trailer = write_newc([])
    oversized = trailer[:54] + b"00000040" + trailer[62:]
    for bad in (oversized[:124], oversized, trailer[:-1], trailer + b"\0",
                trailer + bytes(512), trailer[:-1] + b"x",
                raw[:115] + b"x" + raw[116:], raw[:119] + b"x" + raw[120:],
                raw[:120], raw[:118]):
        try:
            normalize_newc_mtimes(bad)
        except SystemExit:
            continue
        raise ValueError("accepted malformed newc")


def check_store_layouts():
    # Substitute an ordinary file for the sysfs sector count.
    with tempfile.TemporaryDirectory() as tmp:
        for script in ("manager-store-init", "target-store-init"):
            source = (INIT / script).read_text()
            checks = source[source.index("valid_uint()"):source.index("valid_size()")]
            checks += source[source.index("valid_store_layout()"):source.index("load_config()")]
            checks = checks.replace("/sys/class/block/${STORE_DEV#/dev/}/size", "size")
            subprocess.run(["sh", "-uc", checks + """
                P1_DEV=/dev/mmcblk0p1 STORE_DEV=/dev/mmcblk0p10 STORE_OFFSET=8192
                valid_store_layout || exit 1
                STORE_DEV=/dev/mmcblk0
                if valid_store_layout; then exit 2; fi
                P1_DEV=/dev/mmcblk0 STORE_DEV=/dev/mmcblk0p10
                if valid_store_layout; then exit 3; fi
                P1_DEV=/dev/vdb STORE_DEV=/dev/vda
                valid_store_layout || exit 4
                for STORE_OFFSET in 08192 -4096 8193 999999995904; do
                    if valid_store_layout; then exit 5; fi
                done
                STORE_OFFSET=8192
                echo 16 > size
                if store_has_room; then exit 6; fi
                echo 24 > size
                store_has_room || exit 7
            """], cwd=tmp, check=True)


def check_replay():
    # Run the real decision branches with the rw open switching to a
    # recovered filesystem view. Mock mounts, record mutations and kexec.
    source = (INIT / "manager-store-init").read_text()
    functions = source[source.index("valid_small()"):source.index("if ! load_config;")]
    functions = functions.replace("/tmp/records", "./records")
    decisions = source[source.index('echo "BOOTMGR_STORE_MOUNT mode=ro ok"'):]
    harness = functions + """
        STATE_MAGIC=INKLAB-BOOTMGR-2
        STORE_MOUNT="$PWD/ro" STATE_FILE=state REQUEST_FILE=request limit=3
        stat() {
            case "$2" in
                %f:%h)
                    [ "$LC_ALL" = C ] || return 2
                    # stat runs in a subshell. Persist the first lookup per view.
                    case "${FIRST_STATE:-}:$3" in
                        ?*:*/state)
                            if [ ! -e "$3.seen" ]; then
                                touch "$3.seen" || return 2
                                echo "stat: can't stat '$3': $FIRST_STATE" >&2
                                return 1
                            fi ;;
                    esac
                    case "${FAULT_STAT:-none}" in
                        request-both) case "$3" in */request) return 1 ;; esac ;;
                        request-ro) case "$3" in */ro/request) return 1 ;; esac ;;
                        request-rw) case "$3" in */rw/request) return 1 ;; esac ;;
                        state-both) case "$3" in */state) return 1 ;; esac ;;
                        state-ro) case "$3" in */ro/state) return 1 ;; esac ;;
                        state-rw) case "$3" in */rw/state) return 1 ;; esac ;;
                    esac
                    if [ -L "$3" ]; then echo a1ff:1
                    elif [ -d "$3" ]; then echo 41ed:2
                    elif [ -f "$3" ]; then echo 81a4:1
                    else
                        echo "stat: can't stat '$3': No such file or directory" >&2
                        return 1
                    fi
                    ;;
                %s) wc -c < "$3" | tr -d ' ' ;;
            esac
        }
        cat() {
            case "${FAULT_CAT:-none}" in
                both) case "$1" in */request) return 1 ;; esac ;;
                ro) case "$1" in */ro/request) return 1 ;; esac ;;
                rw) case "$1" in */rw/request) return 1 ;; esac ;;
            esac
            command cat "$@"
        }
        tr() {
            if [ "$1" = -d ] && [ "$2" = '\\000' ]; then
                case "${FAULT_TR:-none}" in
                    both) return 1 ;;
                    ro) case "$STORE_MOUNT" in */ro) return 1 ;; esac ;;
                    rw) case "$STORE_MOUNT" in */rw) return 1 ;; esac ;;
                esac
            fi
            command tr "$@"
        }
        store_open() { [ "$1" = rw ] || exit 2; STORE_MOUNT="$PWD/rw"; }
        store_close() { return 0; }
        fatal() { exit 3; }
        consume_request() { exit 4; }
        write_state() { exit 5; }
        prepare_target() { echo prepare_target; exit 0; }
        boot_target() { exit 7; }
        boot_stock() { echo "stock $1"; exit 0; }
    """
    mocks = harness
    harness += decisions
    reset = state_bytes("normal", 0)
    for before, after, request, recovered in (
            (state_bytes("normal", 3), reset, b"target", b"target"),
            (reset, reset, b"target\n", b"target"),
            (state_bytes("safe", 3), reset, b"target", b"target"),
            (reset, reset, b"target", b"invalid"),
            (reset, reset, b"bad", b"new"),
            (reset, reset, b"target", b"target")):
        with tempfile.TemporaryDirectory() as tmp:
            for view, state, req in (("ro", before, request), ("rw", after, recovered)):
                root = Path(tmp) / view
                root.mkdir()
                (root / "state").write_bytes(state)
                (root / "request").write_bytes(req)
            output = subprocess.check_output(["sh", "-uc", harness], cwd=tmp, text=True)
            expected = ("prepare_target" if (before, request) == (after, recovered)
                        else "stock records_changed_or_unreadable")
            if expected not in output.splitlines() or "state_source=disk" not in output:
                raise ValueError(f"unexpected replay decision: {output}")
    # An initial EIO must stop the decision even if hashing would succeed.
    # A transient ENOENT instead exercises the parsed-state/digest guard.
    safe = state_bytes("safe", 3)
    for diagnostic, expected in (
            ("Input/output error", "stock safe_mode"),
            ("No such file or directory", "stock records_changed_or_unreadable")):
        with tempfile.TemporaryDirectory() as tmp:
            for view in ("ro", "rw"):
                root = Path(tmp) / view
                root.mkdir()
                (root / "state").write_bytes(safe)
                (root / "request").write_bytes(b"target")
            env = dict(os.environ, FIRST_STATE=diagnostic)
            # EIO on ro can short-circuit before rw. Exercise each view
            # independently too, and prove the subsequent hash is readable.
            probe = mocks + """
                for view in ro rw; do
                    STORE_MOUNT="$PWD/$view"
                    read_decision_records
                    [ -z "$records" ] || exit 8
                    record_digest "$STORE_MOUNT/state" || exit 9
                    echo
                done
            """
            sums = subprocess.check_output(
                ["sh", "-uc", probe], cwd=tmp, text=True, env=env)
            if sums.splitlines() != [hashlib.sha256(safe).hexdigest()] * 2:
                raise ValueError(f"unexpected state digests: {sums}")
            for view in ("ro", "rw"):
                (Path(tmp) / view / "state.seen").unlink()
            output = subprocess.check_output(
                ["sh", "-uc", harness], cwd=tmp, text=True, env=env)
            if expected not in output.splitlines() or "prepare_target" in output:
                raise ValueError(f"unexpected initial lookup decision: {output}")
    # A failed request read must not turn into an invalid/consume mutation even
    # when the digest reads succeed in both views.
    for fault, expected in (
            ("ro", "stock no_request"),
            ("both", "stock no_request"),
            ("rw", "stock records_changed_or_unreadable")):
        with tempfile.TemporaryDirectory() as tmp:
            for view in ("ro", "rw"):
                root = Path(tmp) / view
                root.mkdir()
                (root / "state").write_bytes(reset)
                (root / "request").write_bytes(b"target")
            env = dict(os.environ, FAULT_CAT=fault)
            output = subprocess.check_output(
                ["sh", "-uc", harness], cwd=tmp, text=True, env=env)
            if expected not in output.splitlines() or "state_source=disk" not in output:
                raise ValueError(f"unexpected request read fault decision: {output}")
    # I/O and metadata lookup failures on state/request must never become
    # malformed content that authorizes consume_request or write_state.
    for env_name, fault, expected in (
            ("FAULT_TR", "ro", "stock safe_mode"),
            ("FAULT_TR", "both", "stock safe_mode"),
            ("FAULT_TR", "rw", "stock records_changed_or_unreadable"),
            ("FAULT_STAT", "state-ro", "stock safe_mode"),
            ("FAULT_STAT", "state-both", "stock safe_mode"),
            ("FAULT_STAT", "state-rw", "stock records_changed_or_unreadable"),
            ("FAULT_STAT", "request-ro", "stock no_request"),
            ("FAULT_STAT", "request-both", "stock no_request"),
            ("FAULT_STAT", "request-rw", "stock records_changed_or_unreadable")):
        with tempfile.TemporaryDirectory() as tmp:
            for view in ("ro", "rw"):
                root = Path(tmp) / view
                root.mkdir()
                (root / "state").write_bytes(reset)
                (root / "request").write_bytes(b"target")
            env = dict(os.environ)
            env[env_name] = fault
            output = subprocess.check_output(
                ["sh", "-uc", harness], cwd=tmp, text=True, env=env)
            if (expected not in output.splitlines() or
                    "prepare_target" in output):
                raise ValueError(
                    f"unexpected {env_name}={fault} decision: {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--focused", action="store_true", help="run host checks only")
    parser.add_argument("--scenario", choices=SCENARIOS)
    parser.add_argument("--keep", action="store_true", help="retain raw disks after successful tests")
    args = parser.parse_args()
    os.chdir(ROOT)
    check_builder_layout()
    check_publication()
    check_preparation_cleanup()
    check_newc()
    check_store_layouts()
    check_replay()
    if args.focused:
        print("PASS builder layout, newc, store layouts and replay")
        return 0
    tools = find_tools()
    kernels = verify_inputs()
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / Path(tempfile.mkdtemp(dir=str(OUT), prefix="run-")).name
    manager_kernel = snapshot_manager_kernel(out, kernels)
    print(f"Artifacts: {out}", flush=True)
    names = [args.scenario] if args.scenario else list(SCENARIOS)
    passed = 0
    artifacts = []
    for name in names:
        directory = out / name
        directory.mkdir(exist_ok=True)
        disk, p1_disk, ramdisk, boots, has_fs = prepare(name, directory, kernels, tools)
        artifacts.extend([directory / "bootmgr.conf", ramdisk])
        for number, boot in enumerate(boots, 1):
            label = name if len(boots) == 1 else f"{name}-{number}"
            log = out / label / "serial.log"
            log.parent.mkdir(exist_ok=True)
            try:
                p1_before = p1_disk.read_bytes()
                serial = run(manager_kernel, ramdisk, disk, p1_disk, log,
                             readonly=boot.readonly)
                verify(serial, boot, disk, directory, has_fs, tools)
                if p1_disk.read_bytes() != p1_before:
                    raise ValueError("p1 fixture changed")
                if boot.readd_request:
                    debugfs_write_file(disk, "/inklab/request", b"target", directory, tools)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                print(f"FAIL {label}: {error} (see {log})", file=sys.stderr)
                break
            finally:
                if log.exists():
                    artifacts.append(log)
            print(f"PASS {label}", flush=True)
        else:
            passed += 1
            if not args.keep:
                disk.unlink()
                p1_disk.unlink()
                continue
        artifacts.extend([disk, p1_disk])
    with (out / "SHA256SUMS").open("w") as sums:
        for path in artifacts:
            if path.exists():
                sums.write(f"{digest(path.read_bytes())}  {path.relative_to(out)}\n")
    print(f"{passed}/{len(names)} scenarios passed")
    return int(passed != len(names))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"bootmgr store setup failed: {error}")
