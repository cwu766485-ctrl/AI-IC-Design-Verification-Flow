"""Retrospective diagnostic only. Never update the V1.10 records."""
import argparse
from pathlib import Path

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require
from tools.v14r5.packet import packet
from tools.v17.evaluate import test_extra
from tools.v110.compat import profile
from tools.v110.replica.recount import ROOT
from tools.v111.search import admit


def audit(vault):
    findings = []
    for group, pin in read(ROOT/'pins.json').items():
        run = vault/'run'/('r-'+group)
        require(digest(run/'seal.json') == pin, 'unsealed decisions')
        for uid, bound in read(run/'seal.json')['decisions'].items():
            root = vault/'data'/group/uid
            receipt = run/(uid+'.json')
            require(digest(receipt) == bound, 'receipt drift')
            row = read(receipt)
            require(packet(root/'public') == row['inputs'], 'public drift')
            for arm, side in row.get('decisions', {}).items():
                if side.get('status') != 'AMBIGUOUS':
                    continue
                with profile(row['profile']):
                    final = admit(root/'public', side, row['results'])
                    info = dict(group=group, id=uid, arm=arm, proof=final['proof'],
                                selected=final['selected'])
                    if final['selected']:
                        # Evaluate every member as a cross-check, never to pick a winner.
                        checks = [test_extra(root, row['results'][h], ['private', 'stress'])
                                  for h in final['proof']['members']]
                        require(all(c == checks[0] for c in checks), 'proof/replay discrepancy')
                        info['extra'] = checks[0]
                    findings.append(info)
    def key(row):
        return row['group'], row['id'], row['arm']
    previous = read(ROOT/'ties.json')
    require({key(r):r['candidates'] for r in previous} ==
            {key(r):r['proof']['members'] for r in findings}, 'missing historical ties')
    return findings


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vault', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    save(args.out, audit(args.vault))
