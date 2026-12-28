#!/usr/bin/env python3
"""Rebuild guests, boot QEMU, verify cross-guest results, summarize repeated runs."""
import argparse
import csv
import json
import datetime
import re
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
import statistics
import subprocess
import zlib

os.chdir(Path(__file__).resolve().parent)
TARGET = Path("target")
URL = "https://dl-cdn.alpinelinux.org/alpine/v3.22/releases/aarch64/netboot/vmlinuz-virt"
SHA = "ebf299aa6829b15166008db24b076ac0a8b3e778c72ed66be488742aaf05d741"

# ── versioned QEMU profiles ──────────────────────────────────────────────
@dataclass(frozen=True)
class Profile:
    name: str
    machine: str       # e.g. "virt-10.0"
    cpu: str           # e.g. "cortex-a53"
    memory: str        # e.g. "512M"
    version: int = 1

    def qemu_args(self):
        return ["-machine", self.machine, "-cpu", self.cpu, "-m", self.memory]

    def label(self):
        return f"{self.cpu} · 1 core · TCG · {self.memory}"

PROFILES = {
    "a72-128":  Profile("a72-128",  "virt",  "cortex-a72", "128M"),
    "a53-512":  Profile("a53-512",  "virt",  "cortex-a53", "512M", version=1),
}
DEFAULT_PROFILE = "a72-128"


def ramdisk(binary):
    out = bytearray()
    for ino, name, mode, data, major, minor in [
        (1, "dev", 0o40755, b"", 0, 0),
        (2, "dev/console", 0o20600, b"", 5, 1),
        (3, "init", 0o100755, binary, 0, 0),
        (4, ".inklab-guest", 0o100400, b"", 0, 0),
        (5, "TRAILER!!!", 0, b"", 0, 0),
    ]:
        fields = [ino, mode, 0, 0, 1, 0, len(data), 0, 0, major, minor, len(name)+1, 0]
        out.extend(("070701" + "".join(f"{x:08x}" for x in fields) + name + "\0").encode())
        out.extend(bytes(-len(out) % 4))
        out.extend(data)
        out.extend(bytes(-len(out) % 4))
    out.extend(bytes(-len(out) % 512))
    return out


def build(name, profile):
    linux = name in ("linux","futex")
    binary_name = "linux" if linux else "micro"
    triple = "aarch64-unknown-" + ("linux-musl" if linux else "none")
    subprocess.run(["cargo", "build", "--locked", "--release", "--bin", binary_name, "--target", triple], check=True)
    binary = TARGET / triple / "release" / binary_name
    args = ["qemu-system-aarch64", "-accel", "tcg",
            "-smp", "1", "-nographic", "-nic", "none", "-monitor", "none", "-no-reboot"]
    args[1:1] = profile.qemu_args()
    if name == "micro":
        return args + ["-kernel", str(binary)]
    path = TARGET / "vmlinuz"
    if not path.exists():
        subprocess.run(["curl", "-fsSL", "--retry", "2", URL, "-o", str(path)], check=True)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA:
        raise SystemExit("Alpine kernel checksum changed. Verify the new upstream build before updating SHA.")
    image = zlib.decompress(data[data.index(b"\x1f\x8b\x08"):], 31)
    if image[56:60] != b"ARMd":
        raise SystemExit("Invalid ARM64 kernel")
    (TARGET / "Image").write_bytes(image)
    (TARGET / "init.cpio").write_bytes(ramdisk(binary.read_bytes()))
    return args + ["-kernel", "target/Image", "-initrd", "target/init.cpio",
                   "-append", "console=ttyAMA0 quiet panic=1 rdinit=/init" + (" -- futex" if name=="futex" else "")]


def boot(name, args):
    try:
        raw = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90, check=True).stdout
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
        print((error.stdout or b"").decode(errors="replace")[-3000:])
        raise
    output = raw.decode(errors="replace")
    if f"DONE {name}" not in output or (name == "micro" and "PASS EL0" not in output):
        raise RuntimeError(f"{name} guest failed\n{output[-1500:]}")
    return output


def parse(output, *, width=1264, height=1680, legacy_transport=False):
    def extract(line):
        d = dict(x.split("=", 1) for x in line.split()[1:])
        return {k: int(v) if k not in ("op", "digest", "mode", "trace") else v for k,v in d.items()}
    cases = [extract(l) for l in output.splitlines() if l.startswith("RESULT ")]
    probes = [extract(l) for l in output.splitlines() if l.startswith("PROBE ")]
    if len(probes) != 5 or {p['op'] for p in probes} != {'ping','gray_render','mono_render','gray_sample','mono_sample'}:
        raise ValueError("Probe results missing")
    keys = {(r['trace'],r['bpp'],r['slots'],r['mode']) for r in cases}
    expected = {('mixed',8,3,m) for m in ('demand','ahead','adaptive')}
    expected.update((t,1,7,m) for t in ('mixed','forward','reverse','jump','burst')
                    for m in ('demand','ahead','adaptive','directional','smart'))
    expected.update(('mixed',1,s,m) for s in (3,5,7,11,21) for m in ('adaptive','symmetric'))
    if keys != expected or len(keys) != len(cases):
        raise ValueError(f"Unexpected result matrix {keys ^ expected}")
    for r in cases:
        if not (r["turns"] == 240 and 0 <= r["hits"] <= 240 and
                r["turns"]-r["hits"]+r["predicted"] == r["renders"] and
                r["used"]+r["pending"]+r["wasted"] == r["predicted"] and
                r["bytes"] == width*height*r["bpp"]*r["slots"]//8 and
                r["p50_ns"] <= r["p95_ns"] <= r["p99_ns"] and
                ("synthetic_ns" not in r if legacy_transport else r.get("synthetic_ns", -1) >= 0) and
                re.fullmatch("[a-f0-9]{16}", r["digest"])):
            raise ValueError(f"Bad result {r}")
    return cases, probes


