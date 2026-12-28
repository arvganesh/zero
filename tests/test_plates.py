"""Verify our fixed-format lossless PDF fixture without a browser or a PDF dependency."""
from pathlib import Path
import re
import unittest
import zlib

PDF = Path(__file__).resolve().parents[1] / 'samples' / 'Zero-Display-Test.pdf'
W, H = 1264, 1680


class Plates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Specific to the ReportLab DeviceGray image streams emitted by plates.py.
        cls.pdf = PDF.read_bytes()
        cls.planes = []
        pattern = rb"/BitsPerComponent 8 /ColorSpace /DeviceGray /Filter \[ /FlateDecode \] /Height 1680 /Length (\d+) /Subtype /Image\s+/Type /XObject /Width 1264\s+>>\nstream\n"
        for m in re.finditer(pattern, cls.pdf):
            data = cls.pdf[m.end():m.end() + int(m[1])]
            cls.planes.append(zlib.decompress(data))

    def test_geometry(self):
        self.assertEqual(len(self.planes), 8)
        self.assertEqual(self.pdf.count(b'/MediaBox [ 0 0 303.36 403.2 ]'), 8)
        for frame in self.planes:
            self.assertEqual(len(frame), W*H)
        self.assertNotIn(b'/JavaScript', self.pdf)
        self.assertNotIn(b'/OpenAction', self.pdf)

    def test_sixteen_steps(self):
        frame = self.planes[2]
        for n in range(16):
            x, y = 218 + n % 4 * 276, 477 + n // 4 * 226
            self.assertEqual(frame[y*W+x], n*17)
            i = 1462*W + 88 + n*68
            self.assertEqual(frame[i:i+68], bytes([n*17])*68)

    def test_resolution_targets(self):
        frame = self.planes[3]
        for i, width in enumerate((1, 2, 3, 4, 6, 8, 12)):
            y = 444 + i*158
            for k in range(96):
                expected = 255 * (k // width % 2)
                self.assertEqual(frame[(y+3)*W+254+k], expected)
                self.assertEqual(frame[(y+k)*W+738], expected)

    def test_reference_fields(self):
        for y in range(984):
            i = (410+y)*W + 140
            dark_row = (bytes(164)+bytes([255])*164)*3
            light_row = (bytes([255])*164+bytes(164))*3
            pair = [dark_row, light_row]
            k = y // 164 % 2
            self.assertEqual(self.planes[4][i:i+984], pair[k])
            self.assertEqual(self.planes[6][i:i+984], pair[1-k])
            for p in [5, 7]:
                self.assertEqual(self.planes[p][i:i+984], bytes([255])*984)


if __name__ == '__main__':
    unittest.main()
