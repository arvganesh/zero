"""Show Kindle MTP labels from macOS's local USB registry. No device requests."""
import argparse
from datetime import datetime
import re
import subprocess
import sys
import time


def _interfaces(registry):
    # Only allow known public names. A custom USB string can contain personal data.
    models = ("Kindle", "Kindle Paperwhite", "Kindle Paperwhite Signature Edition",
              "Kindle Scribe", "Kindle Colorsoft", "Kindle Colorsoft Signature Edition")
    for block in registry.split("+-o ")[1:]:
        fields = dict(re.findall(
            r'^\s*"(idVendor|idProduct|USB Product Name|kUSBString)" = (.+)$', block, re.M))
        if fields.get("idVendor") != "0x1949" or fields.get("idProduct") != "0x9981":
            continue
        model = next((m for m in models if fields.get("USB Product Name") == f'"{m}"'),
                     "Amazon USB device")
        transport = "MTP" if fields.get("kUSBString") == '"MTP"' else "unconfirmed interface"
        # An interface can vanish and return between polls with a new
        # registry ID. Keep it in memory only. Never log the raw registry.
        entry = re.search(r"\bid (0x[0-9a-fA-F]+)\b", block.partition("\n")[0])
        yield f"{model} · 1949:9981 · {transport}", entry[1] if entry else ""


def describe(registry):
    return [label for label, _ in _interfaces(registry)]


def read_registry():
    command = ["/usr/sbin/ioreg", "-r", "-c", "IOUSBHostInterface",
               "-l", "-d", "1", "-x", "-w", "0"]
    result = subprocess.run(command, capture_output=True, check=True, timeout=5)
    return result.stdout.decode("utf-8", errors="replace")


def watch():
    previous = object()
    initial = previous
    while True:
        try:
            current = sorted(_interfaces(read_registry()))
        except (OSError, subprocess.SubprocessError):
            current = None
        if current != previous:
            if current is None:
                message = "Registry unavailable · connection unknown"
            elif not current:
                message = "No matching 1949:9981 interface"
            else:
                labels = [row[0] for row in current]
                message = ", ".join(labels)
                if previous is not initial and previous and labels == [row[0] for row in previous]:
                    message += " · registry entry changed"
            print(datetime.now().isoformat(timespec="milliseconds"), message, flush=True)
        previous = current
        time.sleep(0.5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true", help="Timestamp interface changes until Ctrl-C")
    args = parser.parse_args()
    if sys.platform != "darwin":
        sys.exit("This status check requires macOS.")
    try:
        if args.watch:
            return watch()
        rows = describe(read_registry())
    except KeyboardInterrupt:
        return
    except (OSError, subprocess.SubprocessError):
        sys.exit("macOS USB registry unavailable.")
    if not rows:
        sys.exit("No matching 1949:9981 interface visible. Other Kindle IDs are outside this check.")
    for row in rows:
        print(row)
    print("Check Device Info on the reader for its generation and firmware.")


if __name__ == "__main__":
    main()
