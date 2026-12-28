#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
if [[ ! -s target/gpl-virt/demo.cpio.gz || ! -s target/gpl-virt/out/arch/arm/boot/zImage ]]; then
    echo "Build the QEMU guest first using linux/virt/README.md."
    exit 1
fi
echo "Click a book or press 1–3. Use ← → to turn pages, Esc for Library, S to sleep, Q to power off."
echo "The default idle timeout is two minutes. Tap or press an arrow to wake and turn the page."
exec python3 linux/virt/demo.py "$@"
