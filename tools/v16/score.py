"""Auditable, paired four-arm results. No model, RTL or external services are invoked."""
import argparse
import csv
from collections import defaultdict
from hashlib import sha256
from itertools import combinations_with_replacement
from math import factorial, prod, ceil, isfinite
from pathlib import Path
from statistics import median
import shutil
import tempfile

from tools.v14r2.spectrum import encoded
from tools.v14r2.isolation import save, digest
from tools.v14r5.packet import apply_answer, identity, sources
from tools.v15.trial_check import (audit_arm, check, data, integer, isolation,
                                   LIMITS, METRICS, read)
from tools.v16.trial import TASK

DOCS = Path(__file__).resolve().parents[2]/'docs/v1.6'
POLICY = read(DOCS/'protocol.json')
ORDER = {str(i):s for i,s in enumerate(POLICY['order'],1)}
PIN = 'ad39352fef77e9d8f792bb712292fb0ba4aed8a3f3eba3e49c8eb75f443891c0'
METRICS_4 = ('total','uncached','seconds','tools')
ARMS = 'ABCD'


def drop(a,b):
    return round(100*(a-b)/a,5) if a else None


def estimate(pairs, start, end):
    result = {'repair_percentage_points':round(100*sum(int(p[end]['passed'])-int(p[start]['passed'])
                                                       for p in pairs)/len(pairs),5)}
    for key in METRICS_4:
        result[key+'_pct'] = drop(sum(p[start][key] for p in pairs),sum(p[end][key] for p in pairs))
    return result


def interval(pairs,start,end):
    """Exact distribution of the paired empirical bootstrap, resampling whole projects."""
    n=len(pairs)
    dist=defaultdict(list)
    for ids in combinations_with_replacement(range(n),n):
        mult=factorial(n)//prod(factorial(ids.count(i)) for i in set(ids))
        for key,x in estimate([pairs[i] for i in ids],start,end).items():
            if x is not None:
                dist[key].extend([x]*mult)
    result={}
    for key in POLICY['minimum']:
        values=sorted(dist[key])
        count=len(values)
        result[key]={'lower':values[ceil(count*.025)-1] if count else None,
                     'upper':values[ceil(count*.975)-1] if count else None,
                     'undefined':n**n-count}
    return result


def compare(pairs,start,end):
    items=list(pairs.values())
    return dict(estimate=estimate(items,start,end),ci95=interval(items,start,end),
                without={k:estimate([r for i,r in pairs.items() if i!=k],start,end) for k in pairs},
                cheaper={k:sum(p[end][k]<p[start][k] for p in items) for k in METRICS_4},
                gained=sum(p[end]['passed'] and not p[start]['passed'] for p in items),
                lost=sum(p[start]['passed'] and not p[end]['passed'] for p in items),
                median={k:median(v) if (v:=[drop(p[start][k],p[end][k]) for p in items
                                             if p[start][k]]) else None for k in METRICS_4})


