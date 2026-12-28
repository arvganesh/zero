"""Check offline archive comparisons using small, invented inputs."""
import hashlib
import io
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest

import compare_panels as panels


BOARD = 'arch/arm/boot/dts/mediatek/sangria.dts'
INCLUDE = 'arch/arm/boot/dts/mediatek/sangria.dtsi'
LIGHT = 'drivers/video/backlight/fp996x_bl.c'
PANEL = 'drivers/misc/mediatek/hwtcon_v2/hwtcon_fb.c'


class Comparison(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def archive(self, name, entries):
        path = self.root / name
        with tarfile.open(path, 'w:gz') as tar:
            for member, data in entries:
                info = tarfile.TarInfo(member)
                if data is None:
                    info.type = tarfile.SYMTYPE
                    info.linkname = 'outside'
                    tar.addfile(info)
                else:
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
        return path

    def test_different_layouts_and_all_statuses(self):
        old = self.archive('old', [('tree/' + BOARD, b'a'), (INCLUDE, b'b'),
                                   (LIGHT, b'c'), ('unrelated', b'skip')])
        new = self.archive('new', [(BOARD, b'a'), ('./' + INCLUDE, b'new'), (PANEL, b'd')])
        diff = panels.compare(old, new)
        self.assertEqual({k: v['status'] for k, v in diff['files'].items()}, {
            BOARD: 'identical', INCLUDE: 'changed', LIGHT: 'removed', PANEL: 'added'})
        self.assertEqual(diff['counts']['other_tree']['changed'], 1)
        self.assertEqual(diff['files'][BOARD]['current_sha256'], hashlib.sha256(b'a').hexdigest())
        self.assertIsNone(diff['files'][LIGHT]['current_sha256'])

    def test_reject_unsafe_or_ambiguous_inputs(self):
        for entries, error in [
            ([(BOARD, None)], 'nonregular'),
            ([(BOARD, b'a'), ('other/' + BOARD, b'b')], 'duplicate'),
            ([('../' + BOARD, b'ignored')], 'no matching'),
        ]:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                panels.inventory(self.archive('bad', entries))

    def test_truncated_gzip_footer(self):
        path = self.archive('truncated', [(BOARD, b'a')])
        path.write_bytes(path.read_bytes()[:-4])
        with self.assertRaises(EOFError):
            panels.inventory(path)

    def test_saved_report(self):
        report = Path(__file__).resolve().parents[1] / 'benchmarks/hardware/panel-diff.json'
        saved = json.loads(report.read_text())
        counts = dict(board=5, other_tree=64, config=7, light=1, controller=39, input=27)
        self.assertEqual(len(saved['files']), sum(counts.values()))
        for name, row in saved['files'].items():
            group = panels.SCOPE.fullmatch(name).lastgroup
            self.assertEqual(group, row['group'])
            self.assertEqual(row['status'], 'identical')
            self.assertEqual(row['previous_sha256'], row['current_sha256'])
            self.assertRegex(row['current_sha256'], r'^[a-f0-9]{64}$')
            counts[group] -= 1
        self.assertFalse(any(counts.values()))


if __name__ == '__main__':
    unittest.main()
