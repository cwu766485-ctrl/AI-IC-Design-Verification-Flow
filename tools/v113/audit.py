"""Pre-score screening of first-parent nominations and opaque cross-split RTL overlap."""
import argparse
from itertools import combinations
from pathlib import Path

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require
from tools.v17.split import audit
from tools.v18.cohorts import repos
from tools.v110.cohorts import hashes, known_repositories, ownership
from tools.v112.audit import history
from tools.v113.freeze import DOC

GROUPS = ('a', 'b', 'topology')
FIXTURES = Path(__file__).resolve().parent/'fixtures'


def history_all(old, v112):
    prior = history(*old)
    for group in ('a', 'b', 'challenge', 'topology', 'ra', 'rb'):
        ticket = read(DOC.parent/'v1.12'/f'{group}-preflight.json')
        root = v112/'data'/group
        require(hashes(root) == ticket['files'], 'historical drift')
        prior.extend(repos(root, {i: p['repo'] for i, p in ticket['projects'].items()}, f'v112-{group}-'))
    require(len(prior) == 225, 'prior roster')
    return prior


def screen(prior, data):
    cases, tests, files, pairs, hashes_by_group = {}, [], {}, {}, {}
    for group in GROUPS:
        ticket = read(DOC/f'{group}-preflight.json')
        root = data/group
        require(hashes(root) == ticket['files'], 'fixture drift')
        files[group] = ticket['files']
        hashes_by_group[group] = digest(FIXTURES/group/'selection.json')
        for uid, info in ticket['projects'].items():
            repo = info['repo'].casefold()
            if group != 'topology':
                require(uid not in cases and info['kind'] == 'natural', 'historical identity')
                cases[uid] = dict(info, group=group, lineage=repo)
            else:
                pair = pairs.setdefault(repo, {})
                require(info['kind'] == 'synthetic' and info['variant'] not in pair, 'variant drift')
                pair[info['variant']] = uid
        tests.extend(repos(root, {i: p['repo'] for i, p in ticket['projects'].items()}, f'v113-{group}-', 'test'))
    for pair in pairs.values():
        require(set(pair) == {'named', 'anonymous'}, 'missing variant')
        for split in ('public', 'private', 'stress'):
            a, b = [read(data/'topology'/i/split/'case.json')['expected'] for i in pair.values()]
            require(a == b, 'oracle drift')
    owners = ownership(cases, *known_repositories(prior))
    checks = dict(history=audit(prior + tests))
    for left, right in combinations(tests, 2):
        if left['repo'] != right['repo']:
            checks[left['id']+'_'+right['id']] = audit([dict(left, split='development'), right])
    return dict(checks=checks, projects=cases, pairs=pairs, ownership=owners,
                selection=hashes_by_group, files=files)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('old', type=Path, nargs=6, help='stress v17 v18 v19 v110 v111')
    p.add_argument('v112', type=Path)
    p.add_argument('data', type=Path)
    args = p.parse_args()
    report = screen(history_all(args.old, args.v112), args.data)
    save(DOC/'audit.json', report)
    print(report['checks']['history']['counts'], report['ownership']['status'])
    print('non-passing checks', [k for k,r in report['checks'].items() if r['status'] != 'PASS'])


if __name__ == '__main__':
    main()
