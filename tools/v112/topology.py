"""Test paired generated designs for overlap, counting renames only once."""
from itertools import combinations
from pathlib import Path
import argparse

from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import require
from tools.v17.split import audit
from tools.v18.cohorts import repos
from tools.v110.cohorts import hashes
from tools.v112.audit import history
from tools.v112.freeze import DOC


def screen(prior, data):
    for k in ('a','b','challenge'):
        root = data/k
        projects = read(root/'export/projects.json')
        prior.extend(repos(root, {u:i['repo'] for u,i in projects.items()}, 'earlier-'+k+'-'))
    root = data/'topology'
    projects = read(root/'export/projects.json')
    paired = {}
    for uid, info in projects.items():
        pair = paired.setdefault(info['repo'],{})
        require(info['kind'] == 'synthetic' and info['variant'] not in pair, 'invalid pair')
        pair[info['variant']] = uid
    require(all(set(v)=={'named','anonymous'} for v in paired.values()), 'missing partner')
    tests = repos(root, {uid:info['repo'] for uid,info in projects.items()},'paired-','test')
    checks = {'history':audit(prior+tests)}
    for left,right in combinations(tests,2):
        if left['repo'] != right['repo']:
            checks[left['id']+'_'+right['id']] = audit([dict(left, split='development'),right])
    for pair in paired.values():
        for split in ('public','private','stress'):
            a,b = [read(root/uid/split/'case.json')['expected'] for uid in pair.values()]
            require(a == b, 'unmatched oracle')
    return dict(pairs=paired,files=hashes(root),checks=checks)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('stress','v17','v18','v19','v110','v111','data'):
        parser.add_argument(name, type=Path)
    args = vars(parser.parse_args())
    data = args.pop('data')
    result = screen(history(**args),data)
    save(DOC/'topology-audit.json',result)
    print(result['checks']['history']['counts'])
    require(all(x['status']=='PASS' for x in result['checks'].values()),'review required')
