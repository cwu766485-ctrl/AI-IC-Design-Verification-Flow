"""Aggregate the precommitted one-shot panels. No model calls or deployment path."""
from collections import Counter, defaultdict
import argparse
import json
from pathlib import Path
from statistics import mean

from runtime.phase16 import digest, read
from tools.v12.transfer.score import require, static
from tools.v13.advantage import plan
from tools.v13.audit import validate_sim
from tools.v13.isolate import verify

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / 'configs/v1.3'
POLICY = read(CONFIG / 'closure.json')
LIMITS = read(CONFIG / 'challenge.json')['gates']
VARIANTS = POLICY['panel']['variants']
ARMS = ('base', 'matched', 'full', 'contrast')


def validate_scope(labels, name):
    """No empty runs, selected subsets, paired replacements or pooled stress rows."""
    expected = POLICY['panel']
    if name == 'panel':
        sizes = {'panel': (expected['families'], expected['sites_per_family'])}
    else:
        sizes = {'fresh': tuple(POLICY['development']['fresh'])}
        sizes.update({f'stress{k}': (1, 1) for k in POLICY['development']['stress']})
    pairs = defaultdict(dict)
    sites = defaultdict(set)
    for n, row in labels.items():
        cohort, family = row['set'], row['family']
        pair = pairs[cohort, row['pair']]
        v = row['variant']
        require(v in VARIANTS and v not in pair and cohort in sizes, 'unexpected sample')
        pair[v] = n
        if v == 'plain':
            sites[cohort, family].add(row['target'])
    for pair in pairs.values():
        require(set(pair) == set(VARIANTS), 'unpaired')
        require(len({(labels[n]['target'], labels[n]['family']) for n in pair.values()}) == 1,
                'inconsistent pair')
    for cohort, (families, per_family) in sizes.items():
        counts = [len(s) for (c, f), s in sites.items() if c == cohort]
        require(counts == [per_family] * families and
                sum(c == cohort for c, p in pairs) == families * per_family, 'incomplete cohort')
    return pairs


def measurements(data, label):
    arms = data['arms']
    require(set(arms) == set(ARMS), 'missing arm')
    fallback = data.get('fallback', False)
    if fallback:
        require(all(r == arms['base'] for r in arms.values()), 'fallback drift')
    else:
        require(data['work']['nodes'] <= 1200 and data['work']['edges'] <= 6000, 'traversal limit')
    base = set(map(tuple, arms['base']['spans']))
    if label['set'].startswith('stress'):
        require(len(base) >= int(label['set'][6:]), 'stress size')

    def size(spans):
        return len({(p, i) for p, a, b in spans for i in range(a,b+1)})

    lines = size(base)
    result = {}
    for name, arm in arms.items():
        ids = set(map(tuple, arm['spans']))
        require(base <= ids and len(ids)*5 <= len(base)*6 and size(ids)*5 <= lines*6, 'budget')
        z = static(arm, label['target'], name != 'base')
        first, second, _ = arm['replies']
        require(not z['citation_errors'] and first['bytes'] <= 12000 and second['bytes'] <= 16000, 'delivery')
        result[name] = z
    result.update(fallback=fallback, truncated=data.get('work', {}).get('truncated', False),
                  proposed=any(g['peer_count'] for g in arms['contrast']['audit']['groups']) if not fallback else False,
                  order=[(s,p['priority']) for s,p in zip(data.get('stream',[]),data.get('proofs',[]),strict=True)],
                  delivered_order=arms['contrast']['spans'], family=label['family'])
    return result


def summarize(rows):
    result = dict(n=len(rows), **{k:sum(r[k] for r in rows) for k in ('fallback','truncated','proposed')})
    for arm in ARMS:
        metrics = {k:sum(r[arm][k] for r in rows) for k in ('pool','top5','first','two','checks')}
        metrics['mrr'] = mean(r[arm]['mrr'] for r in rows)
        result[arm] = metrics
    for m in ('pool','top5','two'):
        result[m+'_gains'] = sum(r['contrast'][m] and not r['full'][m] for r in rows)
        result[m+'_losses'] = sum(r['full'][m] and not r['contrast'][m] for r in rows)
    return result


def metrics_ok(summary):
    n = summary['n']
    z = summary['contrast']
    return (n > 0 and not summary['two_losses'] and z['mrr'] >= LIMITS['mrr']
            and all(z[k] >= n*LIMITS[k] for k in ('pool','top5','two')))


def evaluate(root, oracle, name):
    receipt = verify(root, stage='5')
    for path, sha in read(CONFIG/'cohorts.json')[name].items():
        require(digest(root/path) == sha == digest(oracle/path), 'unregistered cohort')
    truth = read(root/'truth.json')
    pairs = validate_scope(truth, name)
    rows = {}
    for n, label in truth.items():
        validate_sim(oracle, n, label)
        rows[n] = measurements(read(root/'forward'/(n+'.json')), label)
    results = {}
    for cohort in sorted({c for c,p in pairs}):
        cases = [p for (c, key), p in pairs.items() if c == cohort]
        groups = {v:[rows[p[v]] for p in cases] for v in VARIANTS}
        summary = {v:summarize(g) for v,g in groups.items()}
        eq = Counter()
        for a,b in zip(groups['plain'], groups['renamed'], strict=True):
            for k in ('order','delivered_order'):
                eq[k] += int(a[k] == b[k])
            for k in ('pool','top5','two'):
                eq[k] += int(a['contrast'][k] == b['contrast'][k])
        gap = abs(summary['plain']['contrast']['pool']-summary['renamed']['contrast']['pool'])/len(cases)
        passed = (all(metrics_ok(s) for s in summary.values()) and gap <= LIMITS['absolute_pool_gap']
                  and eq['order'] == len(cases))
        info = dict(pairs=len(cases), agreement=dict(eq), pool_gap=gap, by_name=summary)
        if not cohort.startswith('stress'):
            info['passed'] = passed
            families = sorted({r['family'] for r in groups['plain']})
            info['family'] = {f:{v:summarize([r for r in g if r['family']==f]) for v,g in groups.items()}
                              for f in families}
            info['leave_one_family_out_two_delta'] = {
                f:{v:mean(int(r['contrast']['two']) - int(r['full']['two']) for r in g if r['family']!=f)
                   for v,g in groups.items()} for f in families}
        results[cohort] = info
    return dict(predictions=receipt['predictions'], preflight=receipt['preflight'],
                citation_errors=0, budget_errors=0, results=results)


def close(dev, old, panel):
    d = evaluate(dev, old, 'dev')
    p = evaluate(panel, panel, 'panel')
    passed = d['results']['fresh']['passed'] and p['results']['panel']['passed']
    return dict(schema='v1.3-closure', development=d, transfer=p, synthetic_gate='PASS' if passed else 'FAIL',
                agent=plan(), independent_generalization='NOT_RUN', overall='INCOMPLETE', default_changed=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('dev','old','panel','output'):
        parser.add_argument('--'+arg, type=Path, required=True)
    args = parser.parse_args()
    result = close(args.dev, args.old, args.panel)
    with args.output.open('x') as out:
        json.dump(result, out, indent=2, allow_nan=False)
        out.write('\n')
