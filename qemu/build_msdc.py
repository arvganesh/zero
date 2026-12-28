"""Add read-only p8 DMA observations to an isolated TOPRGU simulator."""
import argparse
import hashlib
from pathlib import Path

from . import build_save, build_toprgu, build_watch

CONTROLLER = "hw/sd/mtk-msdc.c"
HEADER = "include/hw/sd/mtk-msdc.h"
EXPECTED = {
    CONTROLLER: "b338cf8950ce672c86966d34e25fff8439eca8f61c90ffa61ac321e325b25fdd",
    HEADER: "a848c4b70f4b9ac0ebc4c41e797342948ca4ed833457db232b4003b1ce7d8d48",
    "hw/sd/sd.c": "c78ff5c4fe74c14fe7fc15fbeafc2074efc6534cca66a9094ae056140416fa24",
}


def _instrument(build):
    root = build.parent / "src"
    for item, digest in EXPECTED.items():
        path = root / item
        if path.resolve() != path.absolute() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Unexpected MSDC model")
    header, controller = root / HEADER, root / CONTROLLER
    add = build_save._replace
    field = "    uint32_t transfer_remaining;"
    header.write_text(add(header.read_text(), field, field + "\n    uint64_t zero_p8_offset;"))
    code = controller.read_text()
    anchor = "static bool mtk_msdc_dma_buffer("
    code = add(code, anchor, '#include "zero-msdc.inc"\n\n' + anchor)
    anchor = "        s->transfer_remaining = block_size * blocks;"
    code = add(code, anchor, anchor + "\n        zero_p8_begin(s, request.cmd, request.arg);")
    anchor = "    s->transfer_remaining -= length;"
    code = add(code, anchor, "    zero_p8_check(s, address, length, buffer);\n" + anchor)
    with controller.with_name("zero-msdc.inc").open("xb") as out:
        out.write(Path(__file__).with_name("zero-msdc.inc").read_bytes())
    controller.write_text(code)
    return build


def prepare(source, folder):
    return _instrument(build_toprgu.prepare(source, folder))


def legacy(source, folder):
    build = prepare(source, folder)
    board = build.parent / "src" / build_watch.BOARD
    board.write_text(build_save._replace(board.read_text(), build_watch.MONOCHROME, build_watch.MAILBOX))
    return build


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--legacy", action="store_true", help="Keep the overlapping mailbox for comparison")
    mode.add_argument("--plain", action="store_true", help="Correct the RAM map without extra DMA tracing")
    args = parser.parse_args()
    model = legacy if args.legacy else build_toprgu.prepare if args.plain else prepare
    print(build_watch.build_model(args.source, prepare_model=model))
