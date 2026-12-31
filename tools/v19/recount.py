"""Recount the published V1.9 ledger, without RTL, model access or EDA tools."""
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path

from tools.v17.stats import HEX, check, compare, mapping, number, text

DOC = Path(__file__).resolve().parents[2] / 'docs/v1.9'
ARMS = ('v18', 'symbolic', 'blocks')


def read(path):
    return json.loads(path.read_bytes())


def is_hash(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def validate_arm(arm, cache, selections, reference):
    if 'error' in arm:
        check(arm == {'error': arm['error'], 'passed': False} and text(arm['error']), 'arm error')
        return
    trials = arm['trials']
    check(number(arm['attempts']) and len(trials) == arm['attempts'] <= 24
          and len({t['hash'] for t in trials}) == len(trials), 'attempt scope')
    check(number(arm['blocked']) and number(arm['proxy_pairs']) and arm['proxy_pairs'] <= 64,
          'arm budget')
    for t in trials:
        check(is_hash(t['hash']) and text(t['kind']) and number(t['files']) and number(t['lines'])
              and 1 <= t['files'] <= t['lines'] <= 8, 'trial identity')
        check(text(t['status']) and number(t['simulations'])
              and t['simulations'] == int(t['status'] != 'REJECTED')
              and (is_hash(t['tree']) if t['simulations'] else t['tree'] is None), 'simulation')
        if t['status'] in ('PASS', 'FAIL'):
            check(number(t['errors']) and (t['errors'] == 0) == (t['status'] == 'PASS'), 'errors')
        else:
            check(t['errors'] is None, 'invalid observation')
        # The same edit can have different provenance in different arms.
        shared = {k:v for k,v in t.items() if k != 'kind'}
        check(cache.setdefault(t['hash'], shared) == shared, 'shared trial drift')
    passing = [t for t in trials if t['status'] == 'PASS']
    minimum = min((t['lines'] for t in passing), default=None)
    best = [t for t in passing if t['lines'] == minimum]
    status = 'UNKNOWN' if not best else 'UNIQUE' if len(best) == 1 else 'AMBIGUOUS'
    check(number(arm['public_passes']) and arm['public_passes'] == len(passing)
          and status == arm['status'] and type(arm['passed']) is bool, 'public verdict')
    if status != 'UNIQUE':
        check(arm['selected'] is None and 'extra' not in arm and not arm['passed'], 'abstention')
        return
    winner = best[0]
    check(arm['selected'] == winner['hash'] and all(arm[k] == winner[k] for k in ('tree','lines','kind'))
          and arm['identical_to_upstream'] is (arm['tree'] == reference), 'winner')
    extra = arm['extra']
    check(set(extra) == {'private','stress'} and selections.setdefault(arm['selected'], extra) == extra,
          'extra fixture scope')
    for run in extra.values():
        check(type(run['passed']) is bool, 'fixture verdict')
        if 'error' in run:
            check(text(run['error']) and not run['passed'], 'fixture error')
        else:
            check(is_hash(run['outcomes']) and number(run['width']) and run['width'] > 0
                  and number(run['checked']) and number(run['original_failed'])
                  and 0 < run['original_failed'] <= run['checked'] and number(run['mismatches'])
                  and run['mismatches'] <= run['checked'] and (not run['passed'] or run['mismatches'] == 0),
                  'extra observation')
    check(arm['passed'] == all(x['passed'] for x in extra.values()), 'verified verdict')


def validate_row(row):
    if 'error' in row:
        check(set(row) == {'error'} and text(row['error']), 'worker error')
        return
    check(set(row['arms']) == set(ARMS) and is_hash(row['reference_tree'])
          and number(row['reference_files_changed']) and row['reference_files_changed'] > 0, 'arm scope')
    check(all(number(v) and v <= 160 for v in row['generation'].values())
          and number(row['proxy']['single']) and row['proxy']['single'] <= 192
          and number(row['proxy']['fit']) and row['proxy']['fit'] <= 10, 'proposal budget')
    cache, selections = {}, {}
    for key in ARMS:
        validate_arm(row['arms'][key], cache, selections, row['reference_tree'])
    check(row['public_runs'] == 1 + sum(t['simulations'] for t in cache.values())
          and row['unique_selected'] == len(selections), 'cache accounting')


def summarize(name, groups, rows, writer):
    paired, pairs = mapping(groups)
    ids = {i for _, ids in pairs.values() for i in ids}
    check(set(rows) == ids, 'cohort scope')
    for row in rows.values():
        validate_row(row)
    scores, flags = {}, {}
    for arm in ARMS:
        outcome = {}
        statuses, counts = Counter(), Counter()
        for key,(family, copies) in sorted(pairs.items()):
            ok = []
            for uid in copies:
                row = rows[uid]
                item = row.get('arms', {}).get(arm, {})
                status = item.get('status','ERROR')
                statuses[status] += 1
                ok.append(item.get('passed',False))
                counts['attempts'] += item.get('attempts',0)
                counts['invalid'] += sum(t['status'] not in ('PASS','FAIL') for t in item.get('trials',[]))
                counts['verified'] += ok[-1]
                counts['rejected_on_extra'] += status == 'UNIQUE' and not ok[-1]
                writer.writerow([name, family, key, uid, arm, item.get('attempts',0), status,
                                 item.get('kind',''), item.get('lines',''), int(ok[-1]),
                                 item.get('selected',''), item.get('error',row.get('error',''))])
            outcome[key] = all(ok)
            if paired:
                counts['named'] += ok[0]
                counts['anonymous'] += ok[1]
                counts['discordant'] += ok[0] != ok[1]
        flags[arm] = outcome
        scores[arm] = dict(n=len(pairs), passed=sum(outcome.values()), rate=sum(outcome.values())/len(pairs),
                           status=dict(statuses), representations=dict(counts))
    return dict(arms=scores, unique_public_runs=sum(r.get('public_runs',0) for r in rows.values()),
                comparisons={f'{a}_vs_{b}':compare(pairs,flags[a],flags[b])
                             for a,b in (('blocks','v18'), ('symbolic','v18'), ('blocks','symbolic'))})


def check_diagnostics(doc, rows):
    folder = doc/'offline'
    sweep = read(folder/'configurations.json')
    invalid = read(folder/'configurations-invalid.json')
    case = rows[sweep['project']]
    check(sweep['post_hoc'] is True and sweep['trees']['selected'] == case['arms']['blocks']['tree']
          and sweep['trees']['historical'] == case['reference_tree']
          and sweep['protocol'] == hashlib.sha256((doc/'configurations.txt').read_bytes()).hexdigest()
          and all(sweep[k] == invalid[k] for k in ('project','trees','protocol','post_hoc')), 'sweep binding')
    expected = {(w, m) for w in (*range(3,34),63,64,65) for m in (0,1)}
    for old, new in zip(invalid['rows'], sweep['rows'], strict=True):
        w, direction = new['width'], new['msb_first']
        check((w, direction) in expected and new['representable'] is (w-1 < 1 << (w-2).bit_length())
              and all(new[k] == old[k] for k in ('checkpoints','width','msb_first','representable'))
              and old['results'].keys() == new['results'].keys() == {'parent','selected','historical'}
              and all(not a['passed'] and a['error']=='ValueError' for a in old['results'].values()),
              'sweep cohort')
        expected.remove((w,direction))
        for result in new['results'].values():
            check(is_hash(result['trace']) and number(result['errors']) and result['errors'] <= new['checkpoints']
                  and result['passed'] is (result['errors'] == 0), 'configuration observation')
    check(not expected, 'missing configuration')
    for label, fits in [('fits',True), ('too_narrow',False)]:
        part = [r for r in sweep['rows'] if r['representable'] is fits]
        results = [r['results'] for r in part]
        check(sweep['groups'][label] == dict(configurations=len(part),
              checkpoints=sum(r['checkpoints'] for r in part),
              passes={k:sum(v[k]['passed'] for v in results) for k in sweep['trees']},
              same_selected_historical=sum(v['selected']['trace']==v['historical']['trace'] for v in results)),
              'sweep totals')
    inv = read(folder/'inventory.json')
    reach = read(folder/'reach.json')
    check(inv['rows'].keys() == (reach['a'] | reach['b']).keys() == rows.keys()
          and inv['new_patch_simulations'] == 0 and inv['original_observations'] == len(rows), 'inventory')
    totals = Counter()
    for uid, row in rows.items():
        diag = (reach['a'] | reach['b'])[uid]
        pools = inv['rows'][uid]
        check({k:v['count'] for k,v in pools['channels'].items()} == row['generation'], 'inventory counts')
        for key,arm in row['arms'].items():
            measured = [t['errors'] for t in arm['trials'] if t['errors'] is not None]
            detail = diag['arms'][key]
            check(detail['attempts'] == arm['attempts'] and detail['measured'] == len(measured)
                  and detail['min_public_wrong_bits'] == min(measured,default=None)
                  and detail['byte_identical_trees'] == sum(t['tree']==row['reference_tree'] for t in arm['trials']),
                  'diagnostic trials')
        stages = pools['arms']['blocks']
        for field in ('count','touching'):
            check(stages['generated'][field] == stages['eligible'][field]+stages['filtered'][field]
                  and stages['eligible'][field] == stages['tried'][field]+stages['untried'][field],
                  'inventory accounting')
        for stage in ('generated','filtered','tried','untried'):
            totals[stage] += stages[stage]['count']
        totals['untried_touching'] += stages['untried']['touching']
        if not row['arms']['blocks']['passed']:
            totals['missed_by_all_attempts'] += diag['arms']['blocks']['touched_union'] == 0
            totals['missed_by_new_generators'] += stages['generated']['touching'] == 0
    return dict(post_hoc=True, configurations=sweep['groups'], inventory=dict(totals))


def recount(doc=DOC):
    folder = doc/'offline'
    groups = read(doc/'cohorts.json')
    checks = groups['checks']
    check(len(checks) == 22 and checks['history']['counts']['development'] == 133
          and all(c['status'] == 'PASS' and not c['blocking'] and not c['review'] for c in checks.values()),
          'independence')
    fresh = {i:p['repo'] for i,p in groups['projects'].items()}
    check(len(fresh) == len({p.split('/')[0].lower() for p in fresh.values()}) == 7, 'owners')
    pins, selection = read(folder/'pins.json'), read(doc/'selection.json')
    data = {}
    for key,n in [('a',3),('b',4),('dev',3),('syn',24)]:
        cohort = read(folder/(key+'.json'))
        check(is_hash(pins[key]) and cohort['pin'] == pins[key] and cohort['fixtures'] == ['private','stress']
              and len(cohort['rows']) == n, 'sealed cohort')
        data[key] = cohort['rows']
        if key in selection:
            check({f.split('/')[0] for f in selection[key]['files'] if f.endswith('/precheck.json')}
                  == set(data[key]), 'preselection')
        else:
            old = read(doc.parent/'v1.8/offline'/('upstream.json' if key=='dev' else 'syn.json'))['rows']
            check(old.keys() == data[key].keys(), 'replay scope')
            for uid,row in data[key].items():
                prev, replay = old[uid]['arms']['guided'], row['arms']['v18']
                check(all(prev.get(k)==replay.get(k) for k in ('status','public_passes','selected',
                      'passed','tree','extra','attempts')), 'V1.8 replay drift')
    check(len(set().union(*(set(v) for v in data.values()))) == 34, 'overlap')
    out = io.StringIO()
    writer = csv.writer(out,lineterminator='\n')
    writer.writerow(['group','project_or_family','unit','representation','arm','attempts','status',
                     'kind','lines','verified','selected_sha256','error'])
    summary = {k:summarize(k,meta,rows,writer) for k,meta,rows in (
        ('fresh',fresh,data['a'] | data['b']), ('development',groups['development'],data['dev']),
        ('regression',groups['regression'],data['syn']))}
    comparison = summary['fresh']['comparisons']['blocks_vs_v18']
    signal = (comparison['losses']==0 and comparison['gain_pp']>0
              and comparison['min_leave_one_family_out_pp']>0)
    summary['primary'] = dict(positive_transfer=signal,
        broad_improvement=signal and comparison['family_sign']['exact_two_sided_p'] < 0.05)
    summary['diagnostics'] = check_diagnostics(doc, data['a'] | data['b'])
    summary['ledger_sha256'] = {k:hashlib.sha256((folder/(k+'.json')).read_bytes()).hexdigest() for k in data}
    return summary, out.getvalue()


if __name__ == '__main__':
    summary, cases = recount()
    check(read(DOC/'offline/summary.json') == summary and (DOC/'offline/cases.csv').read_text() == cases,
          'published totals drift')
    print(json.dumps({**summary['primary'], **{k:{a:v['passed'] for a,v in summary[k]['arms'].items()}
          for k in ('fresh','development','regression')}}, sort_keys=True))
