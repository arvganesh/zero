"""Connect Zero's two private light words to the simulated display and profile."""
from contextlib import contextmanager
import mmap
import struct
import sys
import threading

from . import light_profile

OFFSET = 0x400100
HIGH = 0x6400100


def preferences(directory):
    """Keep reading available when a light preference is damaged or inaccessible."""
    try:
        return directory, light_profile.load(directory)
    except (ValueError, OSError) as error:
        print(f"Using temporary front-light settings ({error})", file=sys.stderr)
        return None, light_profile.DEFAULT


def attach(args, word, *, high=False):
    if not light_profile.valid(word):
        raise ValueError("Invalid initial front-light settings")
    offset = HIGH if high else OFFSET
    args.extend(["-global", f"amaro-hwtcon.frontlight-offset={offset:#x}"])
    # The cold ROM verifies empty workspace before supplying the high word.
    if not high:
        address = 0x40000000 + offset + 4
        args.extend(["-device", f"loader,addr={address:#x},data={word:#x},data-len=4"])


@contextmanager
def watch(path, directory, initial, *, high=False, interval=.25):
    """Observe completed changes, including the last one before a normal quit."""
    if directory is None or path is None:
        yield
        return
    if not light_profile.valid(initial) or interval <= 0:
        raise ValueError("Invalid front-light monitor settings")
    offset = (HIGH if high else OFFSET) + 4
    base = offset - offset % mmap.ALLOCATIONGRANULARITY
    done = threading.Event()
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), offset + 4 - base,
                                            access=mmap.ACCESS_READ, offset=base) as page:
        def update():
            previous = initial
            while True:
                closing = done.wait(interval)
                word, = struct.unpack_from("<I", page, offset - base)
                if word != previous and light_profile.valid(word):
                    try:
                        light_profile.save(directory, word)
                    except (ValueError, OSError) as error:
                        print(f"Unable to save front-light settings ({error})", file=sys.stderr)
                        return
                    previous = word
                if closing:
                    return

        worker = threading.Thread(target=update, daemon=True)
        worker.start()
        try:
            yield
        finally:
            done.set()
            worker.join()