def summary(rows, fields):
    groups = {}
    for r in rows:
        groups.setdefault(tuple(r[k] for k in fields), []).append(r)
    for key, group in groups.items():
        stats = dict(zip(fields,key))
        for k, v in group[0].items():
            if k in fields or k == "boot": continue
            if isinstance(v,int):
                values = [s[k] for s in group]
                stats[k] = statistics.median(values)
                if k.endswith("_ns"):
                    stats[k+"_min"] = min(values)
                    stats[k+"_max"] = max(values)
            else:
                stats[k] = v
        yield stats


def write_csv(path, rows):
    with path.open("w",newline="") as f:
        w = csv.DictWriter(f,fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)


def machine_info():
    """Return QEMU virt machine capabilities: GIC, timer, max CPUs."""
    try:
        out = subprocess.check_output(
            ["qemu-system-aarch64", "-machine", "virt,?"],
            stderr=subprocess.STDOUT, text=True, timeout=10
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return {}
    info = {}
    for line in out.splitlines():
        if "gic-version" in line:
            m = re.search(r"gic-version=(\S+)", line)
            if m:
                info["gic"] = m.group(1)
    # CNTFRQ_EL0 default from QEMU virt (62.5 MHz)
    info["cntfrq"] = 62_500_000
    return info


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("guest", choices=["linux","micro","both","futex","all"], default="both", nargs="?")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--profile", choices=list(PROFILES), default=DEFAULT_PROFILE,
                        help=f"QEMU machine profile (default: {DEFAULT_PROFILE})")
    parser.add_argument("--out", type=Path, default=TARGET / "results")
    opts = parser.parse_args()
    if not 1 <= opts.runs <= 100:
        parser.error("runs must be in 1..100")
    profile = PROFILES[opts.profile]
    guests = {"all": ["micro", "linux", "futex"], "both": ["micro", "linux"]}.get(opts.guest, [opts.guest])
    commands = {g: build(g, profile) for g in guests}
    data = {"boots": opts.runs, "profile": {"name": profile.name, "version": profile.version},
            "cpu": profile.label(),
            "date": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "qemu": subprocess.check_output(["qemu-system-aarch64", "--version"], text=True).splitlines()[0],
            "rust": subprocess.check_output(["rustc", "--version"], text=True).strip(),
            "machine": machine_info(),
            "jump_seed": 73, "warmup": 16, "source": {}}
    for path in sorted([*Path('src').rglob('*.rs'), *Path('src').rglob('*.S'), Path('kernel.ld'),Path('Cargo.lock'), Path('Cargo.toml'),Path('run.py'),Path('.cargo/config.toml')]):
        data['source'][str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    folder=opts.out
    folder.mkdir(parents=True,exist_ok=True)
    results, probes = [], []
    signatures = {"mixed":"65d9b56886c293e1"}
    for i in range(opts.runs):
        start=i%len(guests)
        for guest in guests[start:]+guests[:start]:
            print(f"Boot {i+1}/{opts.runs} · {guest}", flush=True)
            output=boot(guest,commands[guest])
            (folder / f'{guest}-{i+1}.txt').write_text(output)
            cases, tests=parse(output)
            for r in cases:
                if signatures.setdefault(r['trace'],r['digest']) != r['digest']:
                    raise ValueError(f"Display digest mismatch {r}")
            for collection,rows in [(results,cases),(probes,tests)]:
                collection.extend(dict(boot=i+1,guest=guest,**r) for r in rows)
    data["cases"]=list(summary(results,["guest","trace","bpp","slots","mode"]))
    data["probes"]=list(summary(probes,["guest","op"]))
    write_csv(folder/"cases.csv",results)
    write_csv(folder/"probes.csv",probes)
    (folder/"summary.json").write_text(json.dumps(data,indent=2)+"\n")
    print(f"{len(results)*240:,} timed turns · all digests match · {folder}/summary.json")
    print("Mixed trace · medians across boots (µs)")
    print("Guest   bits slots policy         hits   renders   accept   service    p50      p95  mean work")
    for r in data["cases"]:
        if r["trace"]=="mixed":
            print("{guest:7} {bpp:>4} {slots:>5} {mode:13} {hits:>4} {renders:>9}".format(**r),
                  " ".join(f"{r[k]/1000:8.1f}" for k in ["accept_ns","service_ns","p50_ns","p95_ns","mean_work_ns"]))


if __name__ == "__main__":
    main()
