"""Add six host-selectable sensor inputs to a private Bellatrix4 test build."""
import argparse
import hashlib
from pathlib import Path

from . import build_save, build_watch

CHIP = "hw/i2c/bd71828.c"
EXPECTED = "20ac0c7b793c818eef36a9ddc19f6f7b490136a4def02b10cc06bbcba9b432ab"


def prepare(source, folder):
    build = build_save.prepare(source, folder)
    chip = build.parent / "src" / CHIP
    if (not chip.is_file() or chip.resolve() != chip.absolute()
            or hashlib.sha256(chip.read_bytes()).hexdigest() != EXPECTED):
        raise ValueError("Unexpected power model source")
    entry = "static void bd71828_init(Object *obj)"
    hook = '    object_property_add_bool(obj, "power-button",'
    text = build_save._replace(chip.read_text(), entry, '#include "zero-power.inc"\n\n' + entry)
    text = build_save._replace(text, hook, '''    object_property_add(obj, "zero-sample", "uint32", zero_power_get,
                        zero_power_set, NULL, NULL);
''' + hook)
    with chip.with_name("zero-power.inc").open("xb") as out:
        out.write(Path(__file__).with_name("zero-power.inc").read_bytes())
    chip.write_text(text)
    return build


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    print(build_watch.build_model(parser.parse_args().source, prepare_model=prepare))
