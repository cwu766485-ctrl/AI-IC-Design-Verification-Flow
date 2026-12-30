"""Score sealed predictions only. No mechanism to rerank, resample or replace a case."""
import argparse
from collections import Counter, defaultdict
import csv
from pathlib import Path
from statistics import mean, median

from tools.v14r3.agent import POLICY, digest, encoded, read, require, save
from tools.v14r3.validation import receipt

ARMS = ('S', 'X1', 'R1', 'X8', 'R8', 'X32', 'R32')


def rank(groups, target):
    return min((g['tail'] for g in groups for path, lo, hi in g['spans']
                if path == 'unit.sv' and lo <= target <= hi), default=0)


def hit(r):
    return 0 < r <= 5


def outcome(pred, checks, label):
    report = pred['report']
    target = label['target']
    ranks = pred['ranks']
    evidence = report.get('evidence')
    extra = checks['possible']
    require((report['status'] == 'HYPOTHESIS') == bool(evidence), 'advice mismatch')
    issued = evidence['trial_sha256'] if evidence else None
    regressions = sum('error' not in r and r['recovered'] > 0 and r['regressed'] > 0
                      for r in pred['probes'])
    return dict(status=report['status'], reason=report.get('reason', ''),
                public=report.get('checkpoints', 0), failed=report.get('failed', ''),
                extra=len(label['hidden_expected']), extra_original=checks['original']['extra'].get('misses','error'),
                review=checks['positive']['status'], attempts=report['attempts'],
                invalid=report.get('invalid', 0), mixed=regressions,
                pool=report.get('pool', 0), total=report.get('total_spans', 0),
                probed=int(any(r['edit']['line'] == target for r in pred['probes'])),
                plausible=len(extra), extra_pass=sum(r['extra'].get('misses') == 0 for r in extra.values()),
                issued=int(bool(evidence)), exact=int(bool(evidence) and evidence['edit']['line'] == target),
                confirmed=int(bool(issued) and extra[issued]['extra'].get('misses') == 0),
                **{arm:rank(ranks.get(arm, []), target) for arm in ARMS})


def stats(rows):
    n = len(rows)
    def total(k):
        return sum(r[k] for r in rows)

    metrics = {}
    for a in ARMS:
        metrics[a] = dict(top1=sum(r[a] == 1 for r in rows), top5=sum(hit(r[a]) for r in rows),
                          mrr=mean(1/r[a] if r[a] else 0 for r in rows))
    return dict(n=n, arms=metrics, pool=sum(bool(r['S']) for r in rows),
                precision=total('exact')/total('issued') if total('issued') else None,
                coverage=total('issued')/n, joint=total('joint'),
                gain=sum(hit(r['R32']) and not hit(r['S']) for r in rows),
                loss=sum(hit(r['S']) and not hit(r['R32']) for r in rows),
                review_pass=sum(r['review'] == 'PUBLIC_PASS' for r in rows),
                reasons=dict(Counter(r['reason'] or r['status'] for r in rows)),
                empty_public=sum(not r['failed'] for r in rows),
                no_extra_failure=sum(r['extra_original'] == 0 for r in rows),
                **{k:total(k) for k in ('issued','exact','confirmed','plausible','extra_pass',
                                       'attempts','invalid','mixed','probed','public','extra')})


def gate(sides, families):
    # Each family contributes one value per presentation. No weighting by checkpoints.
    require(set(sides) == {'plain', 'renamed'}, 'missing side')
    macro = {}
    tests = {}
    for side, totals in sides.items():
        groups = [a[side] for a in families.values()]
        top = {k:mean(g['arms'][k]['top5']/g['n'] for g in groups) for k in ARMS}
        mrr = mean(g['arms']['R32']['mrr'] for g in groups)
        pool = mean(g['pool']/g['n'] for g in groups)
        macro[side] = dict(top5=top, mrr=mrr, pool=pool)
        tests[side] = dict(gain=top['R32'] > top['S'],
            nondecline=all(g['arms']['R32']['top5'] >= g['arms']['S']['top5'] for g in groups),
            top5=top['R32'] >= .8, mrr=mrr >= .6, pool=pool >= .9,
            precision=(totals['precision'] or 0) >= .9, coverage=totals['coverage'] >= .25,
            validation=totals['issued'] == totals['confirmed'], joint=totals['joint'] == totals['n'])
    return dict(macro=macro, tests=tests,
                verdict='PASS' if all(all(s.values()) for s in tests.values()) else 'FAIL')


def agreement(left, right):
    def signature(pred):
        report = pred['report']
        edit = report.get('evidence', {}).get('edit', {})
        return (pred['ranks'], report['status'], report.get('reason'), edit.get('line'), edit.get('kind'))
    return signature(left) == signature(right)


def export(trial, validation, out):
    seal = receipt(trial, validation)
    require(seal == read(validation/'receipt.json'), 'validation drift')
    labels = read(trial/'labels.json')
    pairs = defaultdict(dict)
    for k, label in labels.items():
        peers = pairs[label['group'], label['family'], label['pair']]
        require(label['variant'] not in peers, 'duplicate presentation')
        peers[label['variant']] = k
    rows = []
    for index, ((group, family, _), keys) in enumerate(sorted(pairs.items()), 1):
        require(set(keys) == ({'plain'} if group == 'history' else {'plain','renamed'}), 'unpaired')
        preds = {s:read(trial/'forward'/k/'result.json') for s, k in keys.items()}
        joint = int(agreement(preds['plain'], preds['renamed'])) if len(keys) == 2 else 0
        for variant, key in sorted(keys.items()):
            replay = read(validation/key/'validation.json')
            data = outcome(preds[variant], replay, labels[key])
            timings = {s:read(trial/s/key/'receipt.json')['elapsed_seconds'] for s in ('forward','reverse')}
            timings['review'] = read(validation/key/'review/receipt.json')['elapsed_seconds']
            rows.append(dict(group=group, family=family, pair=index, variant=variant, joint=joint,
                        **data, summary_bytes=len(encoded(preds[variant]['report'])),
                        **{k+'_seconds':round(v,6) for k, v in timings.items()}))
    cohorts = {}
    for group in sorted({r['group'] for r in rows}):
        subset = [r for r in rows if r['group'] == group]
        def by_side(batch):
            return {s:stats([r for r in batch if r['variant'] == s])
                    for s in sorted({r['variant'] for r in batch})}
        sides = by_side(subset)
        families = {f:by_side([r for r in subset if r['family'] == f])
                    for f in sorted({r['family'] for r in subset})}
        decision = gate(sides, families) if group != 'history' else dict(verdict='DESCRIPTIVE_ONLY')
        cohorts[group] = dict(sides=sides, families=families, **decision)
    cost = {k:dict(median=median(r[k] for r in rows), maximum=max(r[k] for r in rows))
            for k in ('summary_bytes','forward_seconds','reverse_seconds','review_seconds','attempts')}
    out.mkdir(parents=True, mode=0o700)
    with (out/'cases.csv').open('x', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    save(out/'results.json', dict(cohorts=cohorts, cost=cost, agent_advantage='NOT_RUN'))
    save(out/'receipts.json', dict(**seal, scorer=digest(Path(__file__)),
         cases=digest(out/'cases.csv'), results=digest(out/'results.json')))
    for path in (POLICY, trial/'lock.json'):
        (out/path.name).write_bytes(path.read_bytes())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('trial', 'validation', 'out'):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    export(args.trial.resolve(), args.validation.resolve(), args.out.resolve())
