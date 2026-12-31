"""Independently repeat extra checks on already sealed edits. No new search."""
import argparse
from hashlib import sha256
from pathlib import Path
from subprocess import check_output

from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import require
from tools.v110 import evaluate as base
from tools.v110.replica import evaluate as replica
from tools.v110.cohorts import hashes
from tools.v110.compat import profile
from tools.v17.evaluate import test_extra


def frozen_files(version, manifest):
    """Resolve both recipes and inputs at their own commits, not at HEAD."""
    def fetch(name):
        return check_output(['git', 'show', f'{version}:{name}'], cwd=base.ROOT)

    lines = fetch('docs/v1.10/' + manifest).decode().splitlines()
    require(lines and (base.DOC/manifest).read_bytes() == fetch('docs/v1.10/' + manifest),
            'manifest mismatch')
    for line in lines:
        expected, path = line.split('  ', 1)
        require(sha256(fetch(path)).hexdigest() == expected, 'snapshot drift')
    return len(lines)


def repeat(vault, jobs):
    """Re-run private/stress observations and also the unused fourth suite if present."""
    result = {'groups': {}, 'supplement': {}}
    for label, folder, version, manifest in [
        ('offline', base.DOC/'offline', base.FROZEN, 'freeze.sha256'),
        ('replica', replica.DOC, replica.VERSION, 'replication.sha256')
    ]:
        report = result['groups'][label] = {
            'version': version, 'frozen_files': frozen_files(version, manifest), 'batches': {}
        }
        for key, pin in read(folder/'pins.json').items():
            data = vault/'data'/key
            choices = vault/'run'/('r-'+key if label=='replica' else key+'choices')
            options = {}
            if label == 'replica':
                ticket = read(folder/(key+'-preflight.json'))
                require(ticket['files'] == hashes(data), 'changed fixtures')
                modes = {i:v['profile'] for i,v in ticket['checks'].items()}
                options = dict(version=version, worker=replica.WORKER, limits=replica.LIMITS,
                               profiles=lambda data, ids: modes)
            run = base.verify(data, choices, pin, jobs, ['private', 'stress'], **options)
            require(run == read(folder/(key+'.json')), 'verification changed')
            report['batches'][key] = dict(cases=len(run['rows']), matched=True,
                distinct_selections=sum(r.get('unique_selected', 0) for r in run['rows'].values()))
            for uid, row in run['rows'].items():
                case = data/uid
                if label != 'replica' or not (case/'extra_stress').is_dir() or 'arms' not in row:
                    continue
                patches = read(choices/(uid+'.json'))['results']
                extra = result['supplement'][uid] = {}
                with profile(row['profile']):
                    for arm in row['arms'].values():
                        patch = arm.get('selected')
                        if patch and patch not in extra:
                            extra[patch] = test_extra(case, patches[patch], ['extra_stress'])['extra_stress']
            print(label, key, report['batches'][key], flush=True)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vault', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--jobs', type=int, default=4)
    args = parser.parse_args()
    save(args.out, repeat(args.vault, args.jobs))
