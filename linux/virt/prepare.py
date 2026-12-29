"""Prepare a private tree from the pinned GPL archive and captured config."""
import gzip
import hashlib
from pathlib import Path
import platform
import re
import subprocess
import sys
import tarfile

HERE = Path(__file__).resolve().parent
WORK = HERE.parents[1] / "target/gpl-virt"
# Verified 2026-12-28 from
# target/source-bundles/Kindle_src_5.20.3.0.1_4996000002.tar.gz
# (outer SHA-256 412de40452461773ca029c96df1e27618d8e2706066c2702181b8d0fcab94da1),
# member gplrelease/linux-5.15.tar.gz (218,292,118 bytes).
SOURCE_SHA = "46bfb8b1ceae10bbb4749403eb70b529caa04f192cf1745b76b94c6dfca2478b"
CONFIG_SHA = "f38dbf183d6e1641d746127fbc50ae5e06a19b4c5012b9afe6c4f0a9da76bf1c"


def change(path, old, new):
    data = path.read_text()
    if old not in data:
        raise ValueError(f"missing {old} in {path}")
    path.write_text(data.replace(old, new))


def darwin(src, archive):
    # Apple has no host elf.h. Adapt the GPL UAPI types for Kbuild host tools.
    shim = src.parent / "shim"
    shim.mkdir(exist_ok=True)
    (shim / "malloc.h").write_text("#include <stdlib.h>\n")
    (shim / "asm").symlink_to("../src/include/uapi/asm-generic")
    elf = (src / "include/uapi/linux/elf.h").read_text()
    elf = elf.replace("<linux/types.h>", "<stdint.h>").replace(
        "<linux/elf-em.h>", '"../src/include/uapi/linux/elf-em.h"')
    elf = re.sub(r"__([us])(16|32|64)\b", lambda m:
                 ("u" if m[1] == "u" else "") + "int" + m[2] + "_t", elf)
    (shim / "elf.h").write_text(elf.replace("ELF_ST_", "HOST_ELF_ST_") +
                                (HERE / "darwin-elf.inc").read_text())
    change(src / "usr/gen_initramfs.sh", '${TMPDIR:-/tmp}/cpiolist.', '../tmp/cpiolist.')
    change(src / "drivers/media/platform/mtk-vcu/Makefile",
           "-Wno-maybe-uninitialized", "-Wno-uninitialized")
    # APFS normally aliases target and match names. Restore the enabled
    # uppercase variants under unique names, leaving lowercase matches intact.
    names = {"net/netfilter/xt_HL.c", "net/netfilter/xt_TCPMSS.c",
             "include/uapi/linux/netfilter/xt_TCPMSS.h",
             "include/uapi/linux/netfilter_ipv4/ipt_TTL.h",
             "include/uapi/linux/netfilter_ipv6/ip6t_HL.h"}
    with tarfile.open(archive, "r|gz") as stream:
        for entry in stream:
            if entry.name in names:
                data = stream.extractfile(entry).read().decode()
                for name in names:
                    base = Path(name).name
                    data = data.replace("/" + base, "/target_" + base)
                p = src / entry.name
                p.with_name("target_" + p.name).write_text(data)
    for obj in ("xt_HL.o", "xt_TCPMSS.o"):
        change(src / "net/netfilter/Makefile", " " + obj, " target_" + obj)


def virt_poweroff(src):
    # The vendor tree omits the PSCI poweroff callback. Register it on QEMU only.
    psci = src / "drivers/firmware/psci/psci.c"
    change(psci, "#if 0\nstatic void psci_sys_poweroff",
           "#ifdef CONFIG_ARCH_VIRT\nstatic void psci_sys_poweroff")
    change(psci, "register_restart_handler(&psci_sys_reset_nb);",
           'register_restart_handler(&psci_sys_reset_nb);\n'
           '#ifdef CONFIG_ARCH_VIRT\n'
           '\tif (of_machine_is_compatible("linux,dummy-virt"))\n'
           '\t\tpm_power_off = psci_sys_poweroff;\n#endif')


def prepare(archive, config, work=WORK):
    with archive.open("rb") as f:
        sha = hashlib.sha256()
        for chunk in iter(lambda: f.read(1 << 20), b""):
            sha.update(chunk)
    if sha.hexdigest() != SOURCE_SHA:
        raise ValueError("expected the inner 5.15.41 GPL archive")
    data = gzip.decompress(config.read_bytes())
    if hashlib.sha256(data).hexdigest() != CONFIG_SHA:
        raise ValueError("unexpected stock config")
    src = work / "src"
    src.mkdir(parents=True)  # Never overwrite a previous or shared source tree.
    (work / "captured.config").write_bytes(data)
    subprocess.run(["tar", "-xzf", archive, "-C", src], check=True)
    virt_poweroff(src)
    # Vendor codecs depend on V4L2 and SoC registers absent on virt.
    change(src / "drivers/media/platform/Makefile",
           "obj-y                                   += mtk-",
           "obj-$(CONFIG_ARCH_MEDIATEK)             += mtk-")
    if platform.system() == "Darwin":
        darwin(src, archive)
    (work / "source.sha256").write_text(SOURCE_SHA + "\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: prepare.py linux-5.15.tar.gz config.gz")
    prepare(Path(sys.argv[1]), Path(sys.argv[2]))
