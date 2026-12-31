"""Read-only recount of sealed V1.7 outcomes. No solver or simulation dependencies."""
import argparse
from collections import Counter, defaultdict
import json
from math import comb
from pathlib import Path
import re

ARMS = {24: ('legacy', 'single', 'static', 'joint'), 72: ('single', 'static', 'joint')}
KEYS = {f'{arm}_{cap}': cap for cap, names in ARMS.items() for arm in names}
HEX = re.compile('[0-9a-f]{64}')


def check(condition, why):
    if not condition:
        raise ValueError(why)


def number(value):
    return type(value) is int and value >= 0


def text(value):
    return isinstance(value, str) and bool(value.strip())


def mapping(groups):
    """Return one cluster per design lineage and one ID per representation."""
    if isinstance(groups, dict):
        check(groups and all(text(i) and text(repo) for i, repo in groups.items()), 'bad project map')
        return False, {i: (repo, (i,)) for i, repo in groups.items()}
    check(isinstance(groups, list) and groups, 'missing manifest')
    lineage, copies, ids = {}, defaultdict(dict), set()
    for item in groups:
        uid, family, pair, variant = (item[k] for k in ('id','family','pair','variant'))
        check(all(text(v) for v in (uid,family,pair)) and uid not in ids, 'duplicate or missing id')
        ids.add(uid)
        check(variant in ('named','anonymous') and variant not in copies[pair], 'duplicate variant')
        check(lineage.setdefault(pair, family) == family, 'pair crosses families')
        copies[pair][variant] = uid
    check(all(len(v)==2 for v in copies.values()), 'missing variant')
    return True, {k:(lineage[k], (v['named'], v['anonymous'])) for k,v in copies.items()}


def exact_sign(wins, losses):
    """Exact two-sided null of equally likely directions, dropping tied clusters."""
    n = wins + losses
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(wins,losses)+1)) / (2**n))


def validate(item, cap, fixtures):
    n = item['attempts']
    check(number(n) and n <= cap and number(item['attempts_paired'])
          and item['attempts_paired'] <= n, 'attempt budget')
    status = item['status']
    check(status in ('UNKNOWN','AMBIGUOUS','UNIQUE') and type(item['passed']) is bool, 'bad verdict')
    count = item['public_passes']
    check(number(count) and count <= n and ((count == 0) == (status == 'UNKNOWN'))
          and (status != 'AMBIGUOUS' or count >= 2), 'public verdict')
    if status != 'UNIQUE':
        check(item['selected'] is None and not item['passed'] and 'extra' not in item,
              'unverified selection')
        return
    check(text(item['selected']) and HEX.fullmatch(item['selected']) and number(item['sites'])
          and number(item['files']) and 1 <= item['files'] <= item['sites'] <= 2
          and (item['sites'] != 2 or item['attempts_paired'] > 0), 'selection metadata')
    extra = item['extra']
    check(extra.keys() == set(fixtures), 'missing fixture')
    for test in extra.values():
        check(type(test['passed']) is bool, 'invalid fixture')
        if 'error' in test:
            check(not test['passed'] and text(test['error']), 'failed measurement')
        else:
            check(number(test['checked']) and number(test['original_failed'])
                  and 0 < test['original_failed'] <= test['checked']
                  and number(test['mismatches']) and test['mismatches'] <= test['checked']
                  and number(test['width']) and test['width'] > 0
                  and (not test['passed'] or test['mismatches']==0), 'invalid extra')
    check(item['passed'] == all(v['passed'] for v in extra.values()), 'hidden verdict')


def validate_rows(report, ids):
    rows, fixtures = report['rows'], report['fixtures']
    check(HEX.fullmatch(report['pin']) and rows.keys() == ids, 'scope drift')
    check(fixtures in (['private'], ['private','stress']), 'fixture scope')
    for row in rows.values():
        if 'error' in row:
            check(text(row['error']) and 'arms' not in row, 'ambiguous worker error')
            continue
        check(row['arms'].keys() == KEYS.keys(), 'missing or additional arm')
        selected = {}
        for k, item in row['arms'].items():
            validate(item, KEYS[k], fixtures)
            if k.startswith(('legacy_', 'single_')):
                check(item['attempts_paired']==0, 'unexpected paired edit')
            if item['selected'] is not None:
                h = item['selected']
                check(selected.setdefault(h, item['extra']) == item['extra'], 'shared result drift')
        check(number(row['public_runs']) and row['public_runs'] >= 1
              and number(row['unique_selected']) and row['unique_selected']==len(selected),
              'simulation accounting')


