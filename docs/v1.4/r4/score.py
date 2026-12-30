"""Read-only analysis of the sealed four-pair public pilot. No simulator or model access."""
from pathlib import Path
from hashlib import sha256
import argparse
import json
from statistics import median


def get(p):
    return json.loads(p.read_bytes())


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def ratio(x,y):
    return round(100.0*(x-y)/x,4) if x else None


def row(archive, project, arm, result):
    f=archive/'trial'/(project+arm)
    pr=f/'private'
    src=archive/project
    r=get(f/'receipt.json')
    check(all(result[k]==v for k,v in r.items()),'changed receipt')
    check(sha(pr/'events.jsonl')==r['event_sha'] and sha(pr/'prompt.txt')==r['prompt_sha'],'event or prompt drift')
    events=list(map(json.loads,(pr/'events.jsonl').read_text().splitlines()))
    check([e['thread_id'] for e in events if e['type']=='thread.started']==[r['session_id']],'session')
    check(events[-1]['type']=='turn.completed' and sum(e['type']=='turn.completed' for e in events)==1,'turn')
    usage=events[-1]['usage']
    for field in ['input_tokens','cached_input_tokens','output_tokens']:
        check(type(usage[field]) is int and usage[field]==r[field] and usage[field]>=0,'usage')
    check(usage['input_tokens']>=usage['cached_input_tokens'],'cache')
    args=get(pr/'attempt.json')['command']
    check(args[args.index('-m')+1]==r['model']=='gpt-6.2-sol' and
          'model_reasoning_effort="medium"' in args and r['effort']=='medium','model command')
    check(r['isolation']['status']=='PASS' and r['intact'] and r['metered'],'isolation or metering')
    inp=f/'work/bundle/input'
    check({p.name:sha(p) for p in inp.iterdir()}==r['public_inputs'],'packet')
    trace=get(inp/'trace.json')
    expected=get(inp/'case.json')['expected']
    initial=sum(a!=b for a,b in zip(trace['values'],expected,strict=True))
    check(initial==r['original_failures'] and initial>0,'original')
    items=[e['item'] for e in events if e['type']=='item.completed']
    check(all(e['type'] in ['agent_message','command_execution','error','reasoning','file_change'] for e in items),'unknown item')
    commands=[e for e in items if e['type'] in ('command_execution','file_change')]
    check(len({e['id'] for e in commands})==r['tool_calls'],'tool count')
    check(r['simulation_count']==1+int(r['bound']),'simulation count')
    status=(r['input_tokens']+r['output_tokens']<=500000 and r['tool_calls']<=50 and
            r['simulation_count']<=2 and r['end_to_end_seconds']<=600 and not r['budget_violation'])
    check(bool(status)==r['eligible'],'eligibility')
    if r['bound']:
        check(sha(f/'public-check/unit.sv')==sha(f/'extra/unit.sv')==r['candidate'],'candidate binding')
        check((sha(src/'private/clean.sv')==r['candidate'])==result['matches_reference'],'correct reference')
        for key,folder,test in [('public','public-check','public'),('extra','extra','private')]:
            for name in ('bench.sv','case.json'):
                check(sha(f/folder/name)==sha(src/test/name),'different checks')
            if 'checked' in result[key]:
                check(len(get(src/test/'case.json')['expected'])==result[key]['checked'],'wrong denominator')
        lines=(src/'public/unit.sv').read_bytes().decode().splitlines(keepends=True)
        for e in get(pr/'answer.json')['edits']:
            n=e['line']-1
            old=lines[n]
            check(n>=0 and old.strip()==e['before'].strip(),'reference mismatch')
            lines[n]=old[:len(old)-len(old.lstrip())]+e['after'].strip()+old[len(old.rstrip('\r\n')):]
        check(sha256(''.join(lines).encode()).hexdigest()==r['candidate'],'patch mismatch')
    ok=status and r['bound'] and all(result[k].get('failures')==0 and
           result[k].get('width')==r['width'] for k in ('public','extra'))
    check(ok==result['tests_pass'],'checks')
    return dict(input=r['input_tokens'],uncached=r['input_tokens']-r['cached_input_tokens'],
          cached=r['cached_input_tokens'],output=r['output_tokens'],total=r['input_tokens']+r['output_tokens'],
          tools=r['tool_calls'],seconds=r['end_to_end_seconds'],preparation=r['preparation_seconds'],
          simulations=r['simulation_count'],passed=ok,initial_errors=initial,
          public_checks=len(expected),extra_checks=len(get(src/'private/case.json')['expected']),
          public_failures=r.get('public',{}).get('failures'),extra_failures=result.get('extra',{}).get('failures'),
          matches_reference=result.get('matches_reference',False),
          model_list_timeouts=r['model_catalog_warnings'],prompt_bytes=r['prompt_bytes'],
          command_status=[e.get('exit_code') for e in commands],effect_hash=r.get('candidate'),
          transcript_sha256=r['event_sha'],receipt_sha256=sha(f/'receipt.json'))


