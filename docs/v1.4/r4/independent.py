"""Offline audit of sealed R4 records. Python stdlib only; no execution of artifacts."""
import sys, json, math
from hashlib import sha256
from pathlib import Path

SEAL='faae97f5b71ea7aecab5eab5d84e343991ad8112bdc509d8796356d4c91d6434'
ORDER={'1':'AD','3':'DA','5':'DA','6':'AD'}
NAMES=[i+a for i,seq in ORDER.items() for a in seq]
METRICS=('input','uncached','output','total','tools','elapsed')
def ok(condition,msg):
    if not condition:
        raise ValueError(msg)
def data(f):
    ok(f.is_file() and not f.is_symlink(),'missing artifact')
    return f.read_bytes()
def read(f):
    return json.loads(data(f))
def digest(f):
    return sha256(data(f)).hexdigest()
def isolation(s):
    ok(s['status']=='PASS' and s['input_read'] and not s['input_write'] and s['output_write']
       and len(s['forbidden_read'])>=9 and not any(s['forbidden_read'])
       and not s['credential_env'] and not s['loopback_access'],'isolation')
def result(side,folder,val,width):
    if 'error' in val:
        return False
    expected=read(folder/'case.json')['expected']
    ok(val['checked']==len(expected)>0 and 0<=val['failures']<=len(expected),side+' check count')
    if val['failures']==0:
        h=sha256(json.dumps(expected,separators=(',',':')).encode()).hexdigest()
        ok(val['outcomes']==h,side+' outcomes')
    return val['failures']==0 and val['width']==width

def arm(root,name,r,seen,starts):
    i,a=name
    task=root/i
    base=root/'trial'/name
    p=base/'private'
    inp=base/'work/bundle/input'
    launched=read(p/'attempt.json')
    rec=read(base/'receipt.json')
    ok(all(r[k]==v for k,v in rec.items()),'receipt mismatch')
    ok(all(r[k]==v for k,v in launched.items() if k not in ('time','command')),'launch mismatch')
    ok(r['arm']==a and r['project']==i and r['seal']==SEAL,'identity')
    isolation(r['isolation'])
    args=launched['command']
    ok('--ephemeral' in args and args[args.index('-m')+1]==r['model']=='gpt-6.2-sol' and
       'model_reasoning_effort="medium"' in args and r['effort']=='medium','model or effort')
    starts.append(launched['time'])
    ok(digest(p/'prompt.txt')==r['prompt_sha'] and r['prompt_bytes']==len(data(p/'prompt.txt')),'prompt')
    ok(r['intact'] and r['public_inputs']=={f.name:digest(f) for f in inp.iterdir()},'public input drift')
    for file in ['case.json','unit.sv','bench.sv']:
        ok(digest(inp/file)==digest(task/'public'/file),'fixture drift')
    ok(digest(inp/'spec.md')==digest(task/'spec.md'),'spec drift')
    t=read(inp/'trace.json')
    expected=read(inp/'case.json')['expected']
    bad=[j for j,(u,v) in enumerate(zip(expected,t['values'],strict=True)) if u!=v]
    ok(bad and len(bad)==r['original_failures'] and bad[0]==r['first'] and t['width']==r['width'],'reproduction')
    ok(digest(p/'events.jsonl')==r['event_sha'],'event digest')
    events=[json.loads(x) for x in data(p/'events.jsonl').splitlines()]
    ok(len(events)==r['event_count'] and events[-1]['type']=='turn.completed' and
       [e['type'] for e in events if e['type'].startswith('turn.')]==['turn.started','turn.completed'],'turn')
    threads=[e['thread_id'] for e in events if e['type']=='thread.started']
    ok(threads==[r['session_id']] and threads[0] and threads[0] not in seen,'thread reuse')
    seen.add(threads[0])
    commands=set()
    messages=[]
    for e in events:
        if e['type'] not in ('item.started','item.completed'):
            continue
        item=e['item']
        if item['type']=='command_execution':
            commands.add(item['id'])
        elif item['type']=='agent_message' and e['type']=='item.completed':
            messages.append(item['text'])
        else:
            ok(item['type'] in ('error','reasoning','agent_message','todo_list'),'unknown tool event')
    ok(len(commands)==r['tool_calls'] and r['metered'] and r['exit_code']==0,'tool or service status')
    u=events[-1]['usage']
    for key in ('input_tokens','cached_input_tokens','output_tokens'):
        ok(type(u[key]) is int and u[key]>=0 and u[key]==r[key],'usage')
    n,c,o=(u[k] for k in ('input_tokens','cached_input_tokens','output_tokens'))
    seconds=r['end_to_end_seconds']
    ok(0<=c<=n and n>0 and math.isfinite(seconds) and
       0<=r['preparation_seconds']<=r['event_end_seconds']<=seconds and
       round(seconds,3)==r['wall_clock_seconds'],'invalid timing/cache')
    ok(r['simulation_count']==1+int(r['bound']),'simulation accounting')
    eligible=n+o<=500000 and len(commands)<=50 and seconds<=600 and not r['budget_violation']
    ok(r['eligible']==eligible,'budget')
    passed=False
    exact=False
    if r['bound']:
        answer=read(p/'answer.json')
        ok(messages and json.loads(messages[-1])==answer and answer['root_cause'].strip(),'answer/event')
        src=data(inp/'unit.sv').decode().splitlines(keepends=True)
        touched=set()
        for change in answer['edits']:
            idx=change['line']-1
            ok(0<=idx<len(src) and idx not in touched,'overlap')
            line=src[idx]
            ok(line.strip()==change['before'].strip() and line.strip(),'citation')
            touched.add(idx)
            src[idx]=line[:len(line)-len(line.lstrip())]+change['after'].strip()+line[len(line.rstrip('\r\n')):]
        ok(touched and sha256(''.join(src).encode()).hexdigest()==r['candidate'],'edit binding')
        exact=digest(task/'private/clean.sv')==r['candidate']
        ok(exact==r['matches_reference'],'reference binding')
        good=[]
        for kind,dirname,key in [('public','public-check','public'),('private','extra','extra')]:
            folder=base/dirname
            ok(digest(folder/'unit.sv')==r['candidate'],'candidate changed')
            for f in ('case.json','bench.sv'):
                ok(digest(folder/f)==digest(task/kind/f),'bench drift')
            good.append(result(kind,folder,r[key],t['width']))
        passed=eligible and all(good)
    ok(r['tests_pass']==passed,'qualification')
    return dict(input=n,uncached=n-c,output=o,total=n+o,tools=len(commands),elapsed=seconds,
                tests_pass=passed,exact=exact,eligible=eligible)