def summarize(rows, citation_errors, fixture_widths=False):
    check(integer(citation_errors),'citation count')
    check([r['case'] + r['arm'] for r in rows]==[i+a for i,s in ORDER.items() for a in s],
          'incomplete or reordered experiment')
    groups=defaultdict(dict)
    for row in rows:
        i,a=row['case'],row['arm']
        check(row['order']==ORDER[i] and row['repository']==POLICY['independent_faults'][int(i)-1].split('@')[0],
              'wrong project or order')
        check(all(integer(row[k]) for k in (*METRICS[:-1],'simulations')) and row['input']>0 and
              row['input']==row['uncached']+row['cached'] and row['total']==row['input']+row['output'],
              'bad usage')
        check(isfinite(row['seconds']) and row['seconds']>=0 and
              all(type(row[k]) is bool for k in ('passed','bound','eligible','isolated','by_fixture'))
              and integer(row['bad_quotes']) and integer(row['edits']) and row['bad_quotes']<=row['edits']
              and row['simulations']==1+int(row['bound']), 'bad budget')
        check(not row['eligible'] or (row['total']<=LIMITS['tokens'] and row['tools']<=LIMITS['tool_calls']
              and row['seconds']<=LIMITS['wall_seconds'] and row['simulations']<=LIMITS['simulations']),
              'misclassified budget')
        for side in ('public','extra'):
            result=row[side]
            check(integer(result['checked']) and type(result['passed']) is bool and
                  (result['failures'] is None or integer(result['failures']) and
                   result['failures']<=result['checked']) and
                  (not result['passed'] or result['failures']==0 and result['checked']>0),
                  'check result')
        check(row['by_fixture']==(row['bound'] and row['eligible'] and
              all(row[k]['passed'] for k in ('public','extra'))),'unverified pass')
        check(row['passed']==(row['by_fixture'] and row['widths']['public']==row['widths']['extra']),
              'frozen width result')
        groups[i][a]=dict(row,passed=row['by_fixture']) if fixture_widths else row
    totals={a:{k:sum(g[a][k] for g in groups.values()) for k in (*METRICS,'passed','simulations')}
            for a in ARMS}
    effects={a+'-to-'+b:compare(groups,a,b) for a,b in ('AD','AB','BC','CD','BD')}
    estimates=effects['A-to-D']['estimate']
    gates={k:(estimates[k] is not None and estimates[k]>=v) for k,v in POLICY['minimum'].items()}
    gates.update(no_budget_excess=all(r['eligible'] for r in rows),
                 no_detected_reference_errors=citation_errors==0 and not any(r['bad_quotes'] for r in rows),
                 isolation_checks=all(r['isolated'] for r in rows))
    return dict(totals=totals,effects=effects,gates=gates,met_all=all(gates.values()))


def registration(root, projects):
    from tools.v16.active import MODEL_SHA
    seal = read(root/'seal.json', PIN)
    check(set(seal) == {'plan.json','answer-schema.json',*(f'preflight-{i}.json' for i in ORDER)},
          'unexpected files in seal')
    for name,h in seal.items():
        read(root/name,h)
    plan = read(root/'plan.json')
    check(plan['order']==ORDER and plan['maximum']==24 and plan['per_arm']==LIMITS
          and plan['policy']==POLICY and plan['model_sha']==MODEL_SHA==digest(DOCS/'policy.json')
          and plan['common_prompt_sha']==sha256(TASK.encode()).hexdigest()
          and plan['coordinator']==digest(Path(__file__).with_name('trial.py')), 'trial drift')
    mapping = read(projects,plan['projects'])
    check(mapping.keys()==ORDER.keys(),'project count')
    for i,meta in mapping.items():
        repo,rev=POLICY['independent_faults'][int(i)-1].split('@')
        check(meta['repo']==repo and meta['fix'].startswith(rev),'incorrect project')
        pre=read(root/f'preflight-{i}.json')
        isolation(pre['isolation'])
        check(pre['original_equal'] and pre['mismatches']>0,'invalid control')
        for side in ('public','private'):
            bad,good=[pre['checks'][side+'_'+s] for s in ('original','fixed')]
            check(bad['checked']==good['checked'] and 0<bad['failures']<=bad['checked']
                  and good['failures']==0 and bad['width']==good['width'],'bad replay')
    return plan,mapping


def quoted_errors(folder, answer):
    lines={n:data(folder/n).decode().splitlines() for n in sources(read(folder/'case.json'))}
    return sum(not (edit['file'] in lines and type(edit['line']) is int and
                    1<=edit['line']<=len(lines[edit['file']]) and
                    lines[edit['file']][edit['line']-1].strip()==edit['before'])
               for edit in answer['edits'])


