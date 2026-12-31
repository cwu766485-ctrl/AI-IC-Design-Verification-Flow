"""Recount the published V1.10 ledger, without RTL, model access or EDA tools."""
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path

from tools.v17.stats import HEX, check, compare, mapping, number, text

DOC = Path(__file__).resolve().parents[2] / 'docs/v1.10'
ARMS = ('v19', 'state', 'temporal')


def read(path):
    return json.loads(path.read_bytes())


def is_hash(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def validate_arm(arm, cache, selections, reference, cap=24):
    if 'error' in arm:
        check(arm == {'error': arm['error'], 'passed': False} and text(arm['error']), 'arm error')
        return
    trials = arm['trials']
    check(number(arm['attempts']) and len(trials) == arm['attempts'] <= cap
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


def validate_row(row, limits=None):
    limits=limits or dict.fromkeys(ARMS,24)
    if 'error' in row:
        check(set(row) == {'error'} and text(row['error']), 'worker error')
        return
    check(set(row['arms']) == set(limits) and is_hash(row['reference_tree'])
          and number(row['reference_files_changed']) and row['reference_files_changed'] > 0, 'arm scope')
    check(all(number(v) and v <= 160 for v in row['generation'].values())
          and number(row['proxy']['single']) and row['proxy']['single'] <= 192
          and number(row['proxy']['fit']) and row['proxy']['fit'] <= 10, 'proposal budget')
    cache, selections = {}, {}
    for key in limits:
        validate_arm(row['arms'][key], cache, selections, row['reference_tree'],limits[key])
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
                             for a,b in (('temporal','v19'), ('state','v19'), ('temporal','state'))})


def recount(doc=DOC):
    folder = doc/'offline'
    groups = read(doc/'cohorts.json')
    checks = groups['checks']
    check(len(checks)==29 and checks['history']['counts']['development']==140
          and groups['ownership']['status']=='PASS' and not groups['ownership']['findings']
          and all(c['status']=='PASS' and not c['blocking'] and not c['review'] for c in checks.values()),
          'independence')
    fresh = {i:p['repo'] for i,p in groups['projects'].items()}
    check(len(fresh)==len({p.split('/')[0].lower() for p in fresh.values()})==8,'owners')
    pins, selection = read(folder/'pins.json'), read(doc/'selection.json')
    preflight = read(doc/'preflight.json')
    check(set(preflight)==set(fresh),'preflight scope')
    data = {}
    for key,n in [('a',4),('b',4),('oa',3),('ob',4),('dev',3),('syn',24)]:
        cohort = read(folder/(key+'.json'))
        path=folder/(key+'-seal.json')
        seal=read(path)
        check(hashlib.sha256(path.read_bytes()).hexdigest()==pins[key]==cohort['pin']
              and set(seal['decisions'])==set(cohort['rows'])
              and seal['source']=='7dfd0f07aa0d12060c45754c569052ccb727b555'
              and all(is_hash(v) for v in seal['decisions'].values())
              and cohort['fixtures']==['private','stress'] and len(cohort['rows'])==n,'seal')
        data[key] = cohort['rows']
        if key in selection:
            check({f.split('/')[0] for f in selection[key]['files'] if f.endswith('/public/case.json')}
                  ==set(data[key]),'preselection')
            for uid,row in data[key].items():
                info=preflight[uid]
                if info['profile']=='blocked':
                    check(row=={'error':'PREFLIGHT_BLOCKED'},'blocked samples count zero')
                    continue
                check(info['profile']==row.get('profile') and info['probe_agreement'] is True
                      and set(info['checks'])=={'public','private','stress'} and
                      all(0<c['original_errors']<=c['points'] and c['fixed_errors']==0
                          for c in info['checks'].values()), 'qualification')
        else:
            old = read(doc.parent/'v1.9/offline'/(key.removeprefix('o')+'.json'))['rows']
            check(old.keys()==data[key].keys(),'replay scope')
            for uid,row in data[key].items():
                check(old[uid]['arms']['blocks']==row['arms']['v19'],'V1.9 replay drift')
    check(len(set().union(*(set(v) for v in data.values())))==42,'overlap')
    out = io.StringIO()
    writer = csv.writer(out,lineterminator='\n')
    writer.writerow(['group','project_or_family','unit','representation','arm','attempts','status',
                     'kind','lines','verified','selected_sha256','error'])
    new=data['a'] | data['b']
    summary = {k:summarize(k,meta,rows,writer) for k,meta,rows in (
        ('fresh',fresh,new), ('development',groups['development'],data['oa'] | data['ob'] | data['dev']),
        ('regression',groups['regression'],data['syn']))}
    for mode in ('strict','recovered','blocked'):
        ids={i for i,v in preflight.items() if ('recovered' if v['profile'] in ('forward','separate')
             else v['profile'])==mode}
        summary[mode]=dict(n=len(ids),verified={a:sum(new[i].get('arms',{}).get(a,{}).get('passed',False)
                           for i in ids) for a in ARMS})
    comparison = summary['fresh']['comparisons']['temporal_vs_v19']
    signal = (comparison['losses']==0 and comparison['wins']>=2
              and comparison['min_leave_one_family_out_pp']>0)
    summary['primary'] = dict(positive_transfer=signal,
        broad_improvement=signal and comparison['family_sign']['exact_two_sided_p']<0.05)
    summary['ledger_sha256'] = {k:hashlib.sha256((folder/(k+'.json')).read_bytes()).hexdigest() for k in data}
    return summary, out.getvalue()


if __name__ == '__main__':
    summary, cases = recount()
    check(read(DOC/'offline/summary.json') == summary and (DOC/'offline/cases.csv').read_text() == cases,
          'published totals drift')
    print(json.dumps({**summary['primary'], **{k:{a:v['passed'] for a,v in summary[k]['arms'].items()}
          for k in ('fresh','development','regression')}}, sort_keys=True))
