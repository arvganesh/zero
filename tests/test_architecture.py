"""Regenerate the paired plots and CSVs from their original serial logs."""
import contextlib
import io
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET

import compare_arch


class PairedRun(unittest.TestCase):
    def test_paired_results(self):
        archive = compare_arch.OUT
        info = json.loads((archive/'run.json').read_text())
        self.assertEqual(info['pairs'], 6)
        with TemporaryDirectory() as directory:
            temp = Path(directory)
            shutil.copyfile(archive/'run.json',temp/'run.json')
            for guest in ('micro','uni'):
                for boot in range(1, info['pairs']+1):
                    name = f'{guest}-{boot}.txt'
                    shutil.copyfile(archive/name, temp/name)
            log = io.StringIO()
            with contextlib.redirect_stdout(log):
                compare_arch.analysis(temp)
            self.assertIn('106560 checked turns',log.getvalue())
            for name in ('cases.csv','paired.csv','probes.csv','comparison.svg'):
                self.assertEqual((archive/name).read_bytes(),(temp/name).read_bytes(),name)
            ET.parse(temp/'comparison.svg')


if __name__=='__main__':
    unittest.main()
