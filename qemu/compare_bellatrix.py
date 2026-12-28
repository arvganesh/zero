"""Cross-check InkLab on two virtual boards. No stock firmware or physical disk."""
import argparse
import json
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import book_image, boot_fit


def launcher(path, *, high=False):
    # Bellatrix4 supplies EL3 -> ARM32 SVC. Its QEMU loader expects an
    # in-memory device tree node at the emulator's firmware entry. Our four
    # instructions provide test arguments and branch to the separately loaded
    # ELF. No vendor firmware, installer, or persistent boot image is involved.
    source = b"""/dts-v1/;
    / { images { kernel {
        load = <0x44e00000>;
        data = [
            00 00 a0 e3   // mov r0, #0
            00 10 a0 e3   // mov r1, #0
            11 23 a0 e3   // mov r2, #0x44000000
            04 f0 1f e5   // ldr pc, [pc, #-4]
            00 80 00 40   // InkLab entry
        ];
    }; }; };
    """
    if high:
        source = source.replace(b"00 80 00 40", b"00 80 00 46")
    subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", path], input=source, check=True)


def compare(vm, uart, folder, hashes, *, mdp):
    def command(name, **args):
        print(json.dumps(dict(execute=name, arguments=args)), file=vm.stdin, flush=True)
        while True:
            reply = json.loads(vm.stdout.readline())
            if "error" in reply:
                raise RuntimeError(reply["error"])
            if "return" in reply:
                return reply["return"]

    def expect(line):
        actual = console.readline().decode().strip()
        if actual != line:
            raise RuntimeError(f"Expected {line!r}, got {actual!r}")

    def rgb(path):
        header, dims, depth, pixels = path.read_bytes().split(b"\n", 3)
        if (header, dims, depth) != (b"P6", b"1272 1696", b"255") or len(pixels) != 1272*1696*3:
            raise ValueError("Invalid screen capture")
        return pixels

    if "QMP" not in json.loads(vm.stdout.readline()):
        raise RuntimeError("No QMP greeting")
    command("qmp_capabilities")
    with uart.makefile("rb") as console:
        expect("PASS EL0 translation checks")
        expect("PASS ARM32 SVC LPAE AO5 FDT GICv3 timer IRQ")
        expect("PASS AO5 timer=13000000 panel=1272x1696")
        expect("PASS FocalTech 5452 I2C2 DMA IRQ")
        expect(f"MSDC sectors={book_image.SECTORS}")
        expect(f"PASS eMMC FAT32 pages={len(hashes)}")
        print("Bellatrix4 reached user mode and opened the generated book volume.")
        matched = 0
        for page, digest in enumerate(hashes, 1):
            if page > 1:
                uart.sendall(b"n")
            expect(f"PAGE {page} bpp=8 hash={digest:x}")
            reference = rgb(folder / f"page-{page}-{8 if page == 1 else 1}.ppm")
            frame = folder / "frame"
            command("pmemsave", val=0x40800000, size=1272*1696, filename=str(frame))
            if frame.read_bytes() != reference[::3] or min(reference) == max(reference):
                raise RuntimeError(f"Frame mismatch on page {page}")
            screen = folder / "actual.ppm"
            deadline = time.monotonic() + .5
            while True:
                command("screendump", filename=str(screen))
                actual = rgb(screen)
                if actual == reference:
                    matched += 1
                    status = "match"
                    break
                if time.monotonic() >= deadline:
                    status = "white" if actual == b"\xff" * len(actual) else "mismatch"
                    break
                time.sleep(.05)
            print(f"Page {page} signature and RAM match, screen {status}", flush=True)
        counters = {}
        for key in ("mdp-writebacks", "mdp-writeback-failures", "pipeline-triggers",
                    "waveform-triggers", "scanout-captures", "scanout-refreshes", "scanout-read-failures"):
            counters[key] = command("qom-get", path="/machine/soc/hwtcon", property=key)
            print(key, counters[key])
        command("quit")
        if vm.wait(timeout=4) != 0:
            raise RuntimeError("QEMU failed to shut down")
        if matched != len(hashes):
            raise SystemExit(f"Display comparison failed. {matched}/{len(hashes)} screens matched.")
        if mdp and (counters["mdp-writebacks"] != len(hashes) or counters["mdp-writeback-failures"]
                    or counters["scanout-read-failures"] or counters["scanout-refreshes"] < len(hashes)):
            raise RuntimeError("Incomplete MDP display transfer")
        print(f"PASS {matched}/{len(hashes)} full screen comparisons")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True, help="Katadelos qemu-system-aarch64")
    parser.add_argument("--dtb", type=Path, default=amaro.LIVE_DTB)
    parser.add_argument("--direct", action="store_true", help="reproduce the original direct framebuffer comparison")
    parser.add_argument("--board", choices=("amaro", "sangria"), default="amaro",
                        help="emulator profile only, both tests supply the AO5 device tree")
    opts = parser.parse_args()
    amaro.OUT.mkdir(parents=True, exist_ok=True)
    reference = amaro.build(True, dtb=opts.dtb, book=True, rom=True)
    image = amaro.OUT / "book-arm32.elf"
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        folder = Path(tmp)
        disk = folder / "sample.raw"
        hashes = book_image.create(disk, fit=boot_fit.pack(image, opts.dtb))
        if len(hashes) != 8:
            raise ValueError("Expected the eight-page reference sample")
        amaro.smoke(reference + book_image.drive(disk), hashes=hashes, folder=folder, dtb=opts.dtb)
        if not opts.direct:
            image = folder / "mdp.elf"
            image.write_bytes(amaro.compile_micro("bellatrix-mdp"))
        print(f"Bellatrix4 profile={opts.board}, DTB=AO5, MDP={not opts.direct}", flush=True)
        bios = folder / "test.dtb"
        launcher(bios)
        tree = str(opts.dtb).replace(",", ",,")
        # Only the first board uses the ROM. The second gets a data-only card.
        card = folder / "data.raw"
        if book_image.create(card) != hashes:
            raise RuntimeError("Sample changed between runs")

        def timeout(*_):
            raise TimeoutError("Bellatrix4 test timed out")

        uart, guest = socket.socketpair()
        with uart, guest:
            args = [opts.qemu, "-M", f"mt8113-bellatrix4,board={opts.board},device-profile=production",
                    "-m", "1G", "-accel", "tcg", "-display", "none", "-nic", "none",
                    "-nodefaults", "-no-reboot", "-bios", bios, "-device", f"loader,file={image}",
                    "-device", f"loader,file={tree},addr=0x44000000,force-raw=on",
                    "-chardev", f"socket,id=uart,fd={guest.fileno()}", "-serial", "chardev:uart",
                    "-qmp", "stdio", *book_image.drive(card)]
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  pass_fds=(guest.fileno(),), text=True) as vm:
                guest.close()
                previous = signal.signal(signal.SIGALRM, timeout)
                signal.alarm(30)
                try:
                    compare(vm, uart, folder, hashes, mdp=not opts.direct)
                finally:
                    signal.alarm(0)
                    signal.signal(signal.SIGALRM, previous)
                    if vm.poll() is None:
                        vm.kill()


if __name__ == "__main__":
    main()
