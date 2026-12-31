"""V1.6 restricted four-arm comparison. All receipts private by default."""
import os,sys,json,shutil,tempfile,subprocess as sp,signal,time,threading,queue
from pathlib import Path
from hashlib import sha256
from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r4.brief import failures
from tools.v14r6.observe import record, table
from tools.v16.active import evidence, MODEL_SHA, weights
from tools.v15.trial_check import meter as recount
from tools.v14r5.packet import measure, packet, identity, sources, SCHEMA, apply_answer
from tools.v14.preflight import snapshot
from runtime import isolation as iso, model_adapter as adapter
from runtime.telemetry import Telemetry,Budget

TASK="""Repair the supplied RTL to the specification with a minimal general synthesizable change. Preserve the interface, protocol, timing and all unrelated behavior. No test-specific fixes, simulator tricks or checker edits. Public original failure reproduced by the coordinator (simulation 1). The second and last public simulation automatically tests your final patch. Separate hidden verification follows. Do not simulate, write files, use external services or access other data.
The read-only workspace bundle/input contains spec.md, RTL sources, bench.sv, case.json (source files, optional headers and expected list) and trace.tsv (header then one line per checkpoint, index decimal, actual/expected/xor and sampled input pins and nets in hex, ? unknown, samples taken at observation only). You can inspect any of these with normal shell tools. If the supplied context suffices, return the fix directly. Physical lines in each file are numbered from 1. Only edit manifest RTL or headers. No backticks in replacement text (use equivalent constants if necessary), new modules or system tasks. At most 32 source-line replacements. Respond in the required JSON with a concise specific root_cause and edits. For each changed line include file (exact basename), line (original integer), before (exact full original line with outer whitespace stripped) and after (complete replacement line, may contain newlines). Use each original line at most once. If no justified repair is available, return empty edits. Limit 50 tools, 500000 input plus output tokens, 600 seconds and two public simulations including the original and final verification."""
def taskmap(i):
    t=BASE/i
    packet(t/'public')
    paths=['spec.md','precheck.json','selection.json',
           'private/case.json','private/bench.sv']
    paths += ['public/'+p.name for p in (t/'public').iterdir()]
    paths += ['private/rtl/'+p.name for p in (t/'private/rtl').iterdir()]
    return {f:digest(t/f) for f in paths}

def registration():
    require(sp.check_output(['git','rev-parse','HEAD'],text=True).strip()==PIN and
            not sp.check_output(['git','status','--porcelain']),'unfrozen method')
    weights()
    require(len(ORDER)==6 and all(sorted(x)==list('ABCD') for x in ORDER.values()), 'arms')
    return dict(version='aicflow-v16-1',source=PIN,coordinator=digest(Path(__file__)),
        inputs={i:taskmap(i) for i in ORDER},order=ORDER,model=MODEL,effort=EFFORT,
        CLI=adapter.codex_version(CLI),cli_sha=digest(CLI),toolchain=snapshot(),
        common_prompt_sha=sha256(TASK.encode()).hexdigest(),schema=SCHEMA,maximum=24,per_arm=vars(BUDGET),
        policy=POLICY,model_sha=MODEL_SHA,projects=digest(BASE/'export/projects.json'))

def setup(work,task):
    for d in ('output','exchange'):
        (work/d).mkdir(parents=True,mode=0o700)
    inp=work/'bundle/input'
    shutil.copytree(task/'public',inp)
    shutil.copyfile(task/'spec.md',inp/'spec.md')
    save(inp/'challenge.json',dict(instructions='Return a source-bound RTL correction.'))
    return inp

def probe(work,cx,env,task):
    denied=[cx/'auth.json',cx/'config.toml',Path.home()/'.codex/auth.json',Path(__file__),
            ROOT/'README.md',task/'selection.json',task/'private/bench.sv',task/'private/case.json',*list((task/'private/rtl').iterdir()),
            RUN/'plan.json']+list(RUN.glob('*/private/events.jsonl'))
    check=iso.sandbox_probe(CLI,work,env,denied)
    require(check['status']=='PASS','isolation failed')
    return check

