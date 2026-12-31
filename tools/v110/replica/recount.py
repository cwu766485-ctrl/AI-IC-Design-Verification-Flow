"""Offline recount. Never combine a targeted challenge and an upstream defect."""
from collections import Counter
import csv
import hashlib
import io
import json

from tools.v17.stats import check,compare,mapping,number
from tools.v110.recount import DOC,is_hash,read,validate_row

ROOT=DOC/'replica'
VERSION='1f265b5edd67148653978c37f298c8a6abb72963'
LIMITS=dict(legacy24=24,rebuild24=24,legacy192=192,rebuild192=192)
STUDIES={
    'revisited':(('a','b'),None,0),
    'natural':(('c','d'),'independence',148),
    'injected':(('inject',),'injection-audit',154),
    'local':(('e','f'),'local-audit',157),
    'phase':(('phase',),'phase-audit',None),
}


def hash_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ledger(key,pins,folder):
    ticket=read(folder/(key+'-preflight.json'))
    seal_path=folder/(key+'-seal.json')
    seal=read(seal_path)
    batch=read(folder/(key+'.json'))
    rows=batch['rows']
    check(hash_file(seal_path)==pins[key]==batch['pin'] and seal['source']==VERSION
          and all(is_hash(d) for d in [seal['worker'],seal['code'],*seal['decisions'].values()])
          and batch['fixtures']==['private','stress'],'unbound ledger')
    check(rows.keys()==seal['decisions'].keys()==ticket['checks'].keys()==ticket['projects'].keys(),
          'incomplete ledger')
    names={}
    for uid,row in rows.items():
        pre=ticket['checks'][uid]
        names[uid]=ticket['projects'][uid]['repo']
        validate_row(row,LIMITS)
        if pre['profile']=='blocked':
            check(row=={'error':'PREFLIGHT_BLOCKED'},'blocked sample removed')
            continue
        check(pre['probe_agreement'] is True and set(pre['checks'])=={'public','private','stress'}
              and all(0<r['original_errors']<=r['points'] and r['fixed_errors']==0
                      for r in pre['checks'].values()),'controls')
        if 'error' in row:
            continue
        check(row['profile']==pre['profile'],'profile')
        for side in ('legacy','rebuild'):
            short=row['arms'][side+'24']
            long=row['arms'][side+'192']
            if 'error' in short or 'error' in long:
                check(short==long,'asymmetric generator error')
            else:
                check(short['trials']==long['trials'][:short['attempts']],'non-nested comparison')
    return rows,names


def study(tag,keys,audit,prior,folder,pins,writer):
    cases,names={},{}
    for key in keys:
        data,ids=ledger(key,pins,folder)
        check(not set(ids)&set(names),'duplicate id')
        cases.update(data)
        names.update(ids)
    n=len(names)
    check(len({r.split('/')[0].casefold() for r in names.values()})==n,'repeated owner')
    if audit:
        receipt=read(folder/(audit+'.json'))
        checks=receipt['checks']
        counts=checks['history']['counts']
        check(len(checks)==1+n*(n-1)//2 and all(r['status']=='PASS'
              and not r['review'] and not r['blocking'] for r in checks.values())
              and receipt['ownership']['status']=='PASS' and not receipt['ownership']['findings']
              and counts['development']==prior and counts['test_clusters']==counts['test_owners']==n
              and names=={i:x['repo'] for i,x in receipt['projects'].items()},'independence')
    _,pairs=mapping(names)
    scores,flags={},{}
    for arm in LIMITS:
        attempts,selected,wrong=0,0,0
        states=Counter()
        flags[arm]={}
        for uid,repo in sorted(names.items()):
            row=cases[uid]
            data=row.get('arms',{}).get(arm,{})
            status=data.get('status',data.get('error',row.get('error','ERROR')))
            ok=data.get('passed',False)
            flags[arm][uid]=ok
            states[status]+=1
            selected+=status=='UNIQUE'
            wrong+=status=='UNIQUE' and not ok
            attempts+=data.get('attempts',0)
            writer.writerow([tag,repo,uid,arm,data.get('attempts',0),status,data.get('public_passes',0),
                             data.get('kind',''),int(ok),data.get('selected','')])
        scores[arm]=dict(passed=sum(flags[arm].values()),attempts=attempts,
                         status=dict(states),selected=selected,rejected_on_extra=wrong)
    deltas={}
    for cap in ('24','192'):
        delta=compare(pairs,flags['rebuild'+cap],flags['legacy'+cap])
        signal=delta['wins']>=2 and delta['losses']==0 and delta['min_leave_one_family_out_pp']>0
        delta.update(distributed_gain=signal,passes_sign_test=delta['family_sign']['exact_two_sided_p']<.05)
        deltas[cap]=delta
    return dict(n=n,errors=sum('error' in x for x in cases.values()),arms=scores,
                unique_public_runs=sum(r.get('public_runs',0) for r in cases.values()),
                comparison=deltas)


def robustness(folder):
    extra=read(folder/'robustness.json')
    status={}
    for key in ('a','b'):
        batch=read(folder/(key+'.json'))['rows']
        selections={uid:{arm:d['selected'] for arm,d in r['arms'].items() if d.get('selected')}
                    for uid,r in batch.items()}
        check(set(extra[key])=={uid for uid,arms in selections.items() if arms},'omitted stress replay')
        for uid,item in extra[key].items():
            choices=selections[uid]
            check(item['selected']==choices and len(item['rows'])==4
                  and len({r['bench'] for r in item['rows']})==4,'stress scope')
            for idx,run in enumerate(item['rows']):
                obs=run['observations']
                check(run['index']==idx and is_hash(run['bench']) and number(run['points'])
                      and set(obs)=={'parent','upstream',*choices.values()}
                      and len({r['width'] for r in obs.values()})==1
                      and all(number(o['errors']) and o['errors']<=run['points']
                              and is_hash(o['sha256']) and (o['errors']==0)==(
                              o['sha256']==obs['upstream']['sha256']) for o in obs.values())
                      and obs['upstream']['errors']==0,'transfer controls')
            status[uid]={arm:dict(passed=sum(r['observations'][h]['errors']==0 for r in item['rows']),
                 mismatches=sum(r['observations'][h]['errors'] for r in item['rows']),
                 points=sum(r['points'] for r in item['rows'])) for arm,h in choices.items()}
    return status


def recount(folder=ROOT):
    out=io.StringIO()
    writer=csv.writer(out,lineterminator='\n')
    writer.writerow(['study','project','id','arm','attempts','status','public_passes',
                     'method','verified','selection_sha256'])
    pins=read(folder/'pins.json')
    summary={}
    for tag,(keys,audit,prior) in STUDIES.items():
        if tag=='phase':
            prior=157+summary['local']['n']
        summary[tag]=study(tag,keys,audit,prior,folder,pins,writer)
    check(set(pins)=={k for keys,_,_ in STUDIES.values() for k in keys},'unregistered scope')
    return dict(studies=summary,post_hoc=robustness(folder),sha256={k:hash_file(folder/(k+'.json')) for k in pins}),out.getvalue()


if __name__=='__main__':
    result,csv_text=recount()
    check(result==read(ROOT/'summary.json') and csv_text==(ROOT/'cases.csv').read_text(),'totals drift')
    print(json.dumps({k:{a:v['passed'] for a,v in s['arms'].items()}
                     for k,s in result['studies'].items()},sort_keys=True))
