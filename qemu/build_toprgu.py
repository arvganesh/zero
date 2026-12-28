"""Build a separate 4 MiB Bellatrix4 with a single-stage virtual watchdog."""
import argparse
import hashlib
from pathlib import Path

from . import build_capacity, build_save, build_watch

SOC = "hw/arm/mt8113.c"
HEADER = "include/hw/arm/mt8113.h"
EXPECTED = "3afce8ec61a2a9dc176080b0679b6032f488b1a340207c7738f3c858b79138e4"


def prepare(source, folder):
    build = build_capacity.prepare(source, folder)
    root = build.parent / "src"
    soc, header = root / SOC, root / HEADER
    for path, digest in ((soc, build_watch.EXPECTED[SOC]), (header, EXPECTED)):
        if path.resolve() != path.absolute() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Unexpected TOPRGU source")
    field = "    uint32_t toprgu_regs[0x1000 / sizeof(uint32_t)];"
    header.write_text(build_save._replace(header.read_text(), field, field + """
    QEMUTimer zero_rgu_timer;
    bool zero_rgu_fired;
    uint32_t zero_rgu_left_ms;
    uint64_t zero_rgu_period, zero_rgu_due, zero_rgu_resets, zero_rgu_expired;"""))
    data = soc.read_text()
    for old, addition in (
        ("static uint64_t mt8113_toprgu_read(", '#include "zero-toprgu.inc"\n\n'),
        ("    return s->toprgu_regs[offset / sizeof(uint32_t)];",
         '    zero_rgu_record(s, "read", offset, s->toprgu_regs[offset / sizeof(uint32_t)]);\n'),
        ("    s->toprgu_regs[offset / sizeof(uint32_t)] = value;",
         "    if (!zero_rgu_write(s, offset, value)) {\n        return;\n    }\n"),
        ('    DEFINE_PROP_UINT32("num-cpus", MT8113State, num_cpus, MT8113_NUM_CPUS),',
         '    DEFINE_PROP_UINT32("zero-inherited-ms", MT8113State, zero_rgu_left_ms, 0),\n'),
        ('    object_property_add_uint64_ptr(obj, "usb-hid-reports",', '    zero_rgu_init(s);\n'),
    ):
        data = build_save._replace(data, old, addition + old)
    mode = "        (value & 0xff000000) != MT8113_WDT_MODE_KEY) {"
    data = build_save._replace(data, mode, mode + '\n        zero_rgu_record(s, "rejected", offset, value);')
    clear = "    mt8113_reset(DEVICE(opaque));"
    data = build_save._replace(data, clear, clear + "\n    zero_rgu_reset(MT8113(opaque));")
    with soc.with_name("zero-toprgu.inc").open("xb") as out:
        out.write(Path(__file__).with_name("zero-toprgu.inc").read_bytes())
    soc.write_text(data)
    return build


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    print(build_watch.build_model(parser.parse_args().source, prepare_model=prepare))
