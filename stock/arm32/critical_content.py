"""Screen PW7 partitions for uniform fills and the archived Amaro reference pair.

This is independent of checksums. Other content can still be corrupt, stale
or unrelated to the device. No payload or file reference is retained.
"""
from dataclasses import dataclass

from . import amaro_reference, layout


@dataclass
class _Region:
    start: int
    end: int
    seen: int = 0
    zero: bool = True
    ff: bool = True

    def feed(self, offset, data):
        # Clamp to the intersection and use count's bounds to avoid slicing
        # the caller's buffer, including when one read crosses a boundary.
        first = max(self.start - offset, 0)
        stop = min(self.end - offset, len(data))
        if first >= stop:
            return
        size = stop - first
        self.seen += size
        self.zero = self.zero and data[first] == 0 and data.count(0, first, stop) == size
        self.ff = self.ff and data[first] == 255 and data.count(255, first, stop) == size

    def status(self):
        if not self.seen:
            return "missing"
        if self.seen != self.end - self.start:
            return "partial"
        if self.zero:
            return "all-00"
        if self.ff:
            return "all-ff"
        return "other"


class Scan:
    """Accept ascending absolute byte ranges with gaps but no overlap."""

    def __init__(self):
        self._end = 0
        self._regions = {}
        self.reference = amaro_reference.Components()
        for number in (1, 2, 8):
            first, end, _ = layout.CAPTURE[number - 1]
            self._regions[f"p{number}"] = _Region(first * layout.SECTOR, end * layout.SECTOR)

    def feed(self, offset: int, data: bytes) -> None:
        if (type(offset) is not int or type(data) is not bytes or not data
                or offset < self._end or offset + len(data) > layout.CAPACITY * layout.SECTOR):
            raise ValueError("Expected ascending, nonempty user-area byte ranges")
        self._end = offset + len(data)
        self.reference.feed(offset, data)
        for region in self._regions.values():
            region.feed(offset, data)

    def report(self) -> dict[str, str]:
        """Return coverage or a fill classification for kernel, wfm and system."""
        return {name: region.status() for name, region in self._regions.items()}
