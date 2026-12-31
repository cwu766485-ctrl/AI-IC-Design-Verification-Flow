"""Check both independent history sets against 133 former public inputs and one another."""
import argparse
from pathlib import Path
from itertools import combinations

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require
from tools.v17.split import audit
from tools.v18.cohorts import DOC, repos, synthetic

HERE=DOC/'v1.9'


def bind_group(group,root):
    pins=read(HERE/'selection.json')[group]
    for name,value in pins.items():
        if name=='files':
            continue
        path=(root/'export/projects.json' if name.startswith('data/') else
              Path(__file__).parent/name if name.endswith('.py') else HERE/name)
        require(digest(path)==value,'sample source drift')
    actual={str(f.relative_to(root)):digest(f) for f in root.rglob('*') if f.is_file()}
    require(actual==pins['files'],'sample data drift')
    ids=read(root/'ids.json')
    projects=read(root/'export/projects.json')
    require(len(set(ids))==len(ids)==len(projects) and set(ids)==set(projects) and
            all(p['kind']=='natural' for p in projects.values()),'missing project')
    for uid in ids:
        require(len({digest(root/uid/k/'bench.sv') for k in ['public','private','stress']})==3,
                'duplicate bench')
    return projects


def screen(stress,prior,old,a,b):
    prev=read(DOC/'v1.7/cohorts.json')
    oldmap=read(DOC/'v1.8/cohorts.json')['groups']['upstream']
    dev=(repos(prior/'staged/dev',prev['previous'],'a')+
         repos(prior/'staged/live',{i:p['repo'] for i,p in prev['projects'].items()},'b')+
         synthetic(stress,'c')+synthetic(prior/'synthetic','d')+
         synthetic(old/'synthetic','s')+repos(old/'upstream',oldmap,'r'))
    projects={}
    test=[]
    for k,data in [('a',a),('b',b)]:
        entries=bind_group(k,data)
        projects.update(entries)
        test.extend(repos(data,{i:p['repo'] for i,p in entries.items()},k+'-', 'test'))
    require(len(dev)==133 and len(test)==len(projects)==7,'scope drift')
    checks={'history':audit(dev+test)}
    for x,y in combinations(test,2):
        checks[x['id']+'_'+y['id']]=audit([dict(x,split='development'),y])
    return dict(projects=projects,checks=checks,development=oldmap,
                regression=read(DOC/'v1.8/cohorts.json')['groups']['syn'])


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('stress','v17','v18','a','b','out'):
        p.add_argument(name,type=Path)
    args=p.parse_args()
    result=screen(args.stress,args.v17,args.v18,args.a,args.b)
    save(args.out,result)
    print(result['checks']['history']['counts'])
    require(all(x['status']=='PASS' for x in result['checks'].values()),'review overlap')
