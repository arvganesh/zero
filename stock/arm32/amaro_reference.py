"""Byte identity of the archived 5.20.3 components used in the stock VM.

These reference values describe distributed files only. No physical disk
fingerprints are recorded. Matching bytes cannot establish a device version.
"""
import hashlib

from . import layout

INPUTS = {
    "boot.img": (10658807, "65a5ab26c326351bd2039260140b83e313d29bc049fecb5a0eef839d36626db3"),
    "u-boot.bin": (717523, "f2d450b063078e81d318a79047a02e93997341f44eb81c07d9ed4435697c5bac"),
    "bl2.img": (183296, "93382de2ec337262c759e492348bb52982bfbea58511999d8bc2487a4cd98c64"),
    "tee.img": (630803, "fbe4bf6d1a6125f097c62fb0ce66568db742a5227db92b76caef31fe5f364b9d"),
    "rootfs.img": (1342177280, "beb85f83bada02cdc27fe3326bb3e837b67648c5d844b161c0f8ae365f156c53"),
}


class Components:
    """Accept the monotonic non-overlapping ranges checked by critical_content.Scan."""

    def __init__(self):
        self.parts = {}
        for number, name in ((1, "boot.img"), (8, "rootfs.img")):
            start, end, _ = layout.CAPTURE[number-1]
            size, expected = INPUTS[name]
            capacity = (end-start)*layout.SECTOR
            if not 0 < size <= capacity or (number == 8 and size != capacity):
                raise ValueError("Unexpected Amaro component bounds")
            self.parts[name] = (start*layout.SECTOR, size, expected, hashlib.sha256())
        self.seen = dict.fromkeys(self.parts, 0)

    def feed(self, offset, data):
        for name, (start, size, _, digest) in self.parts.items():
            left = max(0, start-offset)
            right = min(len(data), start+size-offset)
            if right > left:
                digest.update(memoryview(data)[left:right])
                self.seen[name] += right-left

    def status(self, name):
        _, size, expected, digest = self.parts[name]
        if not self.seen[name]:
            return "missing"
        if self.seen[name] != size:
            return "partial"
        return "matched" if digest.hexdigest() == expected else "different"

    def report(self):
        return dict(reference="5.20.3", p1_prefix=self.status("boot.img"),
                    p1_prefix_bytes=INPUTS["boot.img"][0], p8=self.status("rootfs.img"),
                    firmware_version_verified=False, hardware_ready=False)
