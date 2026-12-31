"""Check replication lineages, including blocked nominees, before any test search."""
import argparse
from itertools import combinations
from pathlib import Path

from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import require
from tools.v17.split import audit
from tools.v18.cohorts import repos
from tools.v110.cohorts import previous, known_repositories, ownership, hashes
from tools.v110.preflight import DOC


def screen(args):
    prior,_,_=previous(args.stress,args.v17,args.v18,args.v19)
    projects={}
    nominees=[]
    keys=list('abcd')
    study={'c','d'}
    if args.inject:
        keys.append('inject')
        study={'inject'}
    if args.e or args.f:
        require(args.inject and args.e and args.f,'need complete prior cohorts')
        keys.extend(['e','f'])
        study={'e','f'}
    if args.phase:
        require(args.e and args.f,'need prior natural cohorts')
        keys.append('phase')
        study={'phase'}
    for key in keys:
        root=getattr(args,key)
        info=read(DOC/'replica'/(key+'-preflight.json'))
        require(hashes(root)==info['files'],'changed input')
        roster=info['projects']
        new = key in study
        rows=repos(root,{i:r['repo'] for i,r in roster.items()},'current-'+key+'-',
                   'test' if new else 'development')
        if new:
            for i,r in roster.items():
                require(i not in projects,'duplicate project')
                if key not in ('inject','phase'):
                    require(r['kind']=='natural' and r['fix']!=r['parent'],'no upstream change')
                projects[i]=dict(r,lineage=r['repo'].casefold(),group=key)
            nominees.extend(rows)
        else:
            prior.extend(rows)
    expected=148 if not args.inject else 154 if not args.e else 157
    if args.phase:
        expected+=sum(len(read(root/'ids.json')) for root in (args.e,args.f))
    require(len(prior)==expected,'history drift')
    owners=ownership(projects,*known_repositories(prior))
    checks={'history':audit(prior+nominees)}
    for left,right in combinations(nominees,2):
        checks[left['id']+'_'+right['id']]=audit([dict(left,split='development'),right])
    return dict(ownership=owners,projects=projects,checks=checks)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('stress','v17','v18','v19','a','b','c','d','out'):
        p.add_argument(key,type=Path)
    for key in ('inject','e','f','phase'):
        p.add_argument('--'+key,type=Path)
    args=p.parse_args()
    report=screen(args)
    save(args.out,report)
    print(report['checks']['history']['counts'])
    print(report['ownership']['findings'])
    require(report['ownership']['status']=='PASS' and
            all(c['status']=='PASS' for c in report['checks'].values()),'unresolved lineage')
