"""Evaluation-side join. Never import this module inside an inference worker."""
from collections import Counter, defaultdict
import csv
from statistics import mean

from runtime.evidence.evidence_store import EvidenceStore
from tools.v14r2 import advantage, panel, public_ip
from tools.v14r2.freeze import COHORTS, verify_lock
from tools.v14r2.isolation import POLICY, digest, encoded, read, require, save, validate

ARMS = 'SFCH'
METRICS = 'pool top5 first two mrr'.split()
LIMITS = read(POLICY)['limits']


def audit_packet(store, packet, limit):
    require(len(encoded(packet)) <= limit, 'byte overrun')
    spans = []
    for item in packet['items']:
        ref = item['source']
        key = (ref['path'], ref['start_line'], ref['end_line'])
        require(key[0] == 'unit.sv', 'foreign source')
        ident = store.add_span(*key)
        require(ident == item['id'] and store.resolve(ident) == ref, 'unverified citation')
        spans.append((*key, item['tail']))
    return spans


def audit_arm(store, arm, pool):
    """Replay atomic admission and check the actual two packets against the ledger."""
    count, lines, seen, pending = 0, set(), set(), []
    for group in arm['groups']:
        spans = [tuple(s) for s in group['spans']]
        require(spans and len(set(spans)) == len(spans) and not seen.intersection(spans),
                'duplicate span')
        seen.update(spans)
        added = set()
        for name, lo, hi in spans:
            require(name == 'unit.sv', 'unregistered source')
            store.add_span(name, lo, hi)
            added.update(range(lo, hi+1))
        if (count + len(spans) <= LIMITS['candidates'] and
                len(lines | added) <= LIMITS['unique_lines']):
            count += len(spans)
            lines |= added
            require(group['tail'] == count, 'wrong tie boundary')
            pending.append([(*s, count) for s in spans])
        else:
            require(group['tail'] is None, 'over budget')
    require(seen == pool, 'candidate loss')
    delivered = []
    for packet, limit in zip(arm['packets'], LIMITS['packet_bytes'], strict=True):
        spans = audit_packet(store, packet, limit)
        delivered.append(spans)
        pos = 0
        while pos < len(spans):
            require(pending and spans[pos:pos+len(pending[0])] == pending[0], 'split or reordered tie')
            pos += len(pending.pop(0))
    return delivered, count, len(lines)


def covers(span, target):
    return span[1] <= target <= span[2]


def score(folder, result, target):
    store = EvidenceStore(folder)
    compact = result['compact']
    require(result['route'] == ('EVIDENCE' if compact else 'NATIVE'), 'inconsistent route')
    advice = []
    size = 0
    if compact:
        size = len(encoded(dict(route=result['route'], status=result['status'], evidence=compact)))
        require(size <= LIMITS['compact_bytes'] and result['status'] == 'CONTRAST'
                and min(compact['failed'], compact['passed']) >= 2, 'invalid advice')
        advice = audit_packet(store, compact, LIMITS['compact_bytes'])
        first = next(g for g in result['arms']['H']['groups'] if g['tail'])
        require(advice and len(advice) <= 5 and advice == [(*s, len(advice)) for s in first['spans']]
                and all(x['support']['bit_rate'] or x['support']['contrast']
                        for x in compact['items']), 'unqualified leader')
    pool = {tuple(e['span']) for e in result.get('evidence', [])}
    rows = {}
    require(set(result['arms']) == (set() if result['status'] in ('UNSUPPORTED', 'NO_FAILURE')
                                    else set(ARMS)), 'missing arms')
    for label in ARMS:
        arm = result['arms'].get(label)
        packets, count, lines, rank, sizes = [[], []], 0, 0, 0, [0, 0]
        if arm:
            packets, count, lines = audit_arm(store, arm, pool)
            rank = min((g['tail'] for g in arm['groups'] if g['tail']
                        and any(covers(s, target) for s in g['spans'])), default=0)
            sizes = [len(encoded(p)) for p in arm['packets']]
        sent = [any(covers(s, target) for s in p) for p in packets]
        rows[label] = dict(candidates=count, lines=lines, rank=rank, pool=int(bool(rank)),
                           top5=int(1 <= rank <= 5), mrr=1/rank if rank else 0,
                           first=int(sent[0]), two=int(any(sent)), refs=sum(map(len, packets)),
                           first_bytes=sizes[0], second_bytes=sizes[1])
    return rows, dict(routed=int(bool(compact)), hit=int(any(covers(s,target) for s in advice)),
                      compact_bytes=size, compact_refs=len(advice))


def aggregate(rows):
    require(rows, 'empty group')
    return dict(n=len(rows), **{metric:mean(r[metric] for r in rows) for metric in METRICS})


def summarize(rows):
    by_pair = defaultdict(dict)
    for row in rows:
        pair = by_pair[row['pair']]
        require(row['variant'] not in pair, 'duplicate rendering')
        pair[row['variant']] = row
    require(all(set(pair) == {'plain','renamed'} for pair in by_pair.values()), 'incomplete pair')
    def signature(row):
        return row['pool'], row['rank'], row['two']
    joint = mean(signature(p['plain']) == signature(p['renamed']) for p in by_pair.values())
    variants = {v:aggregate([r for r in rows if r['variant'] == v]) for v in ('plain','renamed')}
    families = {f:aggregate([r for r in rows if r['family'] == f])
                for f in sorted({r['family'] for r in rows})}
    return dict(micro=aggregate(rows), variants=variants, families=families,
                macro={m:mean(group[m] for group in families.values()) for m in METRICS},
                joint_agreement=joint, pool_gap=abs(variants['plain']['pool']-variants['renamed']['pool']))


