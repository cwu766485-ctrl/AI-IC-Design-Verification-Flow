"""Third post-freeze panel. This evaluator does not generate, rank or modify any decision."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import shutil
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import read, digest
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import identity, measure, packet
from tools.v161 import stress
from tools.v161.repair import apply_answer

MANIFEST='e6b9710a9853969670b3eb480670244e5fc5af83f4b00cdbea4e092ff66dc864'
SELECTION='f20a8d3746c36456b6c1a2c3a5d59afa943f5d4e7d855a08a7daa400e32891bb'
RESULTS='1cbccf1c8df28b4a4570405e4a110016fe65e9054adef633fff13feb32299b58'
PANEL='462eca92dccfc281ee0f04064a4816f1c66bcee3122a8b5f69bd46d55b04618f'
PLANS=('encounter','structure','guided')


def fingerprint(obj):
    return sha256(encoded(obj)).hexdigest()


def panel():
    rows=[(1,(197*i+23)%256) for i in range(256)]
    rows.extend((int(k<16),v) for v in (0,255,127,128,1,254,85,170) for k in range(32))
    rng=Random(161031)
    rows.extend((rng.randrange(2),rng.randrange(256)) for _ in range(512))
    require(fingerprint(rows)==PANEL,'stimulus drift')
    return rows


def group(decision,prior):
    require(set(decision['choices'])==set(prior)==set(PLANS),'incomplete comparison')
    grouped={}
    for name,choice in decision['choices'].items():
        ids=choice['tried']
        require(len(set(ids))==len(ids)<=24,'candidate budget')
        passed=[k for k in ids if decision['candidates'][str(k)]['result']['status']=='PASS']
        require(passed==choice['passing'] and len(passed)==prior[name]['public']
                and next(iter(passed),None)==prior[name]['first']==choice['first'],'changed choices')
        for k in passed:
            item=decision['candidates'][str(k)]
            require(item['result']['mismatches']==0,'false pass')
            group=grouped.setdefault(item['result']['tree'],dict(edit=item['edit'],plans=[]))
            require(group['edit']==item['edit'],'ambiguous tree')
            if name not in group['plans']:
                group['plans'].append(name)
    require(set(grouped)=={i['result']['tree'] for i in decision['candidates'].values()
                           if i['result']['status']=='PASS'},'unaccounted pass')
    return grouped


def run(folder,oracle):
    vals,width=measure(folder)
    require(len(vals)==len(oracle)==1024 and width==8,'invalid observation')
    count=sum(x!=y for x,y in zip(vals,oracle,strict=True))
    return dict(failures=count,observed=fingerprint(vals))


def check_one(job):
    source,record,decision,prior=job
    public=source/'public'
    require(packet(public)==decision['inputs'],'public input drift')
    grouped=group(decision,prior['results'])
    with TemporaryDirectory() as directory:
        root=Path(directory)
        raw=root/'input'
        shutil.copytree(public,raw)
        case=read(raw/'case.json')
        vectors=panel()
        require(all(vectors!=stress.inputs(record['family'],v) for v in (True,False)),'repeat panel')
        case['expected']=stress.expected(record['family'],vectors)
        (raw/'case.json').write_bytes(encoded(case))
        (raw/'bench.sv').write_text(stress.testbench(case['top'],vectors))
        report={k:record[k] for k in ('id','pair','variant','family')}
        report.update(patches=[],fault=run(raw,case['expected']))
        for i,(tree,patch) in enumerate(grouped.items()):
            work=root/f'edit{i}'
            shutil.copytree(raw,work)
            check=apply_answer(work,dict(root_cause='Frozen candidate replay',edits=[patch['edit']]))
            require(check==tree==identity(work),'candidate drift')
            report['patches'].append(dict(plans=patch['plans'],tree=tree,**run(work,case['expected'])))
        # All frozen edits have now been reconstructed and tested, without reference RTL.
        clean=root/'reference'
        shutil.copytree(raw,clean)
        for fn in case['files']:
            shutil.copyfile(source/'private/rtl'/fn,clean/fn)
        report['clean']=run(clean,case['expected'])
        require(report['clean']['failures']==0,'inconsistent oracle')
        clean_files=[(clean/f).read_bytes() for f in case['files']]
        names={}
        if record['variant']=='anonymous':
            original=stress.rtl(record['family'],0)[0]
            names={v:k for k,v in stress.aliases(''.join(original),record['family']).items()}
            require([stress.rename(f.decode(),names) for f in clean_files]==original,'alias drift')
        for i,patch in enumerate(report['patches']):
            edit=grouped[patch['tree']]['edit']
            files=[(root/f'edit{i}'/f).read_bytes() for f in case['files']]
            patch.update(exact=files==clean_files,site=(edit['file'],edit['line'])==(record['file'],record['line']),
                         normalized=fingerprint([stress.rename(f.decode(),names) for f in files]))
        require(packet(public)==decision['inputs'],'mutation during evaluation')
        return report


def summarize(reports):
    pairs={}
    for row in reports:
        pairs.setdefault(row['pair'],{})[row['variant']]=row
    require(len(pairs)==24 and len(reports)==48 and
            all(set(p)=={'named','anonymous'} for p in pairs.values()),'pair mismatch')
    def info(row,name):
        return sorted((x['normalized'],x['observed'],x['site'],x['exact'],x['failures'])
                      for x in row['patches'] if name in x['plans'])
    def tally(items):
        return dict(candidates=len(items),site=sum(x['site'] for x in items),
                    exact=sum(x['exact'] for x in items),passed=sum(not x['failures'] for x in items))
    summary={}
    for name in PLANS:
        summary[name]=dict(same_pairs=sum(info(p['named'],name)==info(p['anonymous'],name)
                                         for p in pairs.values()))
        for variant in ('named','anonymous'):
            selected=[x for row in reports if row['variant']==variant
                      for x in row['patches'] if name in x['plans']]
            summary[name][variant]=tally(selected)
    all_edits=[x for row in reports for x in row['patches']]
    return dict(original_failed=sum(bool(row['fault']['failures']) for row in reports),
                distinct=tally(all_edits),simulations=len(all_edits)+len(reports)*2,strategies=summary)


def verify(data,selected,scores,jobs):
    require(digest(data/'manifest.json')==MANIFEST and digest(selected/'seal.json')==SELECTION
            and digest(scores)==RESULTS,'unregistered trial')
    manifest=read(data/'manifest.json')
    seal=read(selected/'seal.json')
    old=read(scores)
    require(old['seal']==SELECTION and set(seal)=={r['id'] for r in manifest}==set(old['rows'])
            and len(manifest)==len(seal)==48,'sample mismatch')
    specs=[]
    for m in manifest:
        i=m['id']
        src=selected/(i+'.json')
        require(digest(src)==seal[i],'decision drift')
        specs.append((data/i,m,read(src),old['rows'][i]))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results=list(pool.map(check_one,specs))
    return dict(manifest=MANIFEST,selection=SELECTION,heldback=RESULTS,panel=PANEL,
                summary=summarize(results),rows=results)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for item in ('data','selected','scores'):
        cli.add_argument(item,type=Path)
    cli.add_argument('--jobs',type=int,default=4,choices=range(1,9))
    opts=cli.parse_args()
    print(json.dumps(verify(opts.data,opts.selected,opts.scores,opts.jobs),sort_keys=True,indent=2))