def analyze(root):
    run=root/'trial'
    ok(digest(run/'seal.json')==SEAL,'registration seal')
    for file,h in read(run/'seal.json').items():
        ok(digest(run/file)==h,'registration drift')
    plan=read(run/'plan.json')
    ok(plan['order']==ORDER and plan['maximum']==8 and digest(root/'experiment.py')==plan['coordinator'],'coordinator drift')
    ok(read(run/'started.json')==dict(max_attempts=8,seal=SEAL),'start record')
    for i in ORDER:
        isolation(read(run/f'preflight-{i}.json')['isolation'])
        for f,h in plan['inputs'][i].items():
            ok(digest(root/i/f)==h,'fixture registration')
    seen=set()
    starts=[]
    details={}
    for i,seq in ORDER.items():
        path=run/('pair-'+i+'.json')
        if not path.is_file(): continue
        rr=read(path)
        ok(set(rr)=={'A','D'} and rr['A']['public_inputs']==rr['D']['public_inputs'],'mismatched pair')
        x=data(run/(i+'A')/'private/prompt.txt')
        y=data(run/(i+'D')/'private/prompt.txt')
        ok(y.startswith(x+b'\n') and len(y)>len(x)+1,'unequal common prompt')
        sides={a:arm(root,i+a,rr[a],seen,starts) for a in seq}
        a,d=sides['A'],sides['D']
        gates=dict(input=d['input']*5<=a['input']*4,uncached=a['uncached']>0 and d['uncached']*4<=a['uncached']*3,
                   tools=d['tools']<=a['tools'],elapsed=d['elapsed']<=a['elapsed'],
                   repair=d['tests_pass'] and a['eligible'])
        details[i]=dict(**sides,thresholds=gates,pair_numeric=all(gates.values()))
    ok(all(a<b for a,b in zip(starts,starts[1:])),'start order')
    attempts={p.parents[1].name for p in run.glob('*/private/attempt.json')}
    ok(attempts==set(NAMES[:len(attempts)]),'attempt scope')
    complete=(len(details)==4 and (run/'closed.json').is_file())
    if not complete:
        return dict(status='INCOMPLETE',attempts=len(attempts),completed_pairs=list(details),stage_numeric=False)
    ok(len(seen)==len(attempts)==8 and read(run/'closed.json')=={k:digest(run/('pair-'+k+'.json')) for k in ORDER},'closed evidence')
    totals={a:{m:sum(v[a][m] for v in details.values()) for m in METRICS+('tests_pass','exact')} for a in 'AD'}
    a,d=totals['A'],totals['D']
    reduction={m:100*(1-d[m]/a[m]) if a[m] else None for m in METRICS}
    wins={m:sum(v['D'][m]<v['A'][m] for v in details.values()) for m in METRICS}
    ties={m:sum(v['D'][m]==v['A'][m] for v in details.values()) for m in METRICS}
    gate={m:a[m]>0 and d[m]*100<=a[m]*(100-rate) for m,rate in [('input',40),('uncached',25),('tools',30),('elapsed',20)]}
    gate['repair']=d['tests_pass']>=max(1,a['tests_pass'])
    return dict(status='AUDITED',seal=SEAL,attempts=len(attempts),distinct_sessions=len(seen),pairs=details,
                totals=totals,reduction_pct=reduction,D_wins=wins,ties=ties,stage_checks=gate,stage_numeric=all(gate.values()),
                pair_numeric_count=sum(v['pair_numeric'] for v in details.values()),
                limitations='CLI records and local seals only. No rerun, no semantic review, no population inference.')
if __name__=='__main__':
    try:
        result=analyze(Path(sys.argv[1]))
    except Exception as e:
        result=dict(status='INVALID',stage_numeric=False,error=type(e).__name__,line=e.__traceback__.tb_lineno)
        if type(e) is ValueError and len(str(e))<48 and '/' not in str(e):
            result['check']=str(e)
    print(json.dumps(result,sort_keys=True,indent=2))
    sys.exit(0 if result['status']=='AUDITED' else 1)
