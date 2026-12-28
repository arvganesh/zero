#!/bin/zsh
# Open the local USB simulation, or run its headless check with --check.
set -eu
cd "${0:A:h}"
export PATH="$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
binary="${ZERO_BELLATRIX_QEMU:-}"
if [[ -z "$binary" && -r target/ao5-lab/build-dir ]]; then
    binary="$(<target/ao5-lab/build-dir)/build/qemu-system-aarch64"
fi
if [[ -z "$binary" || ! -f "$binary" || ! -x "$binary" ]]; then
    print -u2 "Set ZERO_BELLATRIX_QEMU to your Bellatrix4 executable. See docs/usb-books.md."
    exit 1
fi
if [[ ! -r ../pw7-diagnostics/live/hardware.dtb ]]; then
    print -u2 "This simulator needs the saved AO5 hardware.dtb. See docs/usb-books.md."
    exit 1
fi
if [[ "${1:-}" == --check-cable ]]; then
    shift
    exec python3 -m qemu.cable_trial --qemu "$binary" "$@"
fi
if [[ "${1:-}" == --check ]]; then
    shift
    exec python3 -m qemu.usb_live --qemu "$binary" "$@"
fi
print "Use the Simulated USB menu to select a connection. Tap Import books on Home. Progress lasts until you close this window."
exec python3 -m qemu.usb_live --qemu "$binary" --window "$@"