def binding(base,task,rec,pre):
    folder=base/'work/bundle/input'
    check(rec['public_inputs']=={f.name:digest(f) for f in folder.iterdir()},'input changed')
    tab=data(folder/'trace.tsv').decode().splitlines()[1:]
    vals=[tuple(int(k,16) for k in line.split('\t')[1:3]) for line in tab]
    bad=[k for k,(x,y) in enumerate(vals) if x!=y]
    check(len(tab)==pre['public'] and len(bad)==pre['mismatches'] and bad[0]==rec['first'],
          'common failure mismatch')
    x,y=vals[bad[0]]
    common=TASK.encode()+b'\n'+encoded(dict(checkpoints=len(tab),failures=len(bad),first=bad[0],
                                           observed=x,expected=y))
    raw=data(base/'private/prompt.txt')
    check(sha256(raw).hexdigest()==rec['prompt_sha'] and len(raw)==rec['prompt_bytes'],'prompt drift')
    if rec['arm']=='A':
        check(raw==common,'unexpected native prompt')
    else:
        expected=pre['contexts'][rec['arm']]
        check(raw.startswith(common+b'\n') and len(raw)==len(common)+1+expected['size']
              and sha256(raw[len(common)+1:]).hexdigest()==expected['brief_sha'],'treatment drift')
    answer=read(base/'private/answer.json')
    # The actual answer must coincide with the final provider message, not just the staged patch.
    import json
    messages=[e['item']['text'] for line in data(base/'private/events.jsonl').splitlines()
              if (e:=json.loads(line))['type']=='item.completed' and e['item']['type']=='agent_message']
    check(messages and json.loads(messages[-1])==answer,'answer drift')
    if rec['bound']:
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'copy'
            shutil.copytree(task/'public',target)
            check(apply_answer(target,answer)==rec['candidate']==identity(base/'public-check'),
                  'different patch')
        for side,src in [('public-check','public'),('extra','private')]:
            if side=='extra' and not rec['eligible']:
                continue
            check(identity(base/side)==rec['candidate'] and all(
                digest(base/side/n)==digest(task/src/n) for n in ('case.json','bench.sv')),
                'verification fixture drift')
    return len(answer['edits']),quoted_errors(task/'public',answer)


def per_fixture(rec, pre):
    """Retain the frozen decision and compute a separate width-aware sensitivity result."""
    frozen=rec['eligible'] and rec['bound'] and all(
        rec[k].get('failures')==0 and rec[k].get('width')==rec['width'] for k in ('public','extra'))
    check(frozen is rec['tests_pass'],'recorded verdict drift')
    return rec['eligible'] and rec['bound'] and all(
        rec[k].get('failures')==0 and rec[k].get('width')==pre['checks'][side+'_fixed']['width']
        for k,side in [('public','public'),('extra','private')])


def examine(root,plan,mapping,i,group,seen,times):
    task=root.parent/i
    pre=read(root/f'preflight-{i}.json')
    check(set(group)==set(ARMS),'missing arm')
    for name,h in plan['inputs'][i].items():
        check(digest(task/name)==h,'task input changed')
    for a in ORDER[i]:
        rec=group[a]
        # V1.5's independent validator compares outputs with each fixture's own width.
        # It receives an in-memory copy. The recorded decision is checked independently above.
        own=per_fixture(rec,pre)
        check('tests_pass' not in read(root/(i+a)/'receipt.json'),'ambiguous receipt')
        row=audit_arm(root,i+a,dict(rec,tests_pass=own),plan,pre,PIN,seen,times)
        edits,bad=binding(root/(i+a),task,rec,pre)
        row.update(order=ORDER[i],repository=mapping[i]['repo'],isolated=True,edits=edits,
                   bad_quotes=bad,by_fixture=own,passed=rec['tests_pass'],
                   widths={s:rec.get(s,{}).get('width') for s in ('public','extra')})
        yield row


