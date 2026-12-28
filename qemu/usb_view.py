"""Local macOS display bridge for the diskless USB reader."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import socket
from pathlib import Path
import select
import struct
import subprocess

from . import pmic_trial, ram_map, usb_books, usb_live

# The guest treats this as a background event even with the cover open.
# The ordinary viewer keyboard is restricted to 1 through 126.
CONNECTOR_CHANGED = b"\x80"


def input_event(line, qmp, uart):
    """Parse the small Cocoa event vocabulary. Only the fixed guest receives it."""
    if line in (b"", b"close\n"):
        return False
    words = line.split()
    if len(line) > 64 or not line.endswith(b"\n") or not words:
        raise ValueError("Invalid window event")
    name, *args = words
    if any(not value.isdigit() for value in args):
        raise ValueError("Invalid window coordinates")
    values = list(map(int, args))
    if name == b"key" and len(values)==1 and 1 <= values[0] <= 126:
        if values[0] == ord("q"):
            return False
        uart.sendall(bytes(values))
        return True
    if (name, len(args)) not in ((b"tap", 2), (b"drag", 4)) or any(
            n >= (1696 if i%2 else 1272) for i,n in enumerate(values)):
        raise ValueError("Invalid window event or bounds")
    x,y = values[:2]
    if name == b"tap":
        usb_live.tap(qmp, x, y)
    else:
        end_x, end_y = values[2:]
        for px, py, down in ((x,y,True), (end_x,end_y,True), (end_x,end_y,False)):
            qmp("input-send-event", events=[
                {"type": "abs", "data": {"axis": "x", "value": px*32767//1272}},
                {"type": "abs", "data": {"axis": "y", "value": py*32767//1696}},
                {"type": "btn", "data": {"button": "left", "down": down}}])
    return True


def frame(folder, qmp, output):
    path = folder / "screen.png"
    qmp("screendump", filename=str(path.absolute()), format="png")
    png = path.read_bytes()
    if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) > 12 << 20:
        raise RuntimeError("Unexpected virtual panel format")
    pending = memoryview(struct.pack(">I", len(png)) + png)
    while pending:
        n = output.write(pending)
        if not n:
            raise BrokenPipeError
        pending = pending[n:]
    output.flush()


def detector(qmp):
    parent = "/machine/unattached"
    paths = [parent + "/" + obj["name"] for obj in qmp("qom-list", path=parent)
             if obj["type"] == "child<max20342>"]
    if len(paths) != 1 or qmp("qom-get", path=paths[0], property="address") != 0x35:
        raise RuntimeError("Expected the single virtual MAX20342 at address 0x35")
    return paths[0]


class Connector:
    """Map fixed menu choices to the virtual PMIC input and attachment descriptor."""
    MODES = {b"cable 0\n": 0, b"cable 1\n": 1, b"cable 3\n": 3, b"cable 4\n": 4}

    def __init__(self, host, wire, qmp, uart):
        self.host = host
        self.wire = wire
        self.uart = uart
        self.device = pmic_trial.primary(qmp)
        self.detector = detector(qmp)
        self.mode = None
        self.generation = 0
        self.change(b"cable 3\n")

    def command(self, text):
        self.host.sendall((text + "\n").encode())
        if self.wire.readline(128) != b"OK\n":
            raise RuntimeError("Simulator connector update failed")

    def change(self, line):
        if line not in self.MODES:
            raise ValueError("Invalid simulated cable selection")
        mode = self.MODES[line]
        if self.mode == mode:
            return
        # Invalidate the previous descriptor before changing power. Never
        # reuse a generation that a delayed request could still be checking.
        self.command("writel 0x42011000 0")
        if self.generation == 255:
            raise RuntimeError("Restart the simulated reader to reset the connector generation")
        self.generation += 1
        self.command(f"set_irq_in {self.device} vbus 0 {int(mode in (1, 3))}")
        self.command(f"set_irq_in {self.detector} vbus 0 {int(mode == 3)}")
        # Menu key 3 means a data host. The model supplies an SDP (2).
        code = 2 if mode == 3 else mode
        word = 0x5a430000 | self.generation << 8 | code
        self.command(f"writel 0x42011000 {word:#x}")
        if self.mode is not None:
            # Publish the complete descriptor before requesting a standby
            # refresh. The guest reads the PMIC independently of the menu.
            self.uart.sendall(CONNECTOR_CHANGED)
        self.mode = mode


def session(folder, args, data, candidate, viewer, *, local=False):
    """Keep screen input live while the private sender waits for acknowledgements."""
    def interact(qmp, link, uart, console, verify_clear):
        with ThreadPoolExecutor(max_workers=1) as sender:
            cable = Connector(host, wire, qmp, uart) if local else None
            show(qmp, link, uart, console, verify_clear, sender, cable)

    def show(qmp, link, uart, console, verify_clear, sender, cable):
        transfer = None
        pending = False
        closing = False
        while True:
            # Block during idle reading. Refresh only after a guest screen event.
            if closing:
                return
            try:
                frame(folder, qmp, viewer.stdin)
            except BrokenPipeError:
                return
            while True:
                readable, _, _ = select.select([console] if closing else [console, viewer.stdout],
                                                [], [], 80 if closing else None)
                if not readable:
                    raise TimeoutError("Simulator did not finish the pending transfer")
                if console in readable:
                    status = console.readline(512)
                    if not status or status.startswith(b"DONE"):
                        return
                    if status.startswith(b"USB receiving "):
                        if transfer is not None:
                            raise RuntimeError("Guest requested another mutable bank")
                        try:
                            frame(folder, qmp, viewer.stdin)
                        except BrokenPipeError:
                            closing = True
                        send = usb_books.transfer if local else usb_books.deliver
                        transfer = sender.submit(send, link, candidate, append=True)
                        pending = True
                    elif status.startswith(b"USB added "):
                        if transfer is None or transfer.result(timeout=8) != len(candidate) // usb_books.CHUNK:
                            raise RuntimeError("Unconfirmed simulated USB transfer")
                        pending = False
                        path = folder / "accepted.bin"
                        qmp("pmemsave", val=ram_map.APPEND_START, size=len(candidate),
                            filename=str(path.absolute()))
                        if path.read_bytes()!=candidate:
                            raise RuntimeError("Added books differ from the selected library")
                    elif status.startswith(b"USB transfer failed "):
                        pending = False
                        verify_clear(ram_map.APPEND_START, usb_books.ram_shelf.CAPACITY)
                    elif status.startswith((b"ROOM ", b"POWER ", b"ERROR ")):
                        break
                if viewer.stdout in readable:
                    line = viewer.stdout.readline(65)
                    if cable and line.startswith(b"cable "):
                        cable.change(line)
                    elif not input_event(line, qmp, uart):
                        if not pending:
                            return
                        closing = True

    if local:
        host, guest = socket.socketpair()
        host.settimeout(5)
        with host, guest, host.makefile("rb") as wire:
            usb_books.observe(folder, args, data, on_home=interact, interactive=True, connector=guest)
    else:
        usb_books.observe(folder, args, data, on_home=interact, interactive=True)


def compile_viewer(folder):
    viewer = folder / "Zero"
    subprocess.run(["clang", "-fobjc-arc", "-framework", "Cocoa",
                    Path(__file__).with_name("usb_window.m"), "-o", viewer], check=True)
    return viewer


def launch(folder, qemu, books, additions):
    import amaro
    if not books and not additions:
        books, additions = amaro.DEMO_SHELF[:1], amaro.DEMO_SHELF[1:]
    if not books or not additions:
        raise ValueError("Choose original books and at least one --add title")
    args, candidate, _ = usb_books.prepare(folder, qemu, [*books, *additions], power=True, cable=True)
    data = usb_live.prefix(candidate, len(books))
    binary = compile_viewer(folder)
    with subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          bufsize=0) as viewer:
        try:
            session(folder, args, data, candidate, viewer, local=True)
        finally:
            with contextlib.suppress(BrokenPipeError):
                viewer.stdin.close()
            try:
                viewer.wait(timeout=3)
            except subprocess.TimeoutExpired:
                viewer.kill()
                viewer.wait()