def freeze():
    RUN.mkdir(mode=0o700)
    save(RUN/'plan.json',registration())
    save(RUN/'answer-schema.json',SCHEMA)
    for i in ORDER:
        task=BASE/i
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            work=tmp/'work'
            setup(work,task)
            home=tmp/'home'
            cx=home/'.codex'
            cx.mkdir(parents=True)
            (cx/'config.toml').write_text(iso.config_text(CLI,work))
            test=probe(work,cx,iso.clean_environment(home,cx),task)
            pre=read(task/'precheck.json')
            require(pre['original_equal'] and pre['mismatches']>0 and pre['pins']>=0,'trace precheck')
            pre['contexts']={}
            trace=record(task/'public')
            for arm in 'BCD':
                body,info=evidence(task/'public',trace,(task/'spec.md').read_text(),arm)
                if arm=='B':
                    require(sha256(body.encode()).hexdigest()==pre['brief_sha'] and
                            sha256(encoded(info)).hexdigest()==pre['selection_sha'],'V1.5 drift')
                pre['contexts'][arm]=dict(brief_sha=sha256(body.encode()).hexdigest(),
                   selection_sha=sha256(encoded(info)).hexdigest(),size=len(body.encode()),
                   followup=info.get('follow_up')!='UNKNOWN' if arm!='B' else False,
                   sampled=len(info.get('sampled',[])), observations=info.get('observations',[]))
            save(RUN/('preflight-'+i+'.json'),dict(isolation=test,**pre))
    save(RUN/'seal.json',{p.name:digest(p) for p in RUN.iterdir()})
    print('frozen',digest(RUN/'seal.json'),flush=True)

def verify():
    for f,h in read(RUN/'seal.json').items():
        require(digest(RUN/f)==h,'changed plan')
    require(registration()==read(RUN/'plan.json'),'preflight drift')

def collect(cmd,work,private,env,meter,start,timeline):
    q=queue.Queue()
    with (private/'stderr.log').open('xb') as stderr,(private/'events.jsonl').open('xb') as stream:
        timeline["launch"]=time.monotonic()-start
        p=sp.Popen(cmd,stdin=sp.DEVNULL,stdout=sp.PIPE,stderr=stderr,start_new_session=True,env=env,cwd=work)
        def pump():
            for line in p.stdout:
                q.put(line)
            q.put(None)
        threading.Thread(target=pump,daemon=True).start()
        try:
            while True:
                if time.monotonic()-start>=BUDGET.wall_seconds:
                    meter.violation='WALL_TIMEOUT'
                    break
                try:
                    data=q.get(timeout=.1)
                except queue.Empty:
                    continue
                if data is None:
                    break
                stream.write(data);stream.flush()
                try:
                    event=json.loads(data)
                    elapsed=time.monotonic()-start
                    timeline.setdefault('first_event',elapsed)
                    timeline['last_event']=elapsed
                    if (event['type'],event.get('item',{}).get('type')) in (
                        ('item.completed','agent_message'),('item.started','command_execution')):
                        timeline.setdefault('first_response',elapsed)
                    meter.consume(event)
                except (ValueError,TypeError):
                    meter.failed=True
                if meter.failed or meter.violation in ('UNAPPROVED_TOOL','TOOL_BUDGET'):
                    break
            if meter.violation in (None, 'TOKEN_BUDGET'):
                p.wait(timeout=min(8, max(.01, BUDGET.wall_seconds-(time.monotonic()-start))))
        finally:
            if p.poll() is None:
                os.killpg(p.pid,signal.SIGKILL)
                p.wait()
        return p.returncode

def test_design(path):
    expected=read(path/'case.json')['expected']
    tick=time.monotonic()
    try:
        values,width=measure(path)
        bad=sum(a!=b for a,b in zip(values,expected,strict=True))
        return dict(checked=len(expected),failures=bad,width=width,seconds=time.monotonic()-tick,
                    outcomes=sha256(encoded(values)).hexdigest())
    except (sp.SubprocessError,ValueError,OSError) as err:
        return dict(error=type(err).__name__,seconds=time.monotonic()-tick)

