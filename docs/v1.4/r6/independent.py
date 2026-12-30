"""Offline audit of sealed R6 multi-file records. Python stdlib only; no execution of artifacts."""
import sys, json, math, re
from hashlib import sha256
from pathlib import Path

SEAL='c957103e7a7d14442e73ae4e821a0810845b46df5de1aec4b7e87b98293ee419'
ORDER={'1':'AD','2':'DA','3':'DA','4':'AD','5':'AD','6':'DA'}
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
    ok((val['outcomes']==hash_json(expected))==(val['failures']==0),side+' outcomes')
    return val['failures']==0 and val['width']==width

def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',',':')).encode()

def hash_json(value):
    return sha256(canonical(value)).hexdigest()

def names(case):
    files=case['files']+case.get('headers',[])
    ok(files and len(set(files))==len(files) and
       all(re.fullmatch(r'[a-zA-Z_0-9][a-zA-Z_0-9.-]{0,127}',n)
           and n.endswith(('.v','.sv','.vh','.svh','.h')) and n!='bench.sv' for n in files),'manifest')
    return files

def tree(folder,source_files):
    return hash_json({n:digest(folder/n) for n in source_files})

def verify_upstream(task):
    pre=read(task/'precheck.json')
    source_files=names(read(task/'public/case.json'))
    ok(set(source_files)=={x.name for x in (task/'private/rtl').iterdir()},'reference file set')
    ok(pre['original_equal'] and pre['selection_sha']==hash_json(read(task/'selection.json')),'precheck')
    ids={'original':tree(task/'public',source_files),'fixed':tree(task/'private/rtl',source_files)}
    ok(ids['original']!=ids['fixed'],'indistinct versions')
    for side in ('public','private'):
        case=read(task/side/'case.json')
        ok(names(case)==source_files,'private file list')
        for ver in ids:
            c=pre['checks'][side+'_'+ver]
            ok(c['tree']==ids[ver] and c['checked']==len(case['expected'])>0,'control identity')
            ok(0<=c['failures']<=c['checked'] and ((c['failures']==0)==(ver=='fixed')),'control failures')
            ok((hash_json(case['expected'])==c['outcomes'])==(ver=='fixed'),'control outputs')
    ok(pre['checks']['public_original']['failures']==pre['mismatches'],'observer mismatch')
    return pre

def patch_id(inp,source_files,answer):
    ok(set(answer)=={'root_cause','edits'} and answer['root_cause'].strip()
       and 1<=len(answer['edits'])<=32,'answer schema')
    files={n:data(inp/n).decode().splitlines(keepends=True) for n in source_files}
    touched=set()
    for change in answer['edits']:
        ok(set(change)=={'file','line','before','after'} and type(change['line']) is int,'edit schema')
        name=change['file']
        idx=change['line']-1
        ok(name in files and 0<=idx<len(files[name]) and (name,idx) not in touched,'file or line')
        touched.add((name,idx))
        line=files[name][idx]
        ok(line.strip()==change['before'].strip() and line.strip(),'citation')
        new=change['after']
        ok(len(new)<=4096 and new.strip()!=line.strip() and not re.search(
            r'[\x60\x00\r]|\$(?!(?:signed|unsigned|clog2|bits)\b)|\b(?:bind|force|release|initial|final|endmodule|module|import|export)\b',new),'edit content')
        files[name][idx]=line[:len(line)-len(line.lstrip())]+new.strip()+line[len(line.rstrip('\r\n')):]
    return hash_json({n:sha256(''.join(lines).encode()).hexdigest() for n,lines in files.items()})

