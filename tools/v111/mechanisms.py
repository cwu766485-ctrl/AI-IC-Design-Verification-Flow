"""End-to-end development positive controls. Never pooled with independent fixtures."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse

from tests.test_v111_joint import fixture
from tools.v14r2.isolation import save
from tools.v161.check import check_answer
from tools.v110.replica.observer import record
from tools.v111.search import run


def experiment(item):
    mode, alias = item
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        public, _ = fixture(root/'public', mode, rename=alias)
        report = run(public, record(public), cap=24, compare=True)
        extra = [fixture(root/str(i), mode, rename=alias, seed=i)[0] for i in (1,2)]
        checks, arms = {}, {}
        for arm, d in report['decisions'].items():
            h = d.get('selected')
            if h and h not in checks:
                proposal = dict(edits=report['results'][h]['edits'], root_cause='Development test')
                checks[h] = [check_answer(public, proposal, path)['status'] for path in extra]
            arms[arm] = dict(selected=h, status=d.get('status', d.get('error')),
                             kind=d.get('kinds',{}).get(h), attempts=len(d.get('attempts', [])),
                             checks=checks.get(h, []), passed=checks.get(h) == ['VERIFIED'] * 2)
        return dict(mode=mode, renamed=alias, arms=arms, public_runs=report['simulations'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    rows = [(mode, alias) for mode in ('capture','capture_split','enable','pipeline')
            for alias in (False, True)]
    with ThreadPoolExecutor(max_workers=3) as executor:
        save(args.out, list(executor.map(experiment, rows)))