def stage_candidate(base,task,answer):
    path=base/'public-check'
    shutil.copytree(task/'public',path)
    apply_answer(path,answer)
    return path

def run_arm(i,arm):
    task=BASE/i
    base=RUN/(i+arm)
    base.mkdir(mode=0o700)
    private=base/'private'
    private.mkdir(mode=0o700)
    work=base/'work'
    start=time.monotonic()
    inp=setup(work,task)
    trace=record(task/'public')
    case=read(inp/'case.json')
    bad=failures(case['expected'],trace)
    pre=read(task/'precheck.json')
    require(trace['observer']==pre['observer'] and len(bad)==pre['mismatches'],'original drift')
    (inp/'trace.tsv').write_text(table(case,trace))
    require(digest(inp/'trace.tsv')==pre['trace_sha'] and
            sha256(encoded(trace['values'])).hexdigest()==pre['checks']['public_original']['outcomes'],
            'raw observations drift')
    hashes={p.name:digest(p) for p in inp.iterdir()}
    j=bad[0]
    prompt=TASK+'\n'+encoded(dict(checkpoints=len(trace['values']),failures=len(bad),first=j,
         observed=trace['values'][j],expected=case['expected'][j])).decode()
    if arm!='A':
        pre=read(RUN/('preflight-'+i+'.json'))['contexts'][arm]
        body,info=evidence(task/'public',trace,(inp/'spec.md').read_text(),arm)
        require(sha256(body.encode()).hexdigest()==pre['brief_sha'] and
                sha256(encoded(info)).hexdigest()==pre['selection_sha'],'brief drift')
        prompt+='\n'+body
    (private/'prompt.txt').write_text(prompt)
    meter=Telemetry(BUDGET)
    meter.simulations=1
    pre_time=time.monotonic()-start
    meter.eda_seconds=pre_time
    result=dict(project=i,arm=arm,seal=digest(RUN/'seal.json'),model=MODEL,effort=EFFORT,
                public_inputs=hashes,original_failures=len(bad),width=trace['width'],first=j,
                preparation_seconds=pre_time, prompt_sha=digest(private/'prompt.txt'), prompt_bytes=len(prompt.encode()))
    with tempfile.TemporaryDirectory(dir='/var/tmp',prefix='v16-ephemeral-') as tmp:
        home,cx=iso.fresh_home(CLI,work,Path(tmp),Path.home()/'.codex/auth.json')
        env=iso.clean_environment(home,cx)
        require(adapter.login_is_chatgpt(CLI,env),'no isolated ChatGPT login')
        result['isolation']=probe(work,cx,env,task)
        require(time.monotonic()-start<600,'prelaunch timeout')
        cmd=adapter.command(CLI,work,MODEL,EFFORT,prompt)
        cmd[-1:-1]=['--output-schema',str(RUN/'answer-schema.json'),'-o',str(private/'answer.json')]
        save(private/'attempt.json',dict(time=time.time(),command=cmd[1:-1],**result))
        print(i,arm,'attempt',flush=True)
        result['timeline']={}
        rc=collect(cmd,work,private,env,meter,start,result['timeline'])
        result['timeline']['exit']=time.monotonic()-start
        result['event_end_seconds']=time.monotonic()-start
    result.update(exit_code=rc,event_sha=digest(private/'events.jsonl'),
                  model_catalog_warnings=(private/'stderr.log').read_text(errors='ignore').count('failed to refresh available models'))
    result['intact']=hashes=={p.name:digest(p) for p in inp.iterdir()}
    valid=(rc==0 and meter.completed and not meter.failed and meter.session_id and
           meter.violation!='UNAPPROVED_TOOL' and result['intact'] and
           type(meter.input_tokens) is int and type(meter.cached_input_tokens) is int and
           type(meter.output_tokens) is int and 0<=meter.cached_input_tokens<=meter.input_tokens and
           meter.input_tokens>0)
    events=[json.loads(x) for x in (private/'events.jsonl').read_text().splitlines()]
    valid=valid and len([e for e in events if e['type']=='turn.completed'])==1 and events[-1]['type']=='turn.completed'
    valid=valid and all(e.get('item',{}).get('type') in ('command_execution','agent_message','reasoning','todo_list','error')
                        for e in events if e['type'] in ('item.started','item.completed'))
    result['metered']=bool(valid)
    result['bound']=False
    if valid:
        recount(private/'events.jsonl',dict(result,**meter.record(time.monotonic()-start)),set())
    if valid and not meter.violation and time.monotonic()-start < 585:
        try:
            answer=read(private/'answer.json')
            candidate=stage_candidate(base,task,answer)
        except (OSError,TypeError,ValueError,KeyError) as err:
            result['submission_error']=type(err).__name__
        else:
            meter.simulations+=1
            result.update(bound=True, candidate=identity(candidate),public=test_design(candidate))
            meter.eda_seconds+=result['public']['seconds']
    elapsed=time.monotonic()-start
    result['timeline']['validated']=elapsed
    result.update(meter.record(elapsed),end_to_end_seconds=elapsed)
    result['eligible']=bool(valid and not meter.violation and elapsed<=600)
    save(base/'receipt.json',result)
    print(i,arm,{k:result[k] for k in ('metered','tool_calls','input_tokens','cached_input_tokens','output_tokens','wall_clock_seconds','bound','eligible')},flush=True)
    require(valid and meter.violation in (None,'TOKEN_BUDGET'),'stop on isolation, service or metering failure')
    return result