def audit(root,plan,mapping):
    check(read(root/'started.json')==dict(max_attempts=24,seal=PIN),'start receipt')
    closed=read(root/'closed.json')
    check(closed.keys()==ORDER.keys(),'incomplete trial')
    for pattern in ('private/attempt.json','private/events.jsonl','receipt.json'):
        check({p.relative_to(root).parts[0] for p in root.glob('*/'+pattern)}==
              {i+a for i in ORDER for a in ARMS},'attempt count')
    seen,times=set(),[]
    rows=[row for i in ORDER for row in examine(root,plan,mapping,i,
          read(root/f'pair-{i}.json',closed[i]),seen,times)]
    check(len(seen)==24 and all(x<y for x,y in zip(times,times[1:])),'order/identity')
    return rows


def recount(rows,root):
    from tools.v16.transfer import aggregate
    transfer=read(DOCS/'transfer.json')
    fresh=[r for r in transfer['rows'] if r['batch']=='v16']
    check([r['case'] for r in fresh]==list(ORDER) and transfer['model']==digest(DOCS/'policy.json')
          and aggregate(fresh)==transfer['new'],'missing transfer audit')
    for r in fresh:
        path=root/('preflight-'+r['case']+'.json')
        check(r['preflight_sha']==digest(path),'different transfer inputs')
    for row in rows:
        pre=read(root/('preflight-'+row['case']+'.json'))
        for k,side in [('public','public'),('extra','private')]:
            fixed=pre['checks'][side+'_fixed']
            v=row[k]
            if v['checked']:
                check(row['bound'] and v['checked']==fixed['checked'] and
                      v['passed']==(v['failures']==0 and row['widths'][k]==fixed['width']),
                      'incorrect fixture verification')
    errors=sum(transfer['new'][a]['citation_errors'] for a in 'BCD')
    return dict(seal=PIN,rows=rows,brief_errors=errors,edit_errors=sum(r['bad_quotes'] for r in rows),
                primary=summarize(rows,errors),by_fixture=summarize(rows,errors,True))


def export_csv(rows,path):
    columns=['case','repository','arm','order','eligible','bound','passed','by_fixture',
             *METRICS,'preparation','prompt_bytes','simulations','edits','bad_quotes','isolated']
    with path.open('x',newline='') as out:
        writer=csv.writer(out,lineterminator='\n')
        sides=('public','extra')
        writer.writerow(columns+[s+'_'+k for s in sides for k in ('checked','failures','width')])
        for row in rows:
            writer.writerow([row[k] for k in columns]+[x for s in sides for x in
                (row[s]['checked'],row[s]['failures'],row['widths'][s])])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    arg=p.add_mutually_exclusive_group(required=True)
    arg.add_argument('--public',type=Path,help='verify the redacted report directory')
    arg.add_argument('--trial',type=Path,help='private original trial directory')
    p.add_argument('--out',type=Path)
    args=p.parse_args()
    if args.public:
        check(not args.out,'write not allowed')
        root=args.public
        registration(root,root/'projects.json')
        result=read(root/'comparison.json')
        check(recount(result['rows'],root)==result,'recount differs')
        with tempfile.TemporaryDirectory() as tmp:
            csv_out=Path(tmp)/'sessions.csv'
            export_csv(result['rows'],csv_out)
            check(data(csv_out)==data(root/'sessions.csv'),'table differs')
    else:
        check(args.out is not None,'missing export path')
        root=args.trial
        projects=root.parent/'export/projects.json'
        plan,mapping=registration(root,projects)
        result=recount(audit(root,plan,mapping),root)
        args.out.mkdir(mode=0o700,parents=True)
        for name in ['seal.json',*read(root/'seal.json')]:
            shutil.copyfile(root/name,args.out/name)
        shutil.copyfile(projects,args.out/'projects.json')
        save(args.out/'comparison.json',result)
        export_csv(result['rows'],args.out/'sessions.csv')
    print(len(result['rows']),'sessions recounted',result['primary']['gates'])


if __name__=='__main__':
    main()
