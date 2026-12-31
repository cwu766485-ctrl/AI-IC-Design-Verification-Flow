"""Select using publicly mounted fixtures only, then verify sealed choices separately."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from tools.v14r2.isolation import read,save,digest
from tools.v14r2.spectrum import encoded,require
from tools.v14r5.packet import packet,measure,identity
from tools.v14r6.observe import record
from tools.v161.assist import search,answer
from tools.v161.edits import STRATEGIES,CAP
from tools.v161.repair import apply_answer


def solve(folder):
    trace=record(folder)
    require(trace['values']!=read(folder/'case.json')['expected'],'original passes')
    result=search(folder,trace,STRATEGIES)
    return dict(inputs=trace['inputs'],**result)


def select(data,ids,out,jobs):
    out.mkdir(mode=0o700,parents=True)
    require(len(set(ids))==len(ids)>0 and all(Path(i).name==i and i not in ('.','..') for i in ids),'ids')
    with TemporaryDirectory() as tmp:
        paths=[]
        for i in ids:
            src=data/i/'public'
            seal=packet(src)
            path=Path(tmp)/i
            shutil.copytree(src,path)
            require(packet(path)==seal,'copy drift')
            paths.append(path)
        with ProcessPoolExecutor(jobs) as executor:
            for i,row in zip(ids,executor.map(solve,paths),strict=True):
                save(out/(i+'.json'),row)
                print(i,'selected',flush=True)
    save(out/'seal.json',{i:digest(out/(i+'.json')) for i in ids})
    print('sealed',digest(out/'seal.json'),flush=True)


def verify_one(job):
    path,items=job
    src=path/'public'
    require(packet(src)==items['inputs'],'input drift')
    checked={}
    # A failed public candidate is never tried against the extra fixture.
    for s in STRATEGIES:
        choice=items['choices'][s]
        indices=choice['tried']
        require(len(set(indices))==len(indices)<=CAP,'limit')
        ok=[j for j in indices if items['candidates'][str(j)]['result']['status']=='PASS']
        require(ok==choice['passing'] and choice['first']==next(iter(ok),None),'selection drift')
    with TemporaryDirectory() as tmp:
        folder=Path(tmp)/'extra'
        shutil.copytree(src,folder)
        for f in ('bench.sv','case.json'):
            shutil.copyfile(path/'private'/f,folder/f)
        expected=read(folder/'case.json')['expected']
        baseline,width=measure(folder)
        mismatches=sum(a!=b for a,b in zip(baseline,expected,strict=True))
        for i in {c['first'] for c in items['choices'].values()}-{None}:
            c=items['candidates'][str(i)]
            work=Path(tmp)/str(i)
            shutil.copytree(folder,work)
            try:
                tree=apply_answer(work,answer(c))
                require(tree==c['result']['tree']==identity(work),'patch changed')
                values,w=measure(work)
                checked[i]=w==width and values==expected and bool(mismatches)
            except subprocess.SubprocessError:
                checked[i]=False
        rows={}
        for strategy in STRATEGIES:
            c=items['choices'][strategy]
            i=c['first']
            rows[strategy]=dict(tested=len(c['tried']),public=len(c['passing']),
                  first=i,extra=bool(checked.get(i)),unique_pass=bool(checked.get(i) and len(c['passing'])==1))
        return dict(extra_original_failures=mismatches,extra_count=len(expected),
                    additional_runs=1+len(checked),public_runs=1+items['simulations'],results=rows)


def group(rows):
    total={}
    for s in STRATEGIES:
        a=[r['results'][s] for r in rows]
        total[s]=dict(n=len(a),public=sum(bool(r['public']) for r in a),
            extra=sum(r['extra'] for r in a),unique_pass=sum(r['unique_pass'] for r in a),
            ambiguous=sum(r['public']>1 for r in a),tested=sum(r['tested'] for r in a))
    return total


def verify(data,selected,pin,jobs,stress):
    require(digest(selected/'seal.json')==pin,'seal drift')
    seal=read(selected/'seal.json')
    jobspec=[]
    for i,h in seal.items():
        p=selected/(i+'.json')
        require(digest(p)==h,'selection changed')
        jobspec.append((data/i,read(p)))
    with ProcessPoolExecutor(jobs) as executor:
        rows={i:r for i,r in zip(seal,executor.map(verify_one,jobspec),strict=True)}
    if stress:
        manifest=read(data/'manifest.json')
        require(set(rows)=={m['id'] for m in manifest} and len(manifest)==len(rows)==48,'incomplete stress')
        variants={}
        for m in manifest:
            r=rows[m['id']]
            r.update({k:m[k] for k in ['pair','family','variant']})
            variants.setdefault(m['pair'],{})[m['variant']]=r
        require(len(variants)==24 and all(set(p)=={'named','anonymous'} for p in variants.values()),'pair')
        main=[p['named'] for p in variants.values()]
        extra=dict(anonymized=group([p['anonymous'] for p in variants.values()]),
             same={s:sum(p['named']['results'][s]==p['anonymous']['results'][s] for p in variants.values()) for s in STRATEGIES},
             by_family={f:group([r for r in main if r['family']==f]) for f in sorted({r['family'] for r in main})})
    else:
        main=list(rows.values())
        extra={}
    return dict(seal=pin,rows=rows,summary=group(main),**extra)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('stage',choices=['select','verify'])
    p.add_argument('data',type=Path)
    p.add_argument('selected',type=Path)
    p.add_argument('--jobs',type=int,default=4)
    p.add_argument('--stress',action='store_true')
    p.add_argument('--seal')
    args=p.parse_args()
    if args.stage=='select':
        ids=read(args.data/'ids.json') if args.stress else list('12345')
        select(args.data,ids,args.selected,args.jobs)
    else:
        print(json.dumps(verify(args.data,args.selected,args.seal,args.jobs,args.stress),sort_keys=True,indent=2))