def decision(rows, summaries):
    thresholds = read(POLICY)['thresholds']
    base, new = summaries['S'], summaries['H']
    misses = []
    if new['macro']['top5'] <= base['macro']['top5']:
        misses.append('no_macro_improvement')
    for metric in ('pool','two','top5','mrr'):
        if any(v[metric] < thresholds[metric] for v in new['variants'].values()):
            misses.append(metric)
    if new['joint_agreement'] < thresholds['joint_agreement'] or new['pool_gap'] > thresholds['pool_gap']:
        misses.append('renaming')
    differences = []
    for family in new['families']:
        for variant in new['variants']:
            group = [r for r in rows if r['family'] == family and r['variant'] == variant]
            sides = {a:{r['pair']:r for r in group if r['arm'] == a} for a in ARMS}
            for a,b in ('SF','FC','CH','SH'):
                left, right = sides[a], sides[b]
                require(left.keys() == right.keys(), 'unmatched intervention')
                delta = dict(family=family, variant=variant, change=a+b, n=len(left))
                for metric in ('top5','two'):
                    diff = [right[i][metric]-left[i][metric] for i in left]
                    delta[metric+'_wins'] = diff.count(1)
                    delta[metric+'_losses'] = diff.count(-1)
                    if a+b == 'SH' and sum(diff)<0:
                        misses.append(f'{family}.{variant}.{metric}')
                differences.append(delta)
    return dict(status='FAIL' if misses else 'PASS', misses=misses,
                delta_macro_top5=new['macro']['top5']-base['macro']['top5']), differences


def cohort(root, name):
    src, rank = root/name, root/('rank-'+name)
    receipt = validate(src/'public', rank)
    require(receipt == read(rank/'receipt.json'), 'prediction receipt changed')
    generation = {'panel':panel, 'public_ip':public_ip}[name].verify(src)
    truth = read(src/'truth.json')
    available = {key for key, t in truth.items() if t['status'] != 'INVALID'}
    require(available == read(rank/'inputs.json')['packets'].keys(), 'wrong denominator')
    pairs = {p:i for i,p in enumerate(sorted({x['pair'] for x in truth.values()}),1)}
    rows, routes = [], []
    for key, value in sorted(truth.items()):
        result = (read(rank/'forward'/(key+'.json')) if key in available else
                  dict(arms={}, status='UNSUPPORTED', route='NATIVE', compact=None))
        metrics, route = score(src/'public'/key, result, value['target'])
        meta = dict(cohort=name, family=value['family'], pair=pairs[value['pair']],
                    variant=value['variant'], trigger=value['status'], status=result['status'])
        # Descriptive diagnostics only. The target is connected after sealing predictions.
        if route['routed']:
            leader = result['compact']['items'][0]
            route.update(lead_bit_hits=leader['support']['bit_rate'],
                         lead_contrast=leader['support']['contrast'])
        else:
            route.update(lead_bit_hits=None, lead_contrast=None)
        routes.append(dict(**meta, **route))
        rows.extend(dict(**meta, arm=arm, **measures) for arm,measures in metrics.items())
    summary = {a:summarize([r for r in rows if r['arm']==a]) for a in ARMS}
    verdict, diffs = decision(rows, summary)
    timings = [row for order in ('forward','reverse')
               for row in read(rank/order/'timings.json').values()]
    sent = sum(r['routed'] for r in routes)
    hits = sum(r['hit'] for r in routes)
    return dict(generation=generation, inference=receipt, arms=summary, verdict=verdict,
                statuses=dict(Counter(r['status'] for r in routes)),
                advice=dict(sent=sent, hits=hits, missed_when_sent=sent-hits, abstained=len(routes)-sent,
                            precision=hits/sent if sent else None, recall=hits/len(routes)),
                paired_advice_agreement=mean(len({(r['routed'], r['hit']) for r in routes
                                                if r['pair']==i}) == 1 for i in pairs.values()),
                citations_checked=sum(row['refs'] for row in rows)+sum(r['compact_refs'] for r in routes),
                worker=dict(mean_seconds=mean(t['seconds'] for t in timings),
                            peak_kib=max(t['peak_kib'] for t in timings))), rows, routes, diffs


def table(path, rows):
    with path.open('x', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def export(root, dest):
    verify_lock(root)
    dest.mkdir(parents=True, mode=0o700)
    reports, cases, routes, changes = {}, [], [], []
    for name in COHORTS:
        report, rows, policy, diffs = cohort(root, name)
        reports[name] = report
        cases.extend(rows)
        routes.extend(policy)
        changes.extend(dict(cohort=name, **d) for d in diffs)
    verify_lock(root)
    save(dest/'results.json', dict(freeze_sha256=digest(root/'frozen.json'), cohorts=reports,
                                  gate='PASS' if all(r['verdict']['status']=='PASS' for r in reports.values())
                                  else 'FAIL', direct_codex='NOT_RUN', default_changed=False))
    save(dest/'comparison.json', advantage.report())
    save(dest/'protocol.json', read(POLICY))
    save(dest/'frozen.json', read(root/'frozen.json'))
    table(dest/'cases.csv', cases)
    table(dest/'routes.csv', routes)
    table(dest/'changes.csv', changes)
    return reports
