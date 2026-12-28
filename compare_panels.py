#!/usr/bin/env python3
"""Compare selected whole source files in two Linux tar.gz archives, oldest first."""
import argparse
import gzip
import hashlib
import json
import re
import sys
import tarfile
import zlib
from pathlib import Path


# Report the five reference profiles separately from the broader MediaTek tree.
# A changed board file alone does not establish a change in display behavior.
SCOPE = re.compile(
    r"(?:(?!\.\./)[^/]+/)*?(?:"
    r"(?P<board>arch/arm/boot/dts/mediatek/"
    r"(?:aud811[03]p2-d2|mt8110-bellatrix-7|(?:mt8113-)?sangria)\.dts)"
    r"|(?P<other_tree>arch/arm/boot/dts/mediatek/[\w.-]+\.dtsi?)"
    r"|(?P<config>arch/arm/configs/"
    r"(?:chianti(?:_p2)?|malbec(?:8113)?|mt8110-bellatrix|mt8113-bellatrix-v4|sangria)_defconfig)"
    r"|(?P<light>drivers/video/backlight/fp996x_bl\.c)"
    r"|(?P<controller>drivers/misc/mediatek/hwtcon(?:_v2)?/(?:hal/)?hwtcon_\w+\.[ch]"
    r"|include/(?:uapi/)?linux/hwtcon_ioctl_cmd\.h)"  # mxcfb.h is a symlink.
    r"|(?P<input>drivers/input/touchscreen/(?:wacom_i2c"
    r"|(?:cyttsp5/cyttsp5|pt5/pt)_(?:core|devtree|mt_common|mta|mtb|platform|i2c)"
    r"|focaltech/focaltech_(?:core|common|config|gesture|i2c)"
    r"|ili211x/ilitek_drv_(?:common|extern|main|mtk))\.[ch]))"
)


def inventory(path):
    files = {}
    options = {"stream": True} if sys.version_info >= (3, 13) else {}
    with gzip.open(path, "rb") as data, tarfile.open(fileobj=data, mode="r|", **options) as archive:
        for member in archive:
            match = SCOPE.fullmatch(member.name)
            if not match:
                continue
            group = match.lastgroup
            name = match[group]  # Ignore the distribution's enclosing folder.
            if name in files:
                raise ValueError(f"{path}: duplicate source path {name}")
            if not member.isfile():
                raise ValueError(f"{path}: nonregular source {name}")
            digest = hashlib.sha256()
            with archive.extractfile(member) as source:
                for block in iter(lambda: source.read(65536), b""):
                    digest.update(block)
            files[name] = (group, digest.hexdigest())
        while data.read(65536):  # Read through the gzip checksum.
            pass
    if not files:
        raise ValueError(f"{path}: no matching hardware sources")
    return files


def compare(previous, current):
    old, new = inventory(previous), inventory(current)
    counts = {group: dict(added=0, removed=0, changed=0, identical=0)
              for group in SCOPE.groupindex}
    files = {}
    for name in sorted(old.keys() | new.keys()):
        group, before = old.get(name, (None, None))
        group, after = new.get(name, (group, None))
        status = ("added" if before is None else "removed" if after is None
                  else "identical" if before == after else "changed")
        counts[group][status] += 1
        files[name] = dict(group=group, status=status, previous_sha256=before, current_sha256=after)
    return dict(previous=previous.name, current=current.name, counts=counts, files=files)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("previous", type=Path)
    cli.add_argument("current", type=Path)
    args = cli.parse_args()
    try:
        print(json.dumps(compare(args.previous, args.current), indent=2))
    except (OSError, EOFError, ValueError, tarfile.TarError, zlib.error) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        sys.exit(1)
