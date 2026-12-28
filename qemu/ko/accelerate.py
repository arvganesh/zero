"""Optional Apple Silicon HVF service paired with the ARM32 AO5 simulator."""
import json
import mmap
import os
import platform
import shutil
import subprocess
import sys
import time


def prepare(folder):
    """Use the same Linux image, archive and mailbox as the dual-TCG build."""
    if (os.getenv("ZERO_ACCEL", "auto") == "off" or sys.platform != "darwin"
            or platform.machine() != "arm64" or not shutil.which("fdtput")
            or not (qemu := shutil.which("qemu-system-aarch64"))):
        return None
    # AO5 uses the low 160 MiB. The companion owns the upper 864 MiB
    # except the 4 MiB window at file offset 256 MiB (guest 0x46000000).
    # Keep the sparse file private to this one launch.
    ram = folder / "ram"
    with ram.open("xb") as output:
        output.truncate(1 << 30)
    path = str(ram.absolute()).replace(",", ",,")
    tree = folder / "virt.dtb"
    companion = [qemu, "-machine", "virt,gic-version=3,memory-backend=memory",
                 "-accel", "hvf", "-cpu", "host", "-nodefaults", "-nic", "none",
                 "-display", "none", "-no-reboot", "-m", "864M", "-object",
                 f"memory-backend-file,id=memory,size=864M,offset=160M,mem-path={path},share=on"]
    try:
        subprocess.run([*companion, "-machine", "dumpdtb="+str(tree).replace(",", ",,")],
                       check=True, stderr=subprocess.PIPE, timeout=5)
        reserved = "/reserved-memory"
        node = reserved + "/zero@46000000"
        for args in (["-cp", tree, node], [tree, reserved, "ranges"],
                     ["-t", "i", tree, reserved, "#address-cells", "2"],
                     ["-t", "i", tree, reserved, "#size-cells", "2"],
                     ["-t", "x", tree, node, "reg", "0", "46000000", "0", "400000"],
                     [tree, node, "no-map"]):
            subprocess.run(["fdtput", *args], check=True)
    except (OSError, subprocess.SubprocessError) as error:
        print("Using software emulation for KOReader:", error, file=sys.stderr)
        return None
    companion += ["-kernel", str(folder/"Image"), "-initrd", str(folder/"init.cpio"),
                  "-dtb", str(tree), "-append", "rdinit=/init panic=-1 console=ttyAMA0",
                  "-serial", "file:"+str(folder/"service.log").replace(",", ",,")]
    return [sys.executable, __file__, str(ram), *companion, "-qmp", "stdio", "--"], [
        "-object", f"memory-backend-file,id=memory,size=1G,mem-path={path},share=on",
        "-machine", "memory-backend=memory"]


def watch(parent, service, mailbox):
    # The UI uses a separate process. Freeze the Linux virtual clock too,
    # so its document timers cannot run in standby. Word 50 acknowledges
    # the actual QMP stop/continue, not just the request in word 49.
    def command(name):
        service.stdin.write(json.dumps({"execute": name}).encode() + b"\n")
        service.stdin.flush()
        for line in service.stdout:
            response = json.loads(line)
            if "return" in response:
                return
            if "error" in response:
                raise RuntimeError(response["error"])
        raise BrokenPipeError

    command("qmp_capabilities")
    paused = False
    while os.getppid() == parent and service.poll() is None:
        sleep = mailbox[49 * 4] == 1
        if sleep != paused:
            command("stop" if sleep else "cont")
            paused = sleep
            mailbox[50 * 4] = int(sleep)
        time.sleep(.05)


def launch():
    # Exec keeps Cocoa, stdio, the UART, signals and the VM pid unchanged.
    # A small watcher owns the companion, even when the UI receives SIGKILL.
    split = sys.argv.index("--")
    parent = os.getpid()
    if os.fork():
        os.execvp(sys.argv[split+1], sys.argv[split+1:])
    os.closerange(3, 65536)
    with open(os.devnull, "r+b") as null:
        for fd in (0, 1):
            os.dup2(null.fileno(), fd)
    with (open(sys.argv[1], "r+b") as ram,
          mmap.mmap(ram.fileno(), 4096, offset=256 << 20) as mailbox,
          subprocess.Popen(sys.argv[2:split], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as service):
        try:
            watch(parent, service, mailbox)
        except BrokenPipeError:
            pass
        finally:
            if service.poll() is None:
                service.terminate()
                try:
                    service.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    service.kill()


if __name__ == "__main__":
    launch()
