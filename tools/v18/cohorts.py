"""Check provenance and public source independence before launching solvers."""
import argparse
from itertools import combinations
from pathlib import Path

from tools.v14r2.isolation import read, save, digest
from tools.v14r2.spectrum import require
from tools.v17.split import audit

DOC = Path(__file__).resolve().parents[2]/'docs'


def synthetic(folder, prefix, split='development'):
    return [dict(id=prefix+i['id'], split=split, repo='', lineage=i['family'],
                 public=folder/i['id']/'public', pair=i['pair'], variant=i['variant'])
            for i in read(folder/'manifest.json')]


def repos(folder, items, prefix, split='development'):
    return [dict(id=prefix+i, split=split, repo=r, lineage=r, public=folder/i/'public')
            for i,r in items.items()]


def screen(v161, old, syn, upstream):
    pins = read(DOC/'v1.8/selection.json')
    for k,v in pins.items():
        prefix, name = k.split('/',1)
        base = syn if prefix=='blind' else upstream
        path = base/name[5:] if name.startswith('data/') else DOC/'v1.8'/name
        require(digest(path)==v, 'selection drift')
    for name,h in read(DOC/'v1.8/freeze.json')['files'].items():
        require(digest(upstream/name)==h,'project file drift')
    for row in read(syn/'manifest.json'):
        for name,h in row['hashes'].items():
            require(digest(syn/row['id']/name)==h,'synthetic file drift')
    previous = read(DOC/'v1.7/cohorts.json')
    upstream_info = read(upstream/'export/projects.json')
    dev = (repos(old/'staged/dev',previous['previous'],'a')+
           repos(old/'staged/live',{i:p['repo'] for i,p in previous['projects'].items()},'b')+
           synthetic(v161,'c')+synthetic(old/'synthetic','d'))
    test = synthetic(syn,'s','test')
    projects = repos(upstream,{i:p['repo'] for i,p in upstream_info.items()},'r','test')
    require((len(dev),len(test),len(projects))==(106,24,3),'missing cases')
    checks = dict(synthetic=audit(dev+test),
                  upstream=audit(dev+[dict(r,split='development') for r in test]+projects))
    for a,b in combinations(projects,2):
        checks[a['id']+'_'+b['id']] = audit([dict(a,split='development'),b])
    def manifest(root):
        return [{k:r[k] for k in ('id','family','pair','variant','scenario','sites')}
                for r in read(root/'manifest.json')]
    return dict(checks=checks,projects=upstream_info,groups=dict(
        syn=manifest(syn),dev=manifest(old/'synthetic'),
        upstream={i:p['repo'] for i,p in upstream_info.items()}))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('v161','v17','syn','upstream','out'):
        p.add_argument(name,type=Path)
    a=p.parse_args()
    result=screen(a.v161,a.v17,a.syn,a.upstream)
    save(a.out,result)
    print({k:v['status'] for k,v in result['checks'].items()})
    require(all(r['status']=='PASS' for r in result['checks'].values()),'review before scoring')
