"""Exercise the p1 manager and two distinct ARM kernels on QEMU virt."""
import argparse
from dataclasses import dataclass, replace
import gzip
import hashlib
import os
from pathlib import Path
import select
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
WORK = Path("target/gpl-virt")
OUT = WORK / "bootmgr-test"
CACHE = WORK / "bootmgr-assets"
INIT = Path("linux/virt/bootmgr")
MANAGER = WORK / "bootmgr-out"
RELEASE = "5.15.41-zero-"
KERNELS = {
    "bootmgr": (MANAGER, "c0334ef541de2dc5352437a86d8e0e4f6ca3ec467b218afaea814f7e3255f0ad"),
    "stock": (WORK / "bootmgr-stock-out", "df153055e54b9a5dc1932e6a100f26189486d03d18dd83361fb296138302b766"),
    "target": (WORK / "bootmgr-target-out", "0c2f65110521d92b609009511a351449f32e36d8b1bed376ec047fce2b5e0f58"),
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
OFFSETS = dict(STOCK_KERNEL=0x100000, STOCK_INITRD=0x400000,
               TARGET_KERNEL=0x700000, TARGET_INITRD=0xa00000)
DISK_SIZE = 16 << 20


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify_inputs():
    kernels = {}
    for role, (directory, expected) in KERNELS.items():
        path = directory / "arch/arm/boot/zImage"
        if digest(path.read_bytes()) != expected:
            raise ValueError(f"kernel checksum mismatch: {path}")
        kernels[role] = path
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


def initrd(directory, role, fail=False, kexec_wrapper=False):
    entries = [f"dir /{d} 0755 0 0" for d in
               "bin dev etc lib proc sbin sys tmp usr usr/sbin usr/lib".split()]
    script = "manager-init" if role == "manager" else "target-init"
    entries += ["nod /dev/console 0600 0 0 c 5 1", "nod /dev/null 0666 0 0 c 1 3",
                f"file /init {INIT / script} 0755 0 0"]
    for dest in ASSETS:
        if role == "manager" or dest == "/bin/busybox":
            entries.append(f"file {dest} {CACHE / Path(dest).name} 0755 0 0")
    if role == "manager":
        entries.append(f"file /etc/bootmgr.conf {directory}/bootmgr.conf 0644 0 0")
        # The manager uses PATH=/bin:/sbin.
        if kexec_wrapper:
            kexec_shim = directory / "kexec-shim"
            kexec_shim.write_text(
                "#!/bin/busybox sh\n"
                "for a in \"$@\"; do\n"
                "  case \"$a\" in /tmp/target.kernel)\n"
                "    echo simulated target load failure >&2; exit 1;;\n"
                "  esac\n"
                "done\n"
                "exec /usr/sbin/kexec \"$@\"\n"
            )
            entries.append(f"file /sbin/kexec {kexec_shim} 0755 0 0")
        else:
            entries.append("slink /sbin/kexec /usr/sbin/kexec 0777 0 0")
    if fail:
        (directory / "target-fail").write_bytes(b"")
        entries.append(f"file /etc/target-fail {directory}/target-fail 0644 0 0")
    manifest = directory / f"{role}.list"
    manifest.write_text("\n".join(entries) + "\n")
    archive = subprocess.check_output([MANAGER / "usr/gen_init_cpio", "-t", "0", manifest])
    return gzip.compress(archive, mtime=0)


@dataclass(frozen=True)
class State:
    attempts: int = 0
    window: int = 5
    trigger: str = "on"
    mode: str = "normal"

    def line(self):
        return (f"mode={self.mode} attempts={self.attempts} limit=3 "
                f"trigger={self.trigger} window={self.window}")

    def block(self):
        fields = self.line().replace(" ", "\n")
        return f"magic=INKLAB-BOOTMGR-1\n{fields}\n".encode().ljust(512, b"\0")


DEFAULT = State(window=2, trigger="off")
SHORT = State(window=2)
SAFE = State(3, mode="safe")


@dataclass(frozen=True)
class Boot:
    initial: State
    key: str
    reason: str
    final: State


SCENARIOS = {
    "default_stock": [Boot(DEFAULT, "", "trigger_off", DEFAULT)],
    "trigger_timeout": [Boot(SHORT, "timeout", "trigger_timeout", SHORT)],
    "trigger_exp": [Boot(SHORT, "e", "trigger_exp", SHORT)],
    "trigger_stock": [Boot(SHORT, "s", "trigger_stock", SHORT)],
    "target_missing": [Boot(State(), "e", "target_invalid", State())],
    "target_invalid": [Boot(State(), "e", "target_invalid", State())],
    "target_bad_image": [Boot(State(), "e", "target_invalid", State())],
    "target_load_fail": [Boot(State(), "e", "target_load_failed", State(1))],
    "state_write_fail": [Boot(State(), "e", "state_write_failed", State())],
    "target_success": [Boot(State(2), "e", "trigger_exp", State())],
    "safe": [Boot(State(n), "e", "trigger_exp", State(n + 1)) for n in range(3)]
            + [Boot(State(3), "", "safe_mode", SAFE), Boot(SAFE, "", "safe_mode", SAFE)],
    "stock_bad_image": [Boot(DEFAULT, "", "trigger_off", DEFAULT)],
    "fatal_no_payload": [Boot(DEFAULT, "", "trigger_off", DEFAULT)],
}


def prepare(name, directory, kernels):
    bad_kernel = b"INKLAB-BAD-KERNEL " * 4096
    payloads = {
        "STOCK_KERNEL": (bad_kernel if name == "stock_bad_image"
                         else kernels["stock"].read_bytes()),
        "STOCK_INITRD": initrd(directory, "stock"),
        "TARGET_KERNEL": (bad_kernel if name == "target_bad_image"
                          else kernels["target"].read_bytes()),
        "TARGET_INITRD": initrd(directory, "target", fail=name == "safe"),
    }
    disk = directory / "disk.raw"
    with disk.open("wb") as image, (directory / "bootmgr.conf").open("w") as conf:
        image.truncate(DISK_SIZE)
        if name != "default_stock":
            image.write(SCENARIOS[name][0].initial.block())
        for (part, offset), end in zip(OFFSETS.items(), [*list(OFFSETS.values())[1:], DISK_SIZE]):
            data = payloads[part]
            if offset + len(data) > end:
                raise ValueError(f"{part} exceeds disk slot")
            conf.write(f"{part}_OFFSET={offset}\n{part}_SIZE={len(data)}\n"
                       f"{part}_SHA256={digest(data)}\n")
            if name == "fatal_no_payload" or (name == "target_missing" and part.startswith("TARGET")):
                continue
            image.seek(offset)
            if name == "target_invalid" and part == "TARGET_KERNEL":
                data = bytes([data[0] ^ 1]) + data[1:]
            image.write(data)
    ramdisk = directory / "manager.cpio.gz"
    ramdisk.write_bytes(initrd(directory, "manager", kexec_wrapper=name == "target_load_fail"))
    return disk, ramdisk


def run(kernel, ramdisk, disk, key, log, readonly=False):
    command = [
        "qemu-system-arm", "-machine", "virt,highmem=off", "-cpu", "cortex-a15",
        "-accel", "tcg", "-smp", "1", "-m", "1024M", "-display", "none",
        "-monitor", "none", "-nic", "none", "-no-reboot", "-serial", "stdio",
        "-drive", f"file={disk},format=raw,if=none,id=vd0,readonly={'on' if readonly else 'off'}",
        "-device", "virtio-blk-device,drive=vd0", "-kernel", kernel, "-initrd", ramdisk,
        "-append", "console=ttyAMA0 earlycon=pl011,0x09000000 rdinit=/init panic=1 loglevel=7",
    ]
    deadline = time.monotonic() + 45
    serial = bytearray()
    start = elapsed = None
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
                if start is None and b"BOOTMGR_TRIGGER_WAIT window=" in serial:
                    start = time.monotonic()
                    if key in ("e", "s"):
                        proc.stdin.write((key + "\n").encode())
                        proc.stdin.flush()
                if start is not None and elapsed is None and b"BOOTMGR_TRIGGER key=" in serial:
                    elapsed = time.monotonic() - start
            if proc.wait(timeout=max(0, deadline - time.monotonic())):
                raise ValueError(f"QEMU exited with {proc.returncode}")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    if key == "timeout" and (elapsed is None or elapsed < 1.5):
        raise ValueError(f"trigger wait too short or missing: {elapsed}")
    return serial.decode(errors="replace")


def expected(name, boot):
    state = boot.initial
    source = "default" if name == "default_stock" else "disk"
    yield f"Linux version {RELEASE}bootmgr "
    yield f"BOOTMGR_START kernel={RELEASE}bootmgr state_source={source} {state.line()}"
    if boot.key:
        yield f"BOOTMGR_TRIGGER_WAIT window={state.window}"
        yield f"BOOTMGR_TRIGGER key={boot.key}"
    if boot.reason == "safe_mode" and state.mode == "normal":
        yield f"BOOTMGR_STATE_SAVE {SAFE.line()}"
        yield "BOOTMGR_SAFE_MODE attempts=3 limit=3"
    if boot.key == "e":
        yield "BOOTMGR_DECISION select=target reason=trigger_exp"
        if boot.reason == "target_invalid":
            yield "BOOTMGR_TARGET_INVALID part=kernel"
        elif boot.reason == "state_write_failed":
            yield "BOOTMGR_STATE_FAILED reason=target_attempt"
        else:
            state = replace(state, attempts=state.attempts + 1)
            yield f"BOOTMGR_STATE_SAVE {state.line()}"
            if boot.reason == "target_load_failed":
                yield "BOOTMGR_KEXEC_LOAD role=target failed"
                yield "BOOTMGR_TARGET_LOAD_FAILED attempts=1"
        if boot.reason != "trigger_exp":
            yield f"BOOTMGR_FALLBACK select=stock reason={boot.reason}"
    role = "target" if boot.reason == "trigger_exp" else "stock"
    if role == "stock":
        yield f"BOOTMGR_DECISION select=stock reason={boot.reason}"
    if name == "fatal_no_payload":
        yield "BOOTMGR_STOCK_INVALID part=kernel"
        yield "BOOTMGR_FATAL no_bootable_payload"
    elif name == "stock_bad_image":
        yield "BOOTMGR_STOCK_INVALID part=kernel"
        yield "BOOTMGR_FATAL no_bootable_payload"
    else:
        yield f"BOOTMGR_KEXEC_LOAD role={role} ok"
        yield f"BOOTMGR_KEXEC_EXEC role={role}"
        yield f"Linux version {RELEASE}{role} "
        failing = role == "target" and name == "safe"
        if role == "target":
            yield f"BOOTMGR_TARGET_STATE stage=before {state.line()}"
            if not failing:
                yield f"BOOTMGR_TARGET_STATE stage=after {boot.final.line()}"
                yield "BOOTMGR_TARGET_SAVED"
        yield f"BOOTMGR_TARGET role={role} mark={'fail' if failing else 'ok'}"
        yield "BOOTMGR_TARGET_FAILED" if failing else "BOOTMGR_TARGET_DONE"
    yield "reboot: Power down"


def verify(name, boot, serial, disk):
    for fault in ("Kernel panic", "Oops:", "Internal error:", "BUG:", "Call trace:", "Call Trace:"):
        if fault in serial:
            raise ValueError(f"kernel fault: {fault}")
    # Match the complete sequence, including the absence of extra boots or writes.
    markers = []
    for line in serial.splitlines():
        if line.startswith("BOOTMGR_KEXEC_OUT "):
            continue
        if line.startswith("BOOTMGR_"):
            markers.append(line.split(" rc=", 1)[0])
        elif "Linux version " in line:
            markers.append("Linux version " + line.split("Linux version ")[1].split()[0] + " ")
        elif "reboot: Power down" in line:
            markers.append("reboot: Power down")
    wanted = list(expected(name, boot))
    for i in range(max(len(wanted), len(markers))):
        if wanted[i:i+1] != markers[i:i+1]:
            raise ValueError(f"expected {wanted[i:i+1]}, got {markers[i:i+1]}")
    with disk.open("rb") as image:
        block = image.read(512)
    final = bytes(512) if name == "default_stock" else boot.final.block()
    if block != final:
        raise ValueError(f"expected state {final.rstrip(bytes(1))!r}, got {block.rstrip(bytes(1))!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS)
    parser.add_argument("--keep", action="store_true", help="retain raw disks after successful tests")
    args = parser.parse_args()
    os.chdir(ROOT)
    kernels = verify_inputs()
    OUT.mkdir(parents=True, exist_ok=True)
    names = [args.scenario] if args.scenario else list(SCENARIOS)
    passed = 0
    artifacts = []
    for name in names:
        directory = OUT / name
        directory.mkdir(exist_ok=True)
        disk, ramdisk = prepare(name, directory, kernels)
        artifacts.extend([directory / "bootmgr.conf", ramdisk])
        for number, boot in enumerate(SCENARIOS[name], 1):
            label = f"safe-{number}" if name == "safe" else name
            log = OUT / label / "serial.log"
            log.parent.mkdir(exist_ok=True)
            try:
                serial = run(kernels["bootmgr"], ramdisk, disk, boot.key, log,
                             readonly=name == "state_write_fail")
                verify(name, boot, serial, disk)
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
                continue
        artifacts.append(disk)
    with (OUT / "SHA256SUMS").open("w") as sums:
        for path in artifacts:
            sums.write(f"{digest(path.read_bytes())}  {path.relative_to(OUT)}\n")
    print(f"{passed}/{len(names)} scenarios passed")
    return int(passed != len(names))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"bootmgr setup failed: {error}")
