"""Build the ephemeral ARM64 KOReader service. Only QEMU runs guest binaries."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import time
import zlib

import run

CACHE = Path("target/ko")
SRC = Path("qemu/ko")
RELEASE = ("https://github.com/koreader/koreader/releases/download/v2026.07.1/"
           "koreader-linux-arm64-v2026.07.1.tar.xz")
DIGEST = "68b399a99a88bf3f036f5e8b67d043215a28e11d375cf0823900aef7b1523a0b"
INITRD = 0x68000000
LIMIT = 200 << 20
# ReaderUI initializes every available plugin on each book open. Keep the
# everyday offline tools and leave the full upstream set opt-in.
EPUB_PLUGINS = {"gestures", "profiles", "statistics", "vocabbuilder", "readtimer", "autoturn"}


def verified(path, url, digest):
    """Populate the download cache only after checking a pinned digest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file():
        with tempfile.NamedTemporaryFile(dir=path.parent) as f:
            subprocess.run(["curl", "-fsSL", "--proto", "=https", "--retry", "2",
                            url, "-o", f.name], check=True)
            data = f.read()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"Unexpected checksum for {url}")
            path.write_bytes(data)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected checksum for {path}")
    return data


def build_port(folder):
    host = subprocess.check_output(["rustc", "-vV"], text=True).split("host: ")[1].splitlines()[0]
    sysroot = Path(subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip())
    linker = sysroot / "lib/rustlib" / host / "bin/rust-lld"
    subprocess.run(["clang", "--target=aarch64-linux-gnu", "-ffreestanding", "-O2",
                    "-fPIC", "-c", SRC/"mail.c", "-o", folder/"mail.o"], check=True)
    subprocess.run([linker, "-flavor", "gnu", "-shared", folder/"mail.o",
                    "-o", folder/"mail.so"], check=True)


def runtime_files():
    """Read archive members directly. No packages are installed on the Mac."""
    for key, spec in json.loads((SRC/"debian.json").read_text()).items():
        deb = CACHE / (key + ".deb")
        verified(deb, "https://deb.debian.org/debian/" + spec["Filename"], spec["SHA256"])
        payload = subprocess.check_output(["tar", "xOf", deb, "data.tar.xz"],
                                          env=dict(os.environ, LC_ALL="C"))
        with tarfile.open(fileobj=io.BytesIO(payload)) as package:
            for item in package:
                if not item.isfile():
                    continue
                name = Path(item.name).name
                if item.name == "./bin/busybox":
                    dest = "bin/busybox"
                elif (name.startswith("lib") or name.startswith("ld-linux-")) and ".so." in name:
                    if name.endswith(".py"):
                        continue
                    dest = "lib/" + ("libstdc++.so.6" if name.startswith("libstdc++") else name)
                else:
                    continue
                yield dest, package.extractfile(item).read(), 0o100755

    data = verified(CACHE/"koreader.tar.xz", RELEASE, DIGEST)
    with tarfile.open(fileobj=io.BytesIO(data)) as package:
        for item in package:
            if item.isfile() and item.name.startswith("lib/koreader/"):
                dest = "app/" + item.name.removeprefix("lib/koreader/")
                yield dest, package.extractfile(item).read(), 0o100755 if item.mode & 0o111 else 0o100644


def dictionary_files(ifo):
    """Stage only StarDict components, with fixed guest names."""
    if ifo.suffix.lower() != ".ifo" or not ifo.is_file():
        raise ValueError("Choose a StarDict .ifo file")
    files = {".ifo": ifo}
    for ext in (".idx", ".idx.gz", ".dict", ".dict.dz", ".syn"):
        path = ifo.with_suffix(ext)
        if path.is_file():
            files[ext] = path
    if not ({".idx", ".idx.gz"} & files.keys() and {".dict", ".dict.dz"} & files.keys()):
        raise ValueError("The StarDict index and dictionary must be beside the .ifo file")
    return files


