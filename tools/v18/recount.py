"""Read-only recount from redacted summaries. No simulator, DUT or model needed."""
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from collections import Counter

from tools.v17.stats import mapping, by_arm, compare, check, validate, HEX, number

DOC = Path(__file__).resolve().parents[2]/'docs/v1.8'
OFF = DOC/'offline'
ARMS = ('v17','expanded','guided')
POOLS = ('v17','union','without_guard','without_state','without_route')


def read(path):
    return json.loads(path.read_bytes())


def validate_case(row, uid, witnesses):
    if 'error' in row:
        check(len(row)==1 and row['error'],'worker error')
        return
    check(set(row['arms'])==set(ARMS) and set(row['coverage'])==set(POOLS),'missing arms')
    p=row['proxy']
    check(p['status'] in ('UNSUPPORTED','UNMATCHED','MATCHED') and all(
        number(p[k]) and p[k]<=n for k,n in [('single',192),('pairs',64),('checkpoints',48),
                                              ('baseline_checks',10),('invalid',p['single']+p['pairs'])]),
          'invalid proxy budget')
    if p['status']!='MATCHED':
        check(not (p['single'] or p['pairs']) and row['arms']['guided']==row['arms']['expanded'],
              'fallback drift')
    c=row['coverage']
    for item in c.values():
        check(c['v17']['size']<=item['size']<=c['union']['size']<=c['v17']['size']+1500,
              'pool size')
        sites=row['sites']
        check((sites is None and item['lines'] is None) or
              (number(sites) and sites>0 and number(item['lines']) and item['lines']<=sites),
              'reference sites')
        check(item['complete']==bool(sites and sites<=2 and item['lines']==sites),'coverage drift')
        if sites:
            check(c['v17']['lines']<=item['lines']<=c['union']['lines'],'non-nested coverage')
    selected={}
    for arm,item in row['arms'].items():
        validate(item,24,['private','stress'])
        check(item['attempts_paired']<=8 and item['attempts']-item['attempts_paired']<=16
              and 0<=item['invalid']<=item['attempts'],'trial stages')
        d=item['diagnostic']
        check((d['first']=='verified')==item['passed'],'outcome drift')
        if sites and sites<=2:
            check(d['exact_available']==c['v17' if arm=='v17' else 'union']['lines']
                  and 0<=d['exact_singles']<=d['exact_available'] and
                  (not d['exact_pair'] or d['exact_singles']==sites),'diagnostic drift')
        if item['selected']:
            h=item['selected']
            check(selected.setdefault(h,item['extra'])==item['extra'],'extra drift')
            w=witnesses[uid+'-'+arm]
            check(w['tree']==item['tree'] and len(w['channels'])==item['sites']
                  and all(ch and set(ch)<={'v17','guard','state','route'} for ch in w['channels']),
                  'unbound witness')
            check(len(w['leaves'])==(w['different_files'] if item['passed'] else 0),'leaf scope')
            for leaf in w['leaves']:
                if leaf['status']=='UNSUPPORTED':
                    continue
                check(leaf['vectors']==1<<leaf['inputs'] and 0<leaf['inputs']<=18
                      and 0<=leaf['differences']<=leaf['vectors'] and
                      leaf['status']==('ALL_BINARY_INPUTS' if not leaf['differences']
                                       else 'DIFFERENT_OR_UNKNOWN'),'leaf verdict')
    check(len(selected)==row['unique_selected'] and
          1<=row['public_runs']<=1+sum(a['attempts'] for a in row['arms'].values()),'cost')