def analyze(archive):
    trial=archive/'trial'
    reg=get(trial/'plan.json')
    seal=sha(trial/'seal.json')
    check(seal=='faae97f5b71ea7aecab5eab5d84e343991ad8112bdc509d8796356d4c91d6434','registration')
    check(sha(archive/'experiment.py')==reg['coordinator'],'runner')
    for k,h in get(trial/'seal.json').items():
        check(sha(trial/k)==h,'registration file')
    close=get(trial/'closed.json')
    check(close.keys()==reg['order'].keys() and len(close)==4,'incomplete')
    check(len(list(trial.glob('*/private/attempt.json')))==8,'attempt count')
    keys=['input','uncached','cached','output','total','tools','seconds','preparation','simulations','passed']
    ids=set()
    groups={}
    for i in close:
        for path,h in reg['inputs'][i].items():
            check(sha(archive/i/path)==h,'input changed')
        path=trial/('pair-'+i+'.json')
        check(sha(path)==close[i],'pair drift')
        pair=get(path)
        check(pair['A']['public_inputs']==pair['D']['public_inputs'],'packet mismatch')
        check(all(r['seal']==seal for r in pair.values()),'different plan')
        ids.update(r['session_id'] for r in pair.values())
        a,d=[row(archive,i,k,pair[k]) for k in 'AD']
        tests=dict(input=d['input']*5<=a['input']*4,uncached=d['uncached']*4<=a['uncached']*3,
                   tools=d['tools']<=a['tools'],seconds=d['seconds']<=a['seconds'],repair=d['passed'])
        groups[i]=dict(A=a,D=d,order=reg['order'][i],tests=tests,qualified=all(tests.values()),
                       savings_pct={k:ratio(a[k],d[k]) for k in keys})
    check(len(ids)==8,'sessions not distinct')
    a,d=[{k:sum(r[arm][k] for r in groups.values()) for k in keys} for arm in 'AD']
    total={k:ratio(a[k],d[k]) for k in keys}
    stage={k:d[k]*100<=a[k]*(100-v) and a[k]>0 for k,v in
           dict(input=40,uncached=25,tools=30,seconds=20).items()}
    stage['repair']=d['passed']>=a['passed'] and d['passed']>0
    wins={k:sum(r['D'][k]<r['A'][k] for r in groups.values()) for k in keys if k!='passed'}
    return dict(pairs=groups,A=a,D=d,savings_pct=total,lower_D_count=wins,stage=stage,
           stage_numeric=all(stage.values()),pair_numeric=sum(r['qualified'] for r in groups.values()),
           median_project_savings={k:median(r['savings_pct'][k] for r in groups.values())
                                   for k in ['input','uncached','total','seconds']},
           sessions=len(ids),registration=seal,closed_sha256=sha(trial/'closed.json'),generalization='UNPROVEN')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    print(json.dumps(analyze(parser.parse_args().archive),sort_keys=True,indent=2))
