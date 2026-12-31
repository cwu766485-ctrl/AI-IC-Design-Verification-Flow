"""Recompute public summaries and audit stress, scope and time without a model or simulator."""
from hashlib import sha256
import json
from pathlib import Path

from tools.v14r2.isolation import read
from tools.v14r2.spectrum import encoded, require
from tools.v161.repair import validation
from tools.v17 import score, stats

DOC = Path(__file__).resolve().parents[2]/'docs/v1.7'


def offline(root):
    pins = read(root/'pins.json')
    require(pins['trial']==score.PIN, 'wrong trial')
    cohort = read(DOC/'cohorts.json')
    for key, n in [('dev',23), ('syn',32), ('live',3)]:
        raw = read(root/(key+'.json'))
        names = read(root/(key+'-map.json'))
        expected = ['private'] if key=='dev' else ['private','stress']
        require(len(names)==n and raw['pin']==pins[key] and raw['fixtures']==expected,'cohort drift')
        if key=='live':
            require(names=={k:v['repo'] for k,v in cohort['projects'].items()}, 'test scope')
        elif key=='dev':
            require(names==cohort['previous'], 'development scope')
        else:
            require(len({r['pair'] for r in names})==16 and len({r['family'] for r in names})==8,
                    'synthetic scope')
        expected_stats = stats.summarize(raw,names)
        require(expected_stats==read(root/(key+'-summary.json')),'offline recount drift')
        if key!='dev':
            extra = read(root/(key+'-leaf.json'))
            require(extra['pin']==raw['pin'] and
                    {i+'-'+a:r['tree'] for i,row in raw['rows'].items()
                     for a,r in row.get('arms',{}).items() if r['passed']} ==
                    {k:r['tree'] for k,r in extra['rows'].items()}, 'wrong leaf checks')
    return pins


def sensitivity(root):
    pre = read(root/'plan.json')
    times = read(root/'timing.json')
    stress = read(root/'holdcheck.json')
    pins = {i+'/'+name:h for i,items in stress['fixtures'].items() for name,h in items.items()}
    require(stress['trial_seal']==times['seal']==score.PIN and
            stress['additional_seal']==pre['stress']==sha256(encoded(pins)).hexdigest(), 'wrong trial')
    result = read(root/'comparison.json')
    rows = result['rows']
    require(set(times['rows'])==set(score.names(pre['order'])) and
            set(stress['results'])==set(pre['order']), 'missing record')
    out = {}
    for arm in score.ARMS:
        group = [row for row in rows if row['arm']==arm]
        both = 0
        elapsed = wait = 0
        for row in group:
            i = row['case']
            t = times['rows'][i+arm]['timeline']
            require(0<=t['last_event']<=t['exit']<=t['validated']==row['seconds'], 'timeline drift')
            elapsed += t['last_event']
            wait += t['exit']-t['last_event']
            rec = stress['results'][i]
            item = rec['arms'][arm]
            controls = rec['controls']
            require(controls['reference']['failures']==0<controls['original']['failures'] and
                    item['primary']==row['passed'], 'invalid controls')
            if row['bound'] and row['eligible']:
                require(item['status']=='TESTED' and
                        item['passed']==validation(item['result'],controls['reference'])['passed'],
                        'stress verdict mismatch')
            else:
                require(not item['passed'] and item['status']=='NO_ELIGIBLE_PATCH','ineligible patch')
            both += int(item['primary'] and item['passed'])
        require(both==stress['both'][arm], 'stress total drift')
        out[arm] = dict(through_last_event=elapsed, exit_wait=wait, all_tests=both)
    return out


def main():
    offline(DOC/'offline')
    score.main(['--public',str(DOC/'trial')])
    print(json.dumps(sensitivity(DOC/'trial'),sort_keys=True))


if __name__=='__main__':
    main()
