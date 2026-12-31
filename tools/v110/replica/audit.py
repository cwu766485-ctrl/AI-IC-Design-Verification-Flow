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
    keys='abcd'
    if args.inject:
        keys=[*keys,'inject']
    for key in keys:
        root=getattr(args,key)
        info=read(DOC/'replica'/(key+'-preflight.json'))
        require(hashes(root)==info['files'],'changed input')
        roster=info['projects']
        new = key=='inject' if args.inject else key in ('c','d')
        rows=repos(root,{i:r['repo'] for i,r in roster.items()},'current-'+key+'-',
                   'test' if new else 'development')
        if new:
            for i,r in roster.items():
                require(i not in projects,'duplicate project')
                if key!='inject':
                    require(r['kind']=='natural' and r['fix']!=r['parent'],'no upstream change')
                projects[i]=dict(r,lineage=r['repo'].casefold(),group=key)
            nominees.extend(rows)
        else:
            prior.extend(rows)
    require(len(prior)==(154 if args.inject else 148),'history drift')
    owners=ownership(projects,*known_repositories(prior))
    checks={'history':audit(prior+nominees)}
    for left,right in combinations(nominees,2):
        checks[left['id']+'_'+right['id']]=audit([dict(left,split='development'),right])
    return dict(ownership=owners,projects=projects,checks=checks)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('stress','v17','v18','v19','a','b','c','d','out'):
        p.add_argument(key,type=Path)
    p.add_argument('--inject',type=Path)
    args=p.parse_args()
    report=screen(args)
    save(args.out,report)
    print(report['checks']['history']['counts'])
    print(report['ownership']['findings'])
    require(report['ownership']['status']=='PASS' and
            all(c['status']=='PASS' for c in report['checks'].values()),'unresolved lineage')
