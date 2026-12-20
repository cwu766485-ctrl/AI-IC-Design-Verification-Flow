"""Post-seal joins only. Private answers are reduced to counts before export."""
from collections import Counter, defaultdict
from statistics import mean
from pathlib import Path
import csv
import json

from runtime.phase16 import read, digest
from tools.v12.transfer.score import static, require
from tools.v13.isolate import verify as old_seal
from tools.v14.isolate import validate, POLICY
from tools.v14.admit import fits, area
from tools.v14.fit import hit
from tools.v14.audit_ranking import audit as audit_scores

METRICS = ('pool','top200','top5','first','two','mrr')
ARMS = ('A0','A1','A2','A3','A4','A5','keep16','swap16','keep32','swap32',
        'keep128','swap128','keep256','swap256')


def table(path, rows):
    with path.open('x', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def groups(rows, keys):
    parts = defaultdict(list)
    for r in rows:
        parts[tuple(r[k] for k in keys)].append(r)
    return [(dict(zip(keys, k)), parts[k]) for k in sorted(parts)]


def counterfactual(data, target):
    p0 = set(map(tuple, data['p0']['spans']))
    strong = set(map(tuple, data['strong']))
    budget = data['log']['A0']['budget']
    single = full = replace = False
    sizes = []
    for batch in data['log']['A0']['batches']:
        keys = set(map(tuple, batch['spans']))
        candidates = [k for k in keys if hit(k,target)]
        if candidates:
            sizes.append(len(keys))
            single |= any(fits(p0 | {k},budget) for k in candidates)
            full |= fits(p0 | keys,budget)
    # Replacement regroups supported P0 and novel spans at their common priority.
    for batch in data['log']['A1']['batches']:
        keys = set(map(tuple,batch['spans']))
        if any(hit(k,target) for k in keys):
            replace |= fits(strong | keys,budget)
    return dict(single=single, whole=full, strong_only=replace, min_tie=min(sizes,default=0),
                unsupported=not sizes, single_exceeds=bool(sizes) and not single,
                group_exceeds=bool(sizes) and not full, prior_occupancy=full,
                stage=('unsupported' if not sizes else 'single_exceeds' if not single else
                       'group_exceeds' if not full else 'prior_occupancy'))


def check_history(data, old):
    baseline = old['arms']['contrast']
    result = data['arms']['A0']
    require(old['arms']['base']==data['p0'] and baseline['spans']==result['spans']
            and baseline['replies']==result['replies'] and
            baseline['audit']['groups']==result['audit']['groups'], 'historical ranking or E5 changed')
    a,b = [r['audit']['rejected'] for r in (baseline,result)]
    require(list(map(sorted,a))==list(map(sorted,b)), 'different rejected ties')
    return a!=b


def check_ledger(data, arm):
    info = data['log'][arm]
    p0 = set(map(tuple,data['p0']['spans']))
    group = p0 if info['retain'] or not data['binding'] else set(map(tuple,data['strong']))
    cap = info['budget']
    universe = {tuple(r['span']) for r in data['universe']}
    require(universe==p0|set(map(tuple,data['S']))|set(map(tuple,data['E'])), 'universe changed')
    if info['blocked']:
        require(not fits(group,cap) and arm not in data['arms'], 'wrong blocked status')
        return
    seen = set(group)
    last = None
    for batch in info['batches']:
        keys = set(map(tuple,batch['spans']))
        require(not keys & seen and len(keys)==len(batch['spans']) and
                (last is None or last<batch['priority']), 'split or repeated group')
        last = batch['priority']
        seen.update(keys)
        extra = len(area(keys)-area(group))
        left = [cap[0]-len(group),cap[1]-len(area(group))]
        flags = [name for name,n,m in zip(('count','lines'), (len(keys),extra),left) if n>m]
        require(batch['before']==left and batch['extra']==extra and batch['refused']==flags, 'wrong refusal')
        if not flags:
            group.update(keys)
    require(seen==universe and fits(group,cap) and group==set(map(tuple,data['arms'][arm]['spans'])),
            'admission drift')


def measure(data, target, arm):
    check_ledger(data, arm)
    log = data['log'][arm]
    row = data['arms'].get(arm)
    if row:
        m = static(row, target, True)
        replies = row['replies']
        require(not m['citation_errors'] and replies[0]['bytes']<=12000 and
                replies[1]['bytes']<=16000, 'citation or E5 budget error')
        refs = [tuple(c) for q in replies[:2] for c in q['citations']]
        spans = set(map(tuple,row['spans']))
        group = next((g['bounds'] for g in row['audit']['groups'] if hit(g['span'],target)),None)
        tie = group[1]-group[0]+1 if group else 0
        stage = ('delivered' if m['two'] else 'outside_pool' if not m['pool'] else
                 'ranking' if not m['top200'] else 'clipping_or_serialization' if any(
                     hit(k,target) and k[2]-k[1]>=16 for k in spans) else 'not_cited')
    else:
        m = dict.fromkeys((*METRICS,'count','group_end','physical','checks'),0)
        spans, refs, replies, tie, stage = set(), [], [], 0, 'BLOCKED'
    candidate_ties = [b for b in log['batches'] if any(hit(s,target) for s in b['spans'])]
    return dict(**{k:m[k] for k in METRICS}, group_end=m['group_end'], physical=m['physical'],
                tie_size=tie, min_pre_tie=min((len(b['spans']) for b in candidate_ties),default=0),
                any_tie_fits_empty=any(fits(b['spans'],log['budget']) for b in candidate_ties),
                stage=stage, blocked=log['blocked'], fallback=log['fallback'] or '',
                kept_p0=set(map(tuple,data['p0']['spans']))<=spans, admitted=len(spans),
                lines=len(area(spans)), cap=log['budget'][0], line_cap=log['budget'][1],
                checks=m['checks'], bytes=sum(q['bytes'] for q in replies[:2]),
                cites=len(refs), duplicates=len(refs)-len(set(refs)))


def load(o, old, name):
    historical = name in ('panel','dev')
    src = old/name if historical else o/'perturb' if name=='perturb' else o/'splits'/name
    if historical:
        old_seal(src,'5')
    dst = o/'admission'/name
    seal = validate(dst, src, o/'train/trained/fit/model.json')
    require(seal==read(dst/'receipt.json'), 'unsealed')
    perf = [read(dst/order/'perf.json') for order in ('forward','reverse')]
    model = read(o/'train/trained/fit/model.json')
    truth = read(src/'truth.json')
    require(truth.keys()==perf[0].keys(), 'scope mismatch')
    rows, lost, audit = [], [], Counter()
    numbers = {}
    for n,l in sorted(truth.items()):
        d = read(dst/'forward'/(n+'.json'))
        if historical:
            audit['refusal_order_only'] += check_history(d,read(src/'forward'/(n+'.json')))
            audit['historical_exact_delivery'] += 1
        vectors = audit_scores(d,model,l['target'])
        work = d['work']
        require(work['E']['nodes']<=1200 and work['E']['edges']<=6000 and
                max([len(r['proof'].get('path',())) for r in d['universe'] if r['proof']]+[0])<=20,
                'additional traversal exceeded')
        require(set(d['log'])==set(ARMS),'missing intervention')
        cohort = name if l['set']=='pilot' else l['set']
        pair = numbers.setdefault((cohort,l['pair']),len(numbers)+1)
        key = dict(cohort=cohort, family=l['family'], pair=pair, variant=l['variant'])
        item = {}
        for a in ARMS:
            m = measure(d,l['target'],a)
            item[a] = m
            times = [p[n] for p in perf]
            rows.append(dict(**key,arm=a,**m,**vectors,p0=len(d['p0']['spans']),
                             p0_hit=any(hit(k,l['target']) for k in d['p0']['spans']),
                             E=len(d['E']), S=len(d['S']), graph_edges=work['graph_edges'],
                             legacy_edges=sum(x['edges'] for x in work['S'].values()),
                             incremental_edges=work['E']['edges'], new_states=work['E']['nodes'],
                             truncated=work['E']['truncated'], dynamic_samples=len(d.get('dynamic',[])) if a=='A5' else 0,
                             analysis=mean(p['load']+p['arms'][a]['analysis'] for p in times),
                             serialization=mean(p['arms'][a]['serialization'] for p in times),
                             peak_kib=max(p['rss_kib'] for p in times)))
        if cohort=='panel' and l['variant']=='renamed' and not item['A0']['two']:
            require(not item['A0']['pool'],'lost after admission')
            lost.append(dict(**counterfactual(d,l['target']), **{a+'_'+k:item[a][k] for a in ARMS[:6]
                             for k in ('pool','two','blocked')}))
    return rows, lost, dict(**seal,**audit)


def paired(rows):
    pairs = []
    for key, inside in groups(rows,('cohort','family','pair','arm')):
        by = {r['variant']: r for r in inside}
        require(len(inside)==2 and set(by)=={'plain','renamed'}, 'incomplete pair')
        p,r = by['plain'],by['renamed']
        pairs.append(dict(**key, plain=p['two'], renamed=r['two'], both_miss=not (p['two'] or r['two']),
                          joint=all(p[k]==r[k] for k in ('pool','group_end','two')),
                          both_supported=bool(p['group_end'] and r['group_end']),
                          loss=int(p['two'])-int(r['two']), any_blocked=bool(p['blocked'] or r['blocked'])))
    return pairs


def summarize(rows):
    n = len(rows)
    blocked = sum(r['blocked'] for r in rows)
    rates = {k:mean(r[k] for r in rows) for k in METRICS}
    return dict(n=n, blocked=blocked, **rates, upper_two=rates['two']+blocked/n,
                two_hits=sum(r['two'] for r in rows), top5_hits=sum(r['top5'] for r in rows),
                missing_p0=sum(not r['kept_p0'] for r in rows), fallback=sum(bool(r['fallback']) for r in rows))


def costs(rows):
    count = sum(r['cites'] for r in rows)
    return dict(n=len(rows), **{k:sum(r[k] for r in rows) for k in (
        'admitted','lines','graph_edges','legacy_edges','incremental_edges','new_states','truncated',
        'analysis','serialization','bytes','checks','duplicates','cites')},
        duplicate_rate=sum(r['duplicates'] for r in rows)/max(1,count),
        peak_worker_kib=max(r['peak_kib'] for r in rows))


def ablations(rows):
    results = []
    for key, section in groups(rows,('cohort','variant')):
        for a,b in [('A0','A1'),('A0','A2'),('A1','A3'),('A2','A3'),('A3','A4'),('A3','A5')]:
            x,y = [{r['pair']:r for r in section if r['arm']==arm} for arm in (a,b)]
            require(x.keys()==y.keys(),'unpaired ablation')
            valid = [i for i in x if not (x[i]['blocked'] or y[i]['blocked'])]
            deltas = [int(y[i]['two']) - int(x[i]['two']) for i in valid]
            results.append(dict(**key, base=a, intervention=b, n=len(x), comparable=len(valid),
                          two_wins=deltas.count(1),two_losses=deltas.count(-1),
                          comparable_delta=mean(deltas) if deltas else None,
                          lower_delta=mean(y[i]['two'] - (x[i]['two'] or x[i]['blocked']) for i in x),
                          upper_delta=mean((y[i]['two'] or y[i]['blocked']) - x[i]['two'] for i in x),
                          **{k+'_delta':mean(y[i][k]-x[i][k] for i in valid) if valid else None
                             for k in ('pool','top5','mrr')}))
    return results


def decisions(rows, pairs):
    data = [r for r in rows if r['cohort']=='confirm']
    reg = read(POLICY)
    threshold = reg['selection']
    families = sorted({r['family'] for r in data})
    def delta(f, variant=None):
        part = [r for r in data if r['family']==f and (not variant or r['variant']==variant)]
        return (mean(r['two'] for r in part if r['arm']=='A4')-
                mean(r['two'] for r in part if r['arm']=='A3'))
    improvement = mean(delta(f) for f in families)
    plain = mean(delta(f,'plain') for f in families)
    better = sum(delta(f)>0 for f in families)
    time = {a:sum(r['analysis'] for r in data if r['arm']==a) for a in ARMS[:6]}
    ratio = time['A4']/time['A3']
    keep = (improvement>=threshold['two_delta'] and plain>=threshold['plain_delta']
            and better/len(families)>=threshold['fraction_better'] and ratio<=threshold['analysis_ratio'])
    learning = dict(macro_two_delta=improvement, plain_delta=plain, better_families=better, n=len(families),
                    analysis_ratio=ratio, seconds=time, keep=keep, two_ceiling=all(
                    r['two'] for r in data if r['arm']=='A3'))
    limits = reg['localization']
    verdicts = {}
    for a in ARMS[:6]:
        matches = [p for p in pairs if p['cohort']=='confirm' and p['arm']==a]
        v = {name:summarize([r for r in data if r['arm']==a and r['variant']==name])
             for name in ('plain','renamed')}
        joint = mean(p['joint'] for p in matches)
        gap = abs(v['plain']['pool']-v['renamed']['pool'])
        ok = (all(side[k]>=limits[k] for side in v.values() for k in ('pool','two','top5','mrr'))
              and joint>=limits['joint_agreement'] and gap<=limits['pool_gap']
              and not any(p['any_blocked'] for p in matches))
        verdicts[a] = dict(**v, joint=joint, pool_gap=gap, both_miss=sum(p['both_miss'] for p in matches),
                           meets_numeric_gates=ok, eligible_for_p0_protocol=a in ('A0','A2'))
    return learning, verdicts


def export(o, old, dest):
    rows, seals, lost = [], {}, []
    for part in ('panel','dev','perturb','train','validation','confirm'):
        r,l,seals[part] = load(o, old, part)
        rows.extend(r)
        lost.extend(l)
    require(len(lost)==24,'panel loss denominator')
    pairs = paired(rows)
    table(dest/'admission.csv',rows)
    table(dest/'paired.csv',pairs)
    table(dest/'ablation.csv',ablations(rows))
    table(dest/'lost24.csv',[dict(**k,n=len(g)) for k,g in groups(lost,tuple(lost[0]))])
    for cols,name,reduce in [(('cohort','arm','variant'),'cost',costs),
                             (('cohort','arm','variant'),'summary',summarize),
                             (('cohort','family','arm','variant'),'projects',summarize)]:
        table(dest/(name+'.csv'),[dict(**k,**reduce(g)) for k,g in groups(rows,cols)])
    macros=[]
    for key, batch in groups(rows, ('cohort','arm','variant')):
        by = {k['family']:summarize(g) for k,g in groups(batch, ('family',))}
        for omit in ['ALL',*sorted(by)]:
            subset = [s for family,s in by.items() if family!=omit]
            if subset:
                macros.append(dict(**key, omit=omit, families=len(subset),
                                   **{k:mean(g[k] for g in subset) for k in METRICS}))
    table(dest/'leave_one_out.csv',macros)
    ml, verdicts = decisions(rows,pairs)
    return dict(seals=seals, attempts=len(rows), packets=sum(s['count'] for s in seals.values()),
                exact_checks=sum(r['checks'] for r in rows),
                lost24={k:sum(r[k] for r in lost) for k in lost[0] if k not in ('min_tie','stage')},
                learning=ml, confirmation=verdicts)
