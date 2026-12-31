"""Screen natural history independently of any secondary challenge."""
import argparse
from itertools import combinations
from pathlib import Path

from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import require
from tools.v17.split import audit
from tools.v18.cohorts import repos
from tools.v110.cohorts import hashes, known_repositories, ownership, previous, SHA, UID
from tools.v112.freeze import DOC


def history(stress, v17, v18, v19, v110, v111):
    prior, _, _ = previous(stress, v17, v18, v19)
    for version, root, groups in [
            ('v1.10/replica', v110, ('a','b','c','d','e','f','inject','phase')),
            ('v1.11', v111, ('a','b','control','replication','transfer'))]:
        for k in groups:
            folder = root/'data'/k
            info = read(DOC.parent/version/(k+'-preflight.json'))
            require(hashes(folder) == info['files'], 'prior cohort drift')
            prior.extend(repos(folder, {u:r['repo'] for u,r in info['projects'].items()},
                               f'prior-{root == v111}-{k}-'))
    require(len(prior) == 188, 'incomplete prior roster')
    return prior


def screen(prior, groups):
    projects, nominees, files = {}, [], {}
    for group, root in groups.items():
        files[group] = hashes(root)
        roster = read(root/'export/projects.json')
        ids = read(root/'ids.json')
        require(len(ids) > 0 and len(ids) == len(roster) and set(ids) == set(roster), 'roster')
        for uid, item in roster.items():
            # Preserve the replica B curator's original 15-hex handles unchanged.
            handle = '0'+uid if group == 'rb' else uid
            require(uid not in projects and UID.fullmatch(handle), 'duplicate or invalid case')
            repo = item['repo'].casefold()
            if group != 'challenge':
                require(item['kind'] == 'natural' and item['parent'] != item['fix']
                        and SHA.fullmatch(item['parent']) and SHA.fullmatch(item['fix']),
                        'missing historical identity')
                require(repo[0] in ('0123456789abcdefghijklm' if group in ('a','ra') else 'nopqrstuvwxyz'),
                        'wrong owner stratum')
            else:
                require(item['kind'] in ('injected','synthetic'), 'invalid challenge')
            projects[uid] = dict(item, group=group, lineage=repo)
        nominees.extend(repos(root, {u:r['repo'] for u,r in roster.items()}, 'new-'+group+'-', 'test'))
    owners = ownership(projects, *known_repositories(prior))
    checks = {'history':audit(prior + nominees)}
    for left, right in combinations(nominees, 2):
        checks[left['id']+'_'+right['id']] = audit([dict(left, split='development'), right])
    return dict(ownership=owners, projects=projects, checks=checks, files=files)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('stress','v17','v18','v19','v110','v111','a','b'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--challenge', type=Path)
    args = vars(parser.parse_args())
    challenge = args.pop('challenge')
    groups = {k:args.pop(k) for k in ('a','b')}
    prior = history(**args)
    if challenge:
        audit_info = read(DOC/'audit.json')
        for k, root in groups.items():
            require(hashes(root) == audit_info['files'][k], 'natural cohort drift')
            prior.extend(repos(root, {u:r['repo'] for u,r in audit_info['projects'].items()
                                     if r['group'] == k}, 'natural-'+k+'-'))
        groups = {'challenge':challenge}
    result = screen(prior, groups)
    save(DOC/('challenge-audit.json' if challenge else 'audit.json'), result)
    print(result['checks']['history']['counts'])
    require(result['ownership']['status'] == 'PASS' and
            all(v['status'] == 'PASS' for v in result['checks'].values()), 'unresolved lineage')
