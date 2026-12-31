"""Audit both new owner strata against the same 166 prior entries and one another."""
import argparse
from itertools import combinations
from pathlib import Path

from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import require
from tools.v17.split import audit
from tools.v18.cohorts import repos
from tools.v110.cohorts import hashes, known_repositories, ownership, previous, SHA
from tools.v111.freeze import DOC


def screen(stress, v17, v18, v19, v110, a, b):
    prior, _, _ = previous(stress, v17, v18, v19)
    for k in ('a','b','c','d','e','f','inject','phase'):
        root = v110/'data'/k
        info = read(DOC.parent/'v1.10/replica'/(k+'-preflight.json'))
        require(hashes(root) == info['files'], 'prior cohort drift')
        prior.extend(repos(root, {u:r['repo'] for u,r in info['projects'].items()}, 'prior-'+k+'-'))
    require(len(prior) == 166, 'incomplete prior roster')
    projects, nominees, files = {}, [], {}
    for group, root in [('a',a), ('b',b)]:
        files[group] = hashes(root)
        roster = read(root/'export/projects.json')
        ids = read(root/'ids.json')
        require(0 < len(ids) <= 3 and len(ids) == len(roster) and set(ids) == set(roster), 'roster')
        for uid, item in roster.items():
            require(uid not in projects and item['kind'] == 'natural' and
                    item['parent'] != item['fix'] and SHA.fullmatch(item['parent'])
                    and SHA.fullmatch(item['fix']), 'missing historical identity')
            repo = item['repo'].casefold()
            lo, hi = ('a','m') if group == 'a' else ('n','z')
            require(lo <= repo[0] <= hi, 'wrong owner stratum')
            projects[uid] = dict(item, group=group, lineage=repo)
        nominees.extend(repos(root, {u:r['repo'] for u,r in roster.items()}, 'new-'+group+'-', 'test'))
    owners = ownership(projects, *known_repositories(prior))
    checks = {'history':audit(prior + nominees)}
    for left, right in combinations(nominees, 2):
        checks[left['id']+'_'+right['id']] = audit([dict(left, split='development'), right])
    return dict(ownership=owners, projects=projects, checks=checks, files=files)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('stress','v17','v18','v19','v110','a','b'):
        parser.add_argument(name, type=Path)
    result = screen(**vars(parser.parse_args()))
    save(DOC/'audit.json', result)
    print(result['checks']['history']['counts'])
    require(result['ownership']['status'] == 'PASS' and
            all(v['status'] == 'PASS' for v in result['checks'].values()), 'unresolved lineage')