def archive(books, folder, state=None, dictionary=None, all_plugins=False):
    out = bytearray()
    seen = set()

    def put(path, data=b"", mode=0o40755, dev=(0, 0)):
        if path in seen:
            return
        if "/" in path:
            put(path.rsplit("/", 1)[0])
        seen.add(path)
        name = path.encode() + b"\0"
        fields = [len(seen), mode, 0, 0, 1, 0, len(data), 0, 0, *dev, len(name), 0]
        out.extend(("070701" + "".join(f"{x:08x}" for x in fields)).encode() + name)
        out.extend(bytes(-len(out) % 4))
        out.extend(data)
        out.extend(bytes(-len(out) % 4))

    for directory in "dev proc sys tmp root mnt lib etc usr/bin run var/tmp".split():
        put(directory)
    put("dev/console", b"", 0o20600, (5, 1))
    put("bin/sh", b"busybox", 0o120777)
    put("epoch", str(int(time.time())).encode(), 0o100444)
    put("init", (SRC/"init").read_bytes(), 0o100755)
    put("lib/mail.so", (folder/"mail.so").read_bytes(), 0o100755)
    put("app/theme.lua", (SRC/"theme.lua").read_bytes(), 0o100644)
    put("app/focus.lua", (SRC/"focus.lua").read_bytes(), 0o100644)
    put("zero-focus", str(state.focus if state else 0).encode(), 0o100444)
    put("app/zero.lua", (SRC/"zero.lua").read_bytes(), 0o100644)
    put("app/inklab.lua", (SRC/"inklab.lua").read_bytes(), 0o100644)
    put("app/inklab_chapter.lua", Path("runtime/chapter.lua").read_bytes(), 0o100644)
    for entry in runtime_files():
        if not all_plugins and entry[0].startswith("app/plugins/"):
            if entry[0].split("/")[2].split(".")[0] not in EPUB_PLUGINS:
                continue
        put(*entry)
    if dictionary:
        for ext, path in dictionary_files(dictionary).items():
            if path.stat().st_size + len(out) >= LIMIT:
                raise ValueError("Dictionary exceeds available service memory")
            put("dict/local" + ext, path.read_bytes(), 0o100644)
    for index, book in enumerate(books, 1):
        if book.stat().st_size + len(out) >= LIMIT:
            raise ValueError("Books and KOReader must fit the 200 MiB service image")
        if state and (data := state.notebook(index - 1)):
            put(f"books/{index}.zero.json", data, 0o100600)
        put(f"books/{index}.epub", book.read_bytes(), 0o100644)
    put("TRAILER!!!", mode=0)
    out.extend(bytes(-len(out) % 512))
    if len(out) > LIMIT:
        raise ValueError("Service image too large")
    (folder/"init.cpio").write_bytes(out)
    return len(out)


def guest(books, folder, state=None, dictionary=None, all_plugins=False, *, paired=False):
    build_port(folder)
    kernel = verified(Path("target/vmlinuz"), run.URL, run.SHA)
    image = zlib.decompress(kernel[kernel.index(b"\x1f\x8b\x08"):], 31)
    if image[56:60] != b"ARMd" or len(image) >= 64 << 20:
        raise ValueError("Expected a Linux ARM64 image below 64 MiB")
    (folder/"Image").write_bytes(image)
    size = archive(books, folder, state, dictionary, all_plugins)
    loads = []
    if not paired:
        dt = (SRC/"linux.dts").read_text().replace("end = <0 0x68000000>", f"end = <0 {INITRD+size:#x}>")
        subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", folder/"linux.dtb"],
                       input=dt, text=True, check=True)
        for name, addr in [("Image", 0x60000000), ("linux.dtb", 0x64000000), ("init.cpio", INITRD)]:
            path = str((folder / name).absolute()).replace(",", ",,")
            loads += ["-device", f"loader,file={path},addr={addr:#x},force-raw=on"]
    if state:
        from qemu import insights
        loads += insights.loader(state, folder)
    return loads
