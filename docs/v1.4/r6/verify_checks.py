"""Negative tests for the public R6 audit. All tampering is confined to fresh copies."""
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

import check


class Gates(unittest.TestCase):
    def test_sign_threshold(self):
        items = {str(n): {arm:{k: v for k in check.COLUMNS} for arm,v in [('A',2),('D',1)]}
                 for n in range(6)}
        def compare():
            left = {n:check.aggregate({i:p for i,p in items.items() if n!=i}) for n in items}
            return check.primary(items, check.aggregate(items), left)
        self.assertTrue(compare()['total']['passed'])
        self.assertEqual(compare()['seconds']['one_sided_p'], 1/64)
        items['0']['D']['seconds'] = 2
        self.assertEqual(compare()['seconds']['one_sided_p'], 7/64)
        self.assertFalse(compare()['seconds']['passed'])
        items['0']['D']['passed'] = False
        self.assertFalse(compare()['total']['passed'])

    def test_unchanged_aggregate_thresholds(self):
        a=dict(input=100, uncached=100, tools=100, seconds=100, passed=5)
        d=dict(input=60, uncached=75, tools=70, seconds=80, passed=5)
        self.assertTrue(all(check.gate(a, d).values()))
        for m in check.METRICS:
            if m in d:
                self.assertFalse(check.gate(a, dict(d, **{m:d[m]+1}))[m])
        self.assertFalse(check.gate(a, dict(d, passed=4))['repair'])

    def test_frozen_batch(self):
        self.assertEqual(check.analyze(), check.read('summary.json'))

    def test_changed_values_fail(self):
        original = check.BASE
        with TemporaryDirectory() as d:
            try:
                check.BASE=Path(d)
                for f in original.iterdir():
                    if f.suffix in ('.csv','.json','.txt'):
                        shutil.copyfile(f, check.BASE/f.name)
                for file in ['plan.json','preflight-1.json','projects.json','closed.json',
                             'github-blobs.json','common-task.txt']:
                    path=check.BASE/file
                    with self.subTest(file=file):
                        path.write_bytes(path.read_bytes()+b' ')
                        with self.assertRaises(ValueError):
                            check.analyze()
                        shutil.copyfile(original/file,path)
                path=check.BASE/'sessions.csv'
                path.write_text(path.read_text().replace(',AD,',',DA,',1))
                with self.assertRaises(ValueError):
                    check.analyze()
                shutil.copyfile(original/path.name, path)
                path=check.BASE/'independent.json'
                data=check.read(path.name)
                data['pairs']['1']['D']['elapsed'] += 1
                path.write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    check.analyze()
            finally:
                check.BASE=original


if __name__ == '__main__':
    unittest.main()
