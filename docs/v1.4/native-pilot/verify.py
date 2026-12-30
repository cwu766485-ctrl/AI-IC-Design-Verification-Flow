"""Read-only audit of the closed public two-session pilot. No model or simulator access."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

def require(condition, label):
    if not condition:
        raise ValueError(label)

def read(path):
    return json.loads(path.read_bytes())

def digest(path):
    return sha256(path.read_bytes()).hexdigest()

def summary(root):
    run = root/'run'
    manifest = read(run/'plan.json')
    seal = digest(run/'sealed.json')
    require(seal == '1dda96a00e0997f3450222ffd3941e320b18ba7985fe3d82791bc1df8e00038d', 'different registration')
    for name, h in read(run/'sealed.json').items():
        require(digest(run/name) == h, 'plan or preflight changed')
    require(digest(root/'pilot.py') == manifest['coordinator'], 'coordinator changed')
    require({p.parent.parent.name for p in run.glob('*/private/attempt.json')} == {'1A','1D'}, 'attempt scope')
    for i, record in enumerate(manifest['inputs'], 1):
        for path, h in record.items():
            require(digest(root/str(i)/path) == h, 'registered input changed')
    pair = read(run/'pair-1.json')
    require(not pair['qualified'], 'wrong decision')
    require(not (run/'pair-2.json').exists() and not (run/'pair-3.json').exists(), 'stop violation')
    output = {}
    sessions = set()
    task = root/'1'
    reference = task/'private/clean.sv'
    orig = (task/'public/unit.sv').read_text().splitlines()
    fixed = reference.read_text().splitlines()
    target = read(task/'private/truth.json')['target']
    require([n for n,(a,b) in enumerate(zip(orig,fixed,strict=True),1) if a!=b] == [target], 'benchmark delta')
    expected = read(task/'public/case.json')['expected']
    outcomes = []
    for arm in 'AD':
        path = run/('1'+arm)
        p, w = path/'private', path/'work'
        r = read(path/'receipt.json')
        evaluated = pair['arms'][arm]
        require(all(evaluated[k]==v for k,v in r.items()) and r['plan']==seal, 'receipt binding')
        require(r['status']=='PASS' and r['isolation']['status']=='PASS' and r['artifact_integrity']=='PASS',
                'quality or isolation')
        argv = read(p/'attempt.json')['args']
        require(argv[argv.index('-m')+1]==manifest['model'] and
                'model_reasoning_effort="'+manifest['effort']+'"' in argv, 'launch mismatch')
        require(digest(p/'prompt.txt')==r['prompt'], 'prompt drift')
        for name, h in r['input_hashes'].items():
            require(digest(w/'bundle'/name)==h,'input drift')
        require(r['input_hashes']==pair['arms']['A']['input_hashes'], 'different public packets')
        require(r['events_sha']==digest(p/'events.jsonl'), 'event drift')
        events = [json.loads(line) for line in (p/'events.jsonl').read_bytes().splitlines()]
        ids = [e['thread_id'] for e in events if e['type']=='thread.started']
        require(ids == [r['session_id']] and ids[0] not in sessions, 'session identity')
        sessions.update(ids)
        require(events[-1]['type']=='turn.completed' and sum(e['type']=='turn.completed' for e in events)==1,
                'turn incomplete')
        usage = events[-1]['usage']
        for k in ('input_tokens','cached_input_tokens','output_tokens'):
            require(usage[k]==r[k] and type(usage[k]) is int and usage[k]>=0,'usage mismatch')
        require(usage['input_tokens']>=usage['cached_input_tokens'], 'invalid cache')
        items = [e['item'] for e in events if e['type']=='item.completed']
        require(all(t['type'] in ('error','agent_message','command_execution') for t in items), 'unknown item')
        commands = [t for t in items if t['type']=='command_execution']
        require(len(commands)==r['tool_calls']==len({t['id'] for t in commands}), 'command count')
        require(r['simulation_count']==2 and r['end_to_end_wall_seconds']<=600 and r['tool_calls']<=50 and
                r['input_tokens']+r['output_tokens']<=500000 and not r['budget_violation'], 'budget drift')
        prior = read(p/'before.json')['values']
        misses = [i for i,(v,e) in enumerate(zip(prior,expected,strict=True)) if v!=e]
        require(misses and prior==read(run/'1A/private/before.json')['values'], 'different original')
        require(len(misses)==r['stages'][0]['failure'], 'reproduction')
        checked = read(p/'checked.json')
        require(r['candidate']==digest(reference)==checked['sha256']==digest(w/'output/candidate.sv')==
                digest(p/'packet/candidate.sv')==digest(path/'extra/unit.sv'), 'candidate changed')
        require(checked['result']['status']=='PUBLIC_PASS' and r['public_pass'] and r['bound'], 'public result')
        for name in ('bench.sv','case.json'):
            require(digest(path/'extra'/name)==digest(task/'private'/name), 'extra bench drift')
        diag = read(w/'output/diagnosis.json')
        require(diag['line']==target and diag['excerpt'].strip()==orig[target-1].strip() and
                r['citation'], 'invalid reference')
        extra = evaluated['extra']
        require(extra['failed']==0 and extra['passed']==len(read(task/'private/case.json')['expected'])
                and extra['width_matches'] and evaluated['verified'], 'extra verification')
        output[arm] = dict(input=r['input_tokens'], cached=r['cached_input_tokens'],
             uncached=r['input_tokens']-r['cached_input_tokens'], output=r['output_tokens'],
             total=r['input_tokens']+r['output_tokens'], tools=r['tool_calls'],
             simulations=r['simulation_count'], elapsed=r['end_to_end_wall_seconds'],
             preprocessing=r['initial_seconds'], public=len(expected), initial_misses=len(misses),
             first_mismatch=misses[0],extra=extra['passed'], verified=evaluated['verified'],
             event_stream_sha256=r['events_sha'], receipt_sha256=digest(path/'receipt.json'),
             command_output_bytes=[len(c['aggregated_output'].encode()) for c in commands],
             command_exit_codes=[c['exit_code'] for c in commands],
             model_list_timeouts=(p/'stderr.log').read_text().count('failed to refresh available models: request timed out'),
             warning_items=sum(t['type']=='error' for t in items))
    a,d=output['A'],output['D']
    gates = dict(input=d['input']*5<=a['input']*4, uncached=d['uncached']*4<=a['uncached']*3,
                 tools=d['tools']<=a['tools'], elapsed=d['elapsed']<=a['elapsed'],
                 enhanced_verified=d['verified'])
    require(not all(gates.values()), 'gate mismatch')
    spans = read(run/'1D/private/static.json')['spans']
    for s in spans:
        require(s['lines']==orig[s['first']-1:s['last']], 'wrong supplied citation')
    return dict(registration=seal,base=manifest['parent'],cli=manifest['cli'],requested_model=manifest['model'],
                requested_effort=manifest['effort'], arms=output, thresholds_passed=gates,
                candidate_sha256=digest(reference),fault_line=target,
                suggested_spans=[[s['first'],s['last']] for s in spans],
                pair_1='FAIL',pair_2='NOT_RUN',pair_3='NOT_RUN',advantage_demonstrated=False,
                change_D_vs_A_pct={k:round((d[k]/a[k]-1)*100,4) for k in
                                   ('input','uncached','output','total','tools','elapsed')})

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    args=parser.parse_args()
    print(json.dumps(summary(args.archive),sort_keys=True,indent=2))