def summarize(report,groups,proof):
    paired,pairs=mapping(groups)
    rows=report['rows']
    check(report['fixtures']==['private','stress'] and HEX.fullmatch(report['pin'])
          and proof['pin']==report['pin'] and set(rows)=={i for _,ids in pairs.values() for i in ids},
          'wrong cohort')
    witnesses=proof['rows']
    check(set(witnesses)=={i+'-'+k for i,r in rows.items() for k,v in r.get('arms',{}).items()
                           if v['selected']},'wrong witnesses')
    for i,r in rows.items():
        validate_case(r,i,witnesses)
    good=[r for r in rows.values() if 'error' not in r]
    def count(pred):
        return sum(all('error' not in rows[i] and pred(i,rows[i]) for i in ids)
                   for _,ids in pairs.values())
    result=dict(n=len(pairs),clusters=len({f for f,_ in pairs.values()}),entrants=len(rows),
        errors=len(rows)-len(good), exact_complete={k:count(lambda i,r:r['coverage'][k]['complete'])
                                                  for k in POOLS},
        vocabulary_rows={k:sum(r['coverage'][k]['size'] for r in good) for k in POOLS},
        shared_public_runs=sum(r['public_runs'] for r in good),
        additional_runs=4*sum(r['unique_selected'] for r in good),
        proxy_status=dict(Counter(r['proxy']['status'] for r in good)),
        local_evaluations={k:sum(r['proxy'][k] for r in good)
                           for k in ('single','pairs','invalid','baseline_checks')})
    arms,flags={},{}
    for arm in ARMS:
        stats,bits=by_arm(arm,pairs,paired,rows)
        stats['exact_attempted']=count(lambda i,r:r['arms'][arm]['diagnostic']['exact_pair'])
        stats['verified_with_new_edit']=count(lambda i,r:r['arms'][arm]['passed'] and
            any('v17' not in ch for ch in witnesses[i+'-'+arm]['channels']))
        stats['invalid_attempts']=sum(r['arms'][arm]['invalid'] for r in good)
        stats['stage_by_representation']=dict(Counter(r['arms'][arm]['diagnostic']['first'] for r in good))
        arms[arm],flags[arm]=stats,bits
    result['arms']=arms
    result['guided_vs']={k:compare(pairs,flags['guided'],flags[k]) for k in ('v17','expanded')}
    if paired:
        sizes={r['id']:r['sites'] for r in groups}
        check(all(sizes[i]==r['sites'] for i,r in rows.items() if 'error' not in r),'sites drift')
        result['by_sites']={}
        for n in sorted(set(sizes.values())):
            subset=[k for k,(_,ids) in pairs.items() if all(sizes[i]==n for i in ids)]
            result['by_sites'][str(n)]=dict(n=len(subset),**{a:sum(flags[a][k] for k in subset) for a in ARMS})
        check(sum(v['n'] for v in result['by_sites'].values())==len(pairs),'split pair')
    return result


def recount():
    cohort=read(DOC/'cohorts.json')
    pins=read(OFF/'pins.json')
    check(set(pins)=={'dev','syn','upstream'} and len(cohort['checks'])==5 and
          all(x['status']=='PASS' and not x['blocking'] and not x['review']
              for x in cohort['checks'].values()),'independence')
    out=StringIO()
    writer=csv.writer(out,lineterminator='\n')
    writer.writerow(['group','lineage','pair','variant','id','arm','reference_lines','pool',
        'exact_full','attempts','invalid','status','verified','first','channels','proxy'])
    summaries={}
    for g,n in [('dev',32),('syn',24),('upstream',3)]:
        report=read(OFF/(g+'.json'))
        proof=read(OFF/(g+'-witness.json'))
        groups=cohort['groups'][g]
        check(len(groups)==n and report['pin']==pins[g],'scope drift')
        if g=='dev':
            baseline=read(DOC.parent/'v1.7/offline/syn.json')['rows']
            check(set(baseline)==set(report['rows']), 'development cohort drift')
            for uid,r in report['rows'].items():
                old=baseline[uid]['arms']['joint_24']
                current=r['arms']['v17']
                check(all(current[k]==v for k,v in old.items() if k!='kinds'), 'V1.7 replay drift')
        if g=='upstream':
            check(groups=={i:p['repo'] for i,p in cohort['projects'].items()} and
                  all(p['kind']=='natural' for p in cohort['projects'].values()),'project map')
        summaries[g]=summarize(report,groups,proof)
        paired,pairs=mapping(groups)
        for pid,(family,ids) in pairs.items():
            for i,uid in enumerate(ids):
                r=report['rows'][uid]
                for arm in ARMS:
                    prefix=[g,family,pid,('named','anonymous')[i] if paired else 'original',uid,arm]
                    if 'error' in r:
                        writer.writerow(prefix+['','','','','','ERROR',0,r['error'],'',''])
                        continue
                    a=r['arms'][arm]
                    c=r['coverage']['v17' if arm=='v17' else 'union']
                    ch=proof['rows'].get(uid+'-'+arm,{}).get('channels',[])
                    writer.writerow(prefix+[r['sites'],c['size'],int(c['complete']),a['attempts'],
                        a['invalid'],a['status'],int(a['passed']),a['diagnostic']['first'],
                        '|'.join('+'.join(v) for v in ch),r['proxy']['status']])
    return summaries,out.getvalue()


def main():
    for line in (DOC/'freeze.sha256').read_text().splitlines():
        h,file=line.split()
        check(sha256((DOC.parents[1]/file).read_bytes()).hexdigest()==h,'frozen method drift')
    summaries,csv_text=recount()
    check(summaries==read(OFF/'summary.json') and csv_text==(OFF/'cases.csv').read_text(),'summary drift')
    for g,r in summaries.items():
        print(g, r['n'], {a:s['passed'] for a,s in r['arms'].items()})


if __name__=='__main__':
    main()
