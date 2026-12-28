"""Test non-identity display DMA and wrong-profile stops on diskless amaro32."""
import json
from pathlib import Path
import subprocess
import tempfile

from qemu import cross_display, fault_trial, native_image, persistence, ram_shelf, readiness

IMG, WB, RD, START, SCAN = 0x1400df08, 0x1400df04, 0x1400df00, 0x1400d028, 0x14006000


def check_planes(trace, count, *, translated, failed=False):
    """Verify addresses on the wire, independently of the Rust and C definitions."""
    source, first = (0x88000000, 0x90000000) if translated else (0x41000000, 0x44d00000)
    second = first + 2 * cross_display.SIZE
    frame = [(IMG, source), (WB, first), (RD, first), (START, 0x21), (START, 0x20)]
    if not failed:
        frame += [(WB, second), (RD, second), (START, 0x31), (START, 0x30), (SCAN, 7)]
    writes = cross_display.register_writes(trace, (IMG, WB, RD, START, SCAN))
    if count <= 0 or writes != frame * count:
        raise RuntimeError("Unexpected work planes or scan sequence")


def _play(args, trace):
    if any(opt in args for opt in ("-drive", "-blockdev", "-sd")):
        raise ValueError("Expected diskless reader")
    vm = subprocess.run([*args, "-display", "none", "-nic", "none", "-serial", "stdio",
                         "-trace", f"enable=memory_region_ops_*,file={str(trace).replace(',', ',,')}"],
                        input=b"rnq", capture_output=True, timeout=15, check=True)
    if readiness.trace_counts(trace)["mmc"]:
        raise RuntimeError("Unexpected card controller activity")
    return vm.stdout


def _mismatches(folder, dtb, reference, translated_image):
    import amaro

    folder.mkdir()
    results = {}
    with persistence.profile(folder / "profile") as state:
        args = amaro.reading_room(folder, dtb, amaro.DEMO_SHELF[:1],
                                  state=state, ram_shelf=True, translated=True)
        image = folder / "reader.elf"
        if image.read_bytes() != translated_image.read_bytes():
            raise RuntimeError("Translated ELF changed before negative control")
        log = folder / "positive.log"
        serial = _play(args, log)
        fault_trial._progress(serial, b"", state)
        check_planes(log.read_bytes(), 3, translated=True)
        # Keep the original page-one shelf. A stray checkpoint would overwrite page two.
        selector = args.index(ram_shelf.TRANSLATED)
        wrong_model = args[:selector-1] + args[selector+1:]
        wrong_image = args.copy()
        wrong_image[args.index(ram_shelf._loader(image)[1])] = ram_shelf._loader(reference)[1]
        for name, command, translated in (("iova_on_direct", wrong_model, True),
                                          ("direct_on_iova", wrong_image, False)):
            log = folder / (name + ".log")
            output = _play(command, log)
            check_planes(log.read_bytes(), 1, translated=translated, failed=True)
            for line in output.splitlines(keepends=True):
                state.consume(line)
            if (output.splitlines() != serial.splitlines()[:4] + [b"ERROR display unconfirmed"]
                    or state.get(state.ids[0], None) != [2, 1, 1, 0]):
                raise RuntimeError(f"Unexpected progress after rejected display DMA on {name}")
            results[name] = dict(saved_page=2, checkpoints=0, scans=0)
    return results


def run(dtb):
    import amaro

    amaro.OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        root = Path(tmp).absolute()
        direct, mapped = root / "direct", root / "translated"
        frames, hashes = [], []
        for folder, translated in ((direct, False), (mapped, True)):
            folder.mkdir()
            args = amaro.reading_room(folder, dtb, amaro.DEMO_SHELF, ram_shelf=True,
                                      translated=translated)
            image = native_image.audit_file(folder / "reader.elf", ram_shelf=True,
                                             translated=translated)
            hashes.append(image["sha256"])
            if translated and any((direct / name).read_bytes() != (mapped / name).read_bytes()
                                  for name in ("tree.dtb", "shelf.bin")):
                raise RuntimeError("Display comparison needs identical input snapshots")
            screens, _ = cross_display.observe(args, folder, mdp=False, translated=translated)
            check_planes((folder / "reference.log").read_bytes(), len(screens), translated=translated)
            frames.append(screens)
        if hashes[0] == hashes[1] or frames[0] != frames[1] or len(frames[0]) != len(cross_display.STEPS):
            raise RuntimeError("Expected distinct readers and identical frames")
        rejected = _mismatches(root / "saved", dtb, direct / "reader.elf", mapped / "reader.elf")
        return dict(simulation="passed", hardware_ready=False, reader_sha256=hashes[0],
                    translated_sha256=hashes[1], matched_frames=len(frames[0]), mmc_events=0,
                    source=0x88000000, work=[0x90000000, 0x9041d600], mismatches=rejected)


if __name__ == "__main__":
    import amaro
    print(json.dumps(run(amaro.LIVE_DTB), indent=2))
