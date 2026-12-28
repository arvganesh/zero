"""Build an isolated Bellatrix4 with two in-memory 4 MiB Amaro boot areas.

Only the checked emulator source and project extensions are inputs. No
captured storage, boot firmware or physical devices participate in this build.
"""
import argparse
import hashlib
from pathlib import Path

from . import build_power, build_save, build_watch

SD = "hw/sd/sd.c"
EXPECTED = "c78ff5c4fe74c14fe7fc15fbeafc2074efc6534cca66a9094ae056140416fa24"
ORIGINAL = "(board->kind == BELLATRIX4_BOARD_AMARO ? 8 : 4) * MiB"


def prepare(source, folder):
    build = build_power.prepare(source, folder)
    root = build.parent / "src"
    controller = root / SD
    if (not controller.is_file() or controller.resolve() != controller.absolute()
            or hashlib.sha256(controller.read_bytes()).hexdigest() != EXPECTED):
        raise ValueError("Unexpected simulated eMMC source")
    board = root / build_watch.BOARD
    if board.resolve() != board.absolute():
        raise ValueError("Unexpected board source")
    code = board.read_text()
    if code.count('qdev_prop_set_bit(card, "boot-partitions-in-memory", true);') != 1:
        raise ValueError("Expected separate RAM boot areas")
    # The reviewed source uses 4 MiB for every other board already.
    board.write_text(build_save._replace(code, ORIGINAL, "4 * MiB"))
    return build


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    print(build_watch.build_model(parser.parse_args().source, prepare_model=prepare))