def by_arm(key, pairs, paired, rows):
    strict = {}
    family = defaultdict(lambda: {'n':0, 'passed':0})
    tally, status = Counter(), Counter()
    for pair, (label, ids) in pairs.items():
        flags = []
        for uid in ids:
            row = rows[uid]
            if 'error' in row:
                status['ERROR'] += 1
                flags.append(False)
                continue
            item = row['arms'][key]
            flags.append(item['passed'])
            status[item['status']] += 1
            tally['attempts'] += item['attempts']
            tally['attempts_paired'] += item['attempts_paired']
            tally['verified_representations'] += int(item['passed'])
            tally['rejected_on_extra'] += int(item['status']=='UNIQUE' and not item['passed'])
            if item['passed']:
                tally['verified_two_site'] += int(item['sites']==2)
                tally['verified_cross_file'] += int(item['files']==2)
        strict[pair] = all(flags)
        family[label]['n'] += 1
        family[label]['passed'] += int(strict[pair])
        if paired:
            tally['named'] += int(flags[0])
            tally['anonymous'] += int(flags[1])
            tally['discordant'] += int(flags[0] != flags[1])
    for val in family.values():
        val['rate'] = val['passed']/val['n']
    result = dict(n=len(strict), passed=sum(strict.values()), rate=sum(strict.values())/len(strict),
                  family_macro_rate=sum(v['rate'] for v in family.values())/len(family),
                  families=dict(family), statuses=dict(status),
                  raw={k:tally[k] for k in ('attempts','attempts_paired','verified_representations',
                                             'rejected_on_extra','verified_two_site','verified_cross_file')})
    if paired:
        result['naming'] = {k:tally[k] for k in ('named','anonymous','discordant')}
    return result, strict


def compare(pairs, joint, baseline):
    """Paired outcomes are counted once, direction tests once per independent lineage."""
    diff = {k:int(joint[k])-int(baseline[k]) for k in pairs}
    sums, sizes = Counter(), Counter()
    for k, (family, _) in pairs.items():
        sums[family] += diff[k]
        sizes[family] += 1
    n, gain = len(diff), sum(diff.values())
    wins = sum(x>0 for x in sums.values())
    losses = sum(x<0 for x in sums.values())
    macro = sum(sums[k]/sizes[k] for k in sizes)
    leave = {k:100*(gain-sums[k])/(n-sizes[k]) for k in sizes if n>sizes[k]}
    return dict(wins=sum(x>0 for x in diff.values()), ties=sum(x==0 for x in diff.values()),
                losses=sum(x<0 for x in diff.values()), gain_pp=100*gain/n,
                family_macro_gain_pp=100*macro/len(sizes), family_gain_counts=dict(sums),
                family_sign=dict(wins=wins, losses=losses, ties=len(sums)-wins-losses,
                                 exact_two_sided_p=exact_sign(wins,losses)),
                leave_one_family_out_pp=leave, min_leave_one_family_out_pp=min(leave.values(),default=None))


def summarize(report, groups):
    paired, pairs = mapping(groups)
    validate_rows(report, {uid for _, ids in pairs.values() for uid in ids})
    rows = report['rows']
    errors = {uid:r['error'] for uid,r in rows.items() if 'error' in r}
    measured = [r for r in rows.values() if 'error' not in r]
    runs = sum(r['public_runs'] for r in measured)
    selected = sum(r['unique_selected'] for r in measured)
    cost = dict(complete=not errors, public_runs_including_original=runs, originals=len(measured),
                unique_selected=selected, evaluator_runs=2*len(report['fixtures'])*selected)
    out = dict(pin=report['pin'], fixtures=report['fixtures'], paired=paired, n=len(pairs),
               representations=len(rows), families=len({v[0] for v in pairs.values()}),
               worker_errors=errors, shared_cost=cost)
    for cap, names in ARMS.items():
        arms, flags = {}, {}
        for arm in names:
            arms[arm], flags[arm] = by_arm(f'{arm}_{cap}', pairs, paired, rows)
        comparisons = {arm:compare(pairs, flags['joint'], flags[arm]) for arm in names if arm!='joint'}
        out['primary' if cap==24 else 'diagnostic_72'] = dict(cap=cap, arms=arms, joint_vs=comparisons)
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('scores',type=Path)
    p.add_argument('mapping',type=Path)
    args = p.parse_args()
    stats = summarize(json.loads(args.scores.read_text()), json.loads(args.mapping.read_text()))
    print(json.dumps(stats,indent=2,sort_keys=True,allow_nan=False))


if __name__=='__main__':
    main()
