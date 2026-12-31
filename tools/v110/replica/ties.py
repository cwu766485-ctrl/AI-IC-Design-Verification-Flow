"""Post hoc audit of all sealed public minimum ties, without accessing extra suites."""
import argparse
from pathlib import Path

from tools.v14r2.isolation import read, save, digest
from tools.v14r2.spectrum import require
from tools.v14r5.packet import packet
from tools.v110.guard_audit import compare_guards
from tools.v110.compat import profile
from tools.v110.replica.recount import ROOT


def audit(vault):
    findings = []
    for key, pin in read(ROOT/'pins.json').items():
        run = vault/'run'/('r-'+key)
        require(digest(run/'seal.json') == pin, 'unsealed decisions')
        for uid, bound in read(run/'seal.json')['decisions'].items():
            public = vault/'data'/key/uid/'public'
            receipt = run/(uid+'.json')
            require(digest(receipt) == bound, 'receipt drift')
            row = read(receipt)
            require(packet(public) == row['inputs'], 'public drift')
            for name, side in row.get('decisions', {}).items():
                if side.get('status') != 'AMBIGUOUS':
                    continue
                passed = {h:row['results'][h] for h in side['attempts']
                          if row['results'][h]['status']=='PASS'}
                size = min(len(p['edits']) for p in passed.values())
                best = {h:p for h,p in passed.items() if len(p['edits']) == size}
                require(len(best) > 1, 'not tied')
                with profile(row['profile']):
                    proof = compare_guards(public, list(best.values()))
                findings.append(dict(group=key, id=uid, arm=name, candidates=list(best), **proof))
    return findings


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vault', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    save(args.out, audit(args.vault))
