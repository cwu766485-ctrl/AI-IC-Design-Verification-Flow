"""Post-freeze exception and proof audits only. Do not select or rescore any new repair."""
import argparse
from pathlib import Path

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require
from tools.v110.cohorts import hashes
from tools.v110.compat import profile
from tools.v110.replica.observer import record
from tools.v111.freeze import DOC
from tools.v111.joint import proposals
from tools.v111.search import admit


def inspect(archive):
    failures, ties = [], []
    for group in ('a', 'b', 'control'):
        source = archive/'data'/group
        ticket = read(DOC/(group+'-preflight.json'))
        require(hashes(source) == ticket['files'], 'data changed')
        for uid, pin in read(DOC/(group+'-seal.json'))['decisions'].items():
            path = archive/group/(uid+'.json')
            require(pin == digest(path), 'selection changed')
            row = read(path)
            if 'error' in row:
                continue
            public = source/uid/'public'
            with profile(ticket['checks'][uid]['profile']):
                if row['decisions']['C192'].get('error') == 'TypeError':
                    proposals(public, read(public/'case.json'), record(public))
                    failures.append(dict(group=group, id=uid, frozen_error='TypeError',
                                         generator_completed=True))
                for k, d in row['decisions'].items():
                    if 'proof' in d:
                        strict = {'B':'A', 'D':'C'}[k[0]] + k[1:]
                        fresh = admit(public, row['decisions'][strict], row['results'])
                        ties.append(dict(group=group, id=uid, arm=k,
                                         same_selection=fresh['selected'] == d['selected'],
                                         evidence=fresh['proof']))
        require(hashes(source) == ticket['files'], 'diagnostic mutated study')
    return dict(scope='generator errors and tied proofs only, no candidate replay or rescore',
                exceptions=failures, ties=ties)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    save(DOC/'diagnostics.json', inspect(args.archive))
