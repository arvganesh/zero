"""Add the existing private progress device to the isolated Bellatrix4 model."""
import argparse
from pathlib import Path

from . import build_watch

SOURCE = Path(__file__).with_name("hw") / "arm" / "amaro.c"


def _replace(source, old, new):
    if source.count(old) != 1:
        raise ValueError("Unexpected simulation source layout")
    return source.replace(old, new)


def _device(code):
    start, end = "#define TYPE_AMARO_JOURNAL ", "static void amaro_setup("
    if code.count(start) != 1 or code.count(end) != 1 or code.index(start) >= code.index(end):
        raise ValueError("Missing simulator journal controller")
    code = code[code.index(start):code.index(end)]
    code = _replace(code, "amaro_journal_class_init(ObjectClass *klass, void *data)",
                    "amaro_journal_class_init(ObjectClass *klass, const void *data)")
    code = _replace(code, "    uint64_t cut_write, fail_write;",
                    "    uint64_t cut_write, fail_write, resets;")
    # Retire the register window before stock executes. Keep the completed
    # transaction counts readable in QOM for the entire stock observation.
    code = _replace(code, "    s->reads = s->writes = s->flushes = 0;", """    if (++s->resets > 1) {
        memory_region_set_enabled(&s->mmio, false);
    }""")
    code = _replace(code, "    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->mmio);", """    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->mmio);
    object_property_add_uint64_ptr(obj, "resets", &s->resets, OBJ_PROP_FLAG_READ);
    object_property_add_bool(obj, "available", journal_available, NULL);""")
    key = "static void amaro_journal_init(Object *obj)"
    code = _replace(code, key, """static bool journal_available(Object *obj, Error **errp)
{
    return AMARO_JOURNAL(obj)->mmio.enabled;
}

""" + key)
    return "/* SPDX-License-Identifier: GPL-2.0-or-later */\n" + code


def prepare(source, folder):
    build = build_watch.prepare(source, folder)
    board = build.parent / "src" / build_watch.BOARD
    code = _replace(board.read_text(), '#include "zero-watch.inc"',
                    '#include "zero-watch.inc"\n#include "zero-journal.inc"')
    code = _replace(code, "    zero_watch_attach(machine);",
                    "    zero_watch_attach(machine);\n    zero_journal_attach(machine);")
    with board.with_name("amaro-journal.inc").open("x") as out:
        out.write(_device(SOURCE.read_text()))
    with board.with_name("zero-journal.inc").open("xb") as out:
        out.write(Path(__file__).with_name("zero-journal.inc").read_bytes())
    board.write_text(code)
    return build


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    print(build_watch.build_model(parser.parse_args().source, prepare_model=prepare))