def observations(file, pre, expected):
    ok(digest(file) == pre['trace_sha'], 'observation digest')
    head, *records = data(file).decode().splitlines()
    columns = head.split()
    ok(columns[:4] == ['index','actual','expected','xor'] and
       len(records) == len(expected) and len(columns)==4+pre['pins']+pre['probes'], 'trace format')
    values = []
    for i,line in enumerate(records):
        fields=line.split()
        ok(len(fields)==len(columns) and int(fields[0])==i,'row count')
        a, b, x=map(lambda v:int(v,16), fields[1:4])
        ok(a^b==x and b==expected[i], 'wrong trace')
        values.append(a)
    return dict(values=values,width=pre['checks']['public_original']['width'])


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
    source_files=names(read(inp/'case.json'))
    ok(set(r['public_inputs'])=={*source_files,'bench.sv','case.json','challenge.json','spec.md','trace.tsv'},
       'unexpected inputs')
    ok(read(inp/'challenge.json')==dict(instructions='Return a source-bound RTL correction.'),'challenge')
    for file in ['case.json','bench.sv',*source_files]:
        ok(digest(inp/file)==digest(task/'public'/file),'fixture drift')
    ok(digest(inp/'spec.md')==digest(task/'spec.md'),'spec drift')
    expected=read(inp/'case.json')['expected']
    t=observations(inp/'trace.tsv',read(task/'precheck.json'),expected)
    bad=[j for j,(u,v) in enumerate(zip(expected,t['values'],strict=True)) if u!=v]
    ok(bad and len(bad)==r['original_failures'] and bad[0]==r['first'] and t['width']==r['width'],'reproduction')
    orig=read(task/'precheck.json')['checks']['public_original']
    ok(orig['width']==t['width'] and orig['outcomes']==hash_json(t['values']),'initial outcomes')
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
    good=[False,False]
    if r['bound']:
        answer=read(p/'answer.json')
        ok(messages and json.loads(messages[-1])==answer and answer['root_cause'].strip(),'answer/event')
        ok(patch_id(inp,source_files,answer)==r['candidate'],'edit binding')
        exact=tree(task/'private/rtl',source_files)==r['candidate']
        ok(exact==r['matches_reference'],'reference binding')
        good=[]
        for kind,dirname,key in [('public','public-check','public'),('private','extra','extra')]:
            folder=base/dirname
            ok({f.name for f in folder.iterdir()}=={'bench.sv','case.json',*source_files},'candidate file set')
            ok(tree(folder,source_files)==r['candidate'],'candidate changed')
            for f in ('case.json','bench.sv'):
                ok(digest(folder/f)==digest(task/kind/f),'bench drift')
            good.append(result(kind,folder,r[key],t['width']))
        passed=eligible and all(good)
    else:
        ok(not r.get('candidate') and not r.get('extra') and not r.get('public'),'unbound submission')
    ok(r['tests_pass']==passed,'qualification')
    return dict(input=n,uncached=n-c,output=o,total=n+o,tools=len(commands),elapsed=seconds,
                tests_pass=passed,exact=exact,eligible=eligible,bound=r['bound'],
                public_pass=good[0],extra_pass=good[1],
                public_error='error' in r.get('public',{}),extra_error='error' in r.get('extra',{}))

def analyze(root):
    run=root/'trial'
    ok(digest(run/'seal.json')==SEAL,'registration seal')
    for file,h in read(run/'seal.json').items():
        ok(digest(run/file)==h,'registration drift')
    plan=read(run/'plan.json')
    ok(plan['order']==ORDER and plan['maximum']==len(NAMES) and digest(root/'experiment.py')==plan['coordinator'],'coordinator drift')
    ok(plan['model']=='gpt-6.2-sol' and plan['effort']=='medium' and plan['per_arm']==
       dict(tokens=500000,tool_calls=50,simulations=2,wall_seconds=600),'run conditions')
    ok(read(run/'started.json')==dict(max_attempts=len(NAMES),seal=SEAL),'start record')
    for i in ORDER:
        pre=verify_upstream(root/i)
        flight=read(run/f'preflight-{i}.json')
        isolation(flight.pop('isolation'))
        ok(pre==flight,'different preflight')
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
        ok(sha256(y[len(x)+1:]).hexdigest()==read(root/i/'precheck.json')['brief_sha'],'brief content')
        common,separator,summary=x.rpartition(b'\n')
        ok(separator and sha256(common).hexdigest()==plan['common_prompt_sha'],'common task')
        inp=run/(i+'A')/'work/bundle/input'
        expected=read(inp/'case.json')['expected']
        values=observations(inp/'trace.tsv',read(root/i/'precheck.json'),expected)['values']
        j=rr['A']['first']
        ok(summary==canonical(dict(checkpoints=len(values),failures=rr['A']['original_failures'],
                                   first=j,observed=values[j],expected=expected[j])),'summary content')
        sides={a:arm(root,i+a,rr[a],seen,starts) for a in seq}
        a,d=sides['A'],sides['D']
        gates=dict(input=d['input']*5<=a['input']*4,uncached=a['uncached']>0 and d['uncached']*4<=a['uncached']*3,
                   tools=d['tools']<=a['tools'],elapsed=d['elapsed']<=a['elapsed'],
                   repair=d['tests_pass'] and a['eligible'])
        details[i]=dict(**sides,thresholds=gates,pair_numeric=all(gates.values()))
    ok(all(a<b for a,b in zip(starts,starts[1:])),'start order')
    attempts={p.parents[1].name for p in run.glob('*/private/attempt.json')}
    ok(attempts==set(NAMES[:len(attempts)]),'attempt scope')
    complete=(len(details)==len(ORDER) and (run/'closed.json').is_file())
    if not complete:
        return dict(status='INCOMPLETE',attempts=len(attempts),completed_pairs=list(details),stage_numeric=False)
    ok(len(seen)==len(attempts)==len(NAMES) and read(run/'closed.json')=={k:digest(run/('pair-'+k+'.json')) for k in ORDER},'closed evidence')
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
        tail=e.__traceback__
        while tail.tb_next:
            tail=tail.tb_next
        result=dict(status='INVALID',stage_numeric=False,error=type(e).__name__,line=tail.tb_lineno)
        if type(e) is ValueError and len(str(e))<48 and '/' not in str(e):
            result['check']=str(e)
    print(json.dumps(result,sort_keys=True,indent=2))
    sys.exit(0 if result['status']=='AUDITED' else 1)