def assess(i,arms):
    require(all(x['public_inputs']==arms['A']['public_inputs'] for x in arms.values()),'input mismatch')
    for key,r in arms.items():
        base=RUN/(i+key)
        if r['bound'] and r['eligible']:
            task=BASE/i
            copy=base/'extra'
            shutil.copytree(base/'public-check',copy)
            for name in ('case.json','bench.sv'):
                shutil.copyfile(task/'private'/name,copy/name)
            require(identity(copy)==r['candidate'],'wrong patch')
            r['extra']=test_design(copy)
            r['matches_reference']=read(task/'precheck.json')['checks']['public_fixed']['tree']==r['candidate']
        r['tests_pass']=r['eligible'] and r['bound'] and all(r[s].get('failures')==0 and
                       r[s].get('width')==r['width'] for s in ('public','extra'))
    save(RUN/('pair-'+i+'.json'),arms)
    print(i,'checks',{k:v['tests_pass'] for k,v in arms.items()},flush=True)

def run(seal):
    verify()
    require(seal==digest(RUN/'seal.json'),'registration mismatch')
    require(len(sys.argv)==4 and sys.argv[3]=='authorized-6-four-arm','explicit approval flag required')
    require(not (RUN/'closed.json').exists() and not (RUN/'started.json').exists(),'attempt already started')
    save(RUN/'started.json',dict(seal=seal,max_attempts=24))
    seen=set()
    for i,order in ORDER.items():
        arms={}
        for arm in order:
            verify()
            require(len(list(RUN.glob('*/private/attempt.json')))==len(seen)<24,'attempt count')
            r=run_arm(i,arm)
            require(r['session_id'] not in seen,'session reused')
            recount(RUN/(i+arm)/"private/events.jsonl",r,seen)
            arms[arm]=r
        assess(i,arms)
    verify()
    save(RUN/'closed.json',{k:digest(RUN/('pair-'+k+'.json')) for k in ORDER})
    print('closed',len(seen),flush=True)
if __name__=='__main__':
    BASE=Path(os.environ["AIC_V16_EVALUATOR"]).resolve()
    RUN=BASE/'trial'
    ROOT=Path.cwd()
    PIN=(BASE/"source.pin").read_text().strip()
    POLICY=read(ROOT/"docs/v1.6/protocol.json")
    ORDER={str(i):s for i,s in enumerate(POLICY["order"],1)}
    BUDGET=Budget(500000,50,2,600)
    CLI=adapter.discover_codex()
    MODEL='gpt-6.2-sol'
    EFFORT='medium'
    if sys.argv[1:]==['freeze']:
        freeze()
    elif sys.argv[1:]==['verify']:
        verify()
    elif sys.argv[1:2]==['run']:
        run(sys.argv[2])
