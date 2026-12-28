"""Build a private, timeout-enabled copy of the local Bellatrix4 simulator.

Requires the pre-populated QEMU 11.0.2 source tree used for the Zero trials.
No downloads, firmware files, in-place patch or installation.
"""
import argparse
import hashlib
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

BOARD = "hw/arm/mt8113-bellatrix4.c"
# Julep is also AO5. Only the monochrome Amaro loses this color mailbox.
MAILBOX = """    sysbus_mmio_map_overlap(SYS_BUS_DEVICE(&soc->hwtcon), 2,
                            MT8113_HWTCON_CFA_MAILBOX_ADDR, 1);"""
MONOCHROME = """    if (board->kind != BELLATRIX4_BOARD_AMARO) {
        sysbus_mmio_map_overlap(SYS_BUS_DEVICE(&soc->hwtcon), 2,
                                MT8113_HWTCON_CFA_MAILBOX_ADDR, 1);
    }"""
EXPECTED = {
    BOARD: "9fa218b31d84badb80f2c5658375c465dcc05329cf1f36e2aac9334ada319f3a",
    "hw/arm/mt8113.c": "eb90eddd228cfdf92eb9922cf2afe184f105a18122727cc0dea0caecceb27122",
    "hw/watchdog/watchdog.c": "bb5cb9d2b8b3a0554b0f0e163a97037546d0630d6f59d1a90765700bcc2da697",
    "system/runstate.c": "76a0eb53d9e34885fd0a28e5ee8bc6cdb0588891c006c30b51f2100da1b1501b",
    "configure": "0e1632d1dc6487bbd7662387791700b720d85af5ede95da212afda34dfd39887",
}
FLAGS = ("--enable-fdt=internal", "--target-list=aarch64-softmmu", "--disable-werror",
         "--disable-docs", "--disable-tools", "--disable-rust", "--disable-download",
         "--disable-guest-agent", "--disable-gtk", "--disable-sdl", "--disable-cocoa",
         "--disable-slirp", "--disable-debug-info")


def prepare(source, folder):
    source = Path(source).resolve(strict=True)
    dest = folder / "src"
    if folder.resolve().is_relative_to(source) or dest.exists():
        raise ValueError("Need a fresh build directory outside the input")
    for name, digest in EXPECTED.items():
        path = source / name
        if (not path.is_file() or path.resolve() != path or
                hashlib.sha256(path.read_bytes()).hexdigest() != digest):
            raise ValueError(f"Unexpected source revision for {name}")
    for path in source.rglob("*"):
        if path.is_symlink() and (path.readlink().is_absolute() or not path.resolve().is_relative_to(source)):
            raise ValueError("External symlink in simulator source")
    shutil.copytree(source, dest, symlinks=True)
    board = dest / BOARD
    data = board.read_text()
    for old, new in (
        (MAILBOX, MONOCHROME),
        ('#include "system/tcg.h"', '#include "system/tcg.h"\n#include "zero-watch.inc"'),
        ("    bellatrix4_load_firmware(bms, machine);",
         "    bellatrix4_load_firmware(bms, machine);\n    zero_watch_attach(machine);"),
    ):
        if data.count(old) != 1:
            raise ValueError("Unexpected Bellatrix4 source layout")
        data = data.replace(old, new)
    with board.with_name("zero-watch.inc").open("xb") as output:
        output.write(Path(__file__).with_name("zero-watch.inc").read_bytes())
    board.write_text(data)
    build = folder / "build"
    build.mkdir()
    return build


def build_model(source, *, prepare_model=prepare):
    root = Path("/private/tmp") if sys.platform == "darwin" else Path("/tmp")
    folder = Path(tempfile.mkdtemp(prefix="zero-watch-", dir=root))
    print(f"Isolated emulator build in {folder}", file=sys.stderr, flush=True)
    build = prepare_model(source, folder)
    env = dict(os.environ, PIP_NO_INDEX="1", PYTHONDONTWRITEBYTECODE="1")
    for command in (["../src/configure", *FLAGS], ["ninja", "-j6", "qemu-system-aarch64"]):
        subprocess.run(command, cwd=build, env=env, check=True, stdout=sys.stderr)
    return build / "qemu-system-aarch64"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="Trusted, populated Bellatrix4 QEMU tree")
    print(build_model(parser.parse_args().source))
