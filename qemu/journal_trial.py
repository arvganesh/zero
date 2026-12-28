"""Rehearse an interrupted native book save on a disposable RAM shelf."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from . import journal, readiness


def run():
    import amaro
    amaro.OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as temp:
        root = Path(temp)
        reader = None
        for attempt, keys in enumerate((b"rnbnq", b"rbdq", b"rq")):
            boot = root / str(attempt)
            boot.mkdir()
            with journal.profile(root / "pairs") as state:
                args = amaro.reading_room(boot, amaro.LIVE_DTB, amaro.DEMO_SHELF[:1],
                                          ram_shelf=True, state=state)
                if any(opt in args for opt in ("-drive", "-blockdev", "-bios", "-sd")):
                    raise RuntimeError("Unexpected block storage in journal rehearsal")
                image = hashlib.sha256((boot / "reader.elf").read_bytes()).hexdigest()
                if reader and reader != image:
                    raise RuntimeError("Reader changed during journal rehearsal")
                reader = image
                trace = boot / "mmio.log"
                args += ["-display", "none", "-serial", "stdio", "-nic", "none",
                         "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,")]
                proc = subprocess.run(args, input=keys, timeout=20, capture_output=True, check=True)
                if readiness.trace_counts(trace)["mmc"]:
                    raise RuntimeError("Unexpected MMC activity while saving")
                lines = proc.stdout.splitlines(keepends=True)
                if b"PASS RAM shelf" not in proc.stdout or not proc.stdout.endswith(b"DONE micro\n"):
                    raise RuntimeError("Incomplete RAM reader boot")
                checkpoints = [line for line in lines if line.startswith(journal.MAGIC + b" ")]
                expected = (4, 2, 0)[attempt]
                if len(checkpoints) != expected:
                    raise RuntimeError(f"Unexpected checkpoint count on boot {attempt + 1}")
                if attempt:
                    gen = (3, 5)[attempt - 1]
                    marks, dark = (1, "false") if attempt == 1 else (0, "true")
                    if f"JOURNAL recovered book=1 generation={gen}\n".encode() not in lines:
                        raise RuntimeError("Guest selected wrong generation after restart")
                    for screen in ("Home", "Read"):
                        prefix = f"ROOM {screen} page=2 size=1 dark={dark} marks={marks} ".encode()
                        if not next((line for line in lines if line.startswith(b"ROOM "+screen.encode())), b"").startswith(prefix):
                            raise RuntimeError("Unexpected restored reading position or bookmarks")
                for i, line in enumerate(checkpoints):
                    if attempt == 0 and i == 3:
                        # Interrupt the replacement of slot 1 after copying the
                        # new location. The old CRC is still on the medium.
                        block = bytes.fromhex(line.split()[2].decode("ascii"))
                        if struct.unpack_from("<Q", block, 8)[0] != 4 or block[48:50] != b"\x03\0":
                            raise RuntimeError("Missing page three checkpoint")
                        slot = root / "pairs" / journal.block_name(journal.key_for(state.ids[0]), 1)
                        with slot.open("r+b") as stream:
                            if stream.write(block[:64]) != 64:
                                raise RuntimeError("Unexpected simulated interruption")
                    elif not state.consume(line):
                        raise RuntimeError("Checkpoint was not consumed")
        return dict(hardware_ready=False, simulation="passed", reader_sha256=reader, mmc_events=0,
                    cold_boots=3, interrupted_generation=4, prefix_bytes=64, recovered_generation=3,
                    recovered_page=2, recovered_bookmarks=1, final_generation=5)


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(json.dumps(run(), indent=2))
