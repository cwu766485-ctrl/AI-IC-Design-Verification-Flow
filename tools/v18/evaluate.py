"""Run public-only, one-task worker sandboxes. Seal decisions before evaluation."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from tools.v14.isolate import sandbox
from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import packet, sources
from tools.v17.evaluate import test_extra
from tools.v18.search import ARMS, CLASSES
from tools.v17.attribution import key as edit_key, diagnose
from tools.v17.repair import choose

ROOT = Path(__file__).resolve().parents[2]
FROZEN = 'd16aa93a12697b9d511656c3cfbd33a789828392'
WORKER = """
import sys
sys.path.insert(0, '/source')
from pathlib import Path
from tools.v14r6.observe import record
from tools.v18.search import run
from tools.v14r2.spectrum import encoded
root = Path('/public')
assert not Path('/private').exists() and not Path('/source/tools/v17/holdout.py').exists()
for ver in ('v17','v18'):
    for mod in ('holdout','upstream','evaluate'):
        assert not Path('/source/tools',ver,mod+'.py').exists()
result=run(root,record(root))
result.pop('elapsed')
sys.stdout.buffer.write(encoded(result))
"""


def isolated(src, code):
    before = packet(src)
    exe = Path(shutil.which('iverilog')).resolve()
    prefix = exe.parent.parent
    mounts = {'/source':code, '/public':src}
    if not prefix.is_relative_to('/usr'):
        for name in ('bin/iverilog','bin/vvp','lib/ivl'):
            mounts[str(prefix/name)] = prefix/name
    cmd = sandbox(mounts) + ['--symlink','usr/bin','/bin','--chdir','/source',
          '--setenv','PATH',str(exe.parent)+':/usr/bin','--',sys.executable,'-B','-c',WORKER]
    proc = subprocess.run(cmd,stdin=subprocess.DEVNULL, capture_output=True, timeout=600,
                          env={'LANG':'C.UTF-8','PATH':'/usr/bin'})
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode(errors='replace')[-1000:])
    result = json.loads(proc.stdout)
    require(packet(src)==result['inputs']==before, 'changed worker inputs')
    return result


def code_tree(out):
    out.mkdir()
    data = subprocess.check_output(['git','archive',FROZEN,'tools','runtime','configs',
                                    'skills/rtl-ppa-optimization/scripts','docs/v1.6/policy.json',
                                    ':(exclude)tools/v17/holdout.py',':(exclude)tools/v17/upstream.py',
                                    ':(exclude)tools/v17/evaluate.py'],cwd=ROOT)
    subprocess.run(['tar','-xf','-','-C',str(out)],input=data,check=True)
    return sha256(data).hexdigest()


def select(public, out, jobs):
    ids = read(public/'ids.json')
    require(ids and len(set(ids))==len(ids) and all(
        Path(i).name==i and i not in ('.','..') for i in ids),'invalid ids')
    out.mkdir(mode=0o700)
    with TemporaryDirectory() as tmp:
        code = Path(tmp)/'frozen'
        source = code_tree(code)
        def process(key):
            folder = public/key/'public'
            try:
                result = isolated(folder,code)
            except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
                print(key, type(exc).__name__, str(exc)[-600:],flush=True)
                result = dict(inputs=packet(folder),error=type(exc).__name__)
            save(out/(key+'.json'), result)
            print(key, 'recorded', flush=True)
        with ThreadPoolExecutor(max_workers=jobs) as executor:
            list(executor.map(process,ids))
    save(out/'seal.json',dict(code=source,source=FROZEN,worker=sha256(WORKER.encode()).hexdigest(),
         decisions={i:digest(out/(i+'.json')) for i in ids}))
    print('decisions',digest(out/'seal.json'),flush=True)


def targets(path):
    """Privileged textual diagnostic only. Unequal line counts preclude substitution."""
    changed = set()
    for f in sources(read(path/'public/case.json')):
        left,right = [(d/f).read_text().splitlines() for d in (path/'public',path/'private/rtl')]
        if len(left)!=len(right):
            return None
        changed.update((f,i,b.strip()) for i,(a,b) in enumerate(zip(left,right,strict=True),1)
                       if a.strip()!=b.strip())
    require(changed,'no reference delta')
    return changed


def coverage(target, vocabulary):
    classes = {k:{edit_key(e['edit']) for e in v} for k,v in vocabulary.items()}
    require(classes.keys()=={'v17',*CLASSES}, 'invalid channels')
    pools = dict(v17=classes['v17'], union=set.union(*classes.values()))
    for kind in CLASSES:
        pools['without_'+kind] = set.union(*(s for k,s in classes.items() if k!=kind))
    report = {}
    for name,v in pools.items():
        report[name]=dict(size=len(v),lines=len(target & v) if target else None,
                          complete=bool(target and len(target)<=2 and target<=v))
    return report, pools


def verify_one(path, record, fixtures):
    require(packet(path/'public')==record['inputs'],'input drift')
    if 'error' in record:
        return dict(error=record['error'])
    results, decisions = record['results'], record['decisions']
    require(set(decisions)==set(ARMS) and set(results)==set().union(
        *(set(x['attempts']) for x in decisions.values())), 'arm or attempt drift')
    for h,r in results.items():
        require(sha256(encoded(r['edits'])).hexdigest()==h and 1<=len(r['edits'])<=2 and
                r['simulations'] in (0,1),'invalid trial')
    require(record['simulations']==1+sum(r['simulations'] for r in results.values()),'run count')
    proxy=record['proxy']
    require(0<=proxy['single']<=192 and 0<=proxy['pairs']<=64 and proxy['checkpoints']<=48
            and proxy['baseline_checks']<=10, 'proxy budget')
    if proxy['status']!='MATCHED':
        require(decisions['expanded']==decisions['guided'] and not (proxy['single'] or proxy['pairs']),
                'fallback drift')
    target = targets(path)
    vocab,pools=coverage(target,record['vocabulary'])
    require(vocab['union']['size']==record['pool'], 'candidate count drift')
    seen,summary={},{}
    for arm in ARMS:
        choice=decisions[arm]
        tried=choice['attempts']
        require(len(tried)==len(set(tried))<=24 and all(
            choice[k]==v for k,v in choose(tried,results).items()), 'verdict drift')
        offered = [{edit_key(e) for e in results[h]['edits']} for h in tried]
        available=pools['v17' if arm=='v17' else 'union']
        require(all(len(q)==len(results[h]['edits']) and q<=available
                    for h,q in zip(tried,offered,strict=True)), 'unregistered proposal')
        paired=sum(len(e)==2 for e in offered)
        require(paired<=8 and len(tried)-paired<=16, 'stage budget')
        h=choice['selected']
        meta=dict(status=choice['status'],attempts=len(tried),public_passes=choice['passing'],
                  attempts_paired=paired,passed=False,selected=h,
                  invalid=sum(results[j]['status'] not in ('PASS','FAIL') for j in tried))
        if h:
            patch=results[h]
            if h not in seen:
                seen[h]=test_extra(path,patch,fixtures)
            meta.update(passed=all(x['passed'] for x in seen[h].values()),sites=len(patch['edits']),
                        files=len({e['file'] for e in patch['edits']}),tree=patch['tree'],extra=seen[h],
                        exact_selected=target=={edit_key(e) for e in patch['edits']})
        if target and len(target)<=2:
            meta['diagnostic']=diagnose(target,available,offered,meta)
        else:
            meta['diagnostic']=dict(first='verified' if meta['passed'] else 'outside_line_budget',
                                    exact_pair=False)
        summary[arm]=meta
    return dict(arms=summary,public_runs=record['simulations'],unique_selected=len(seen),
                proxy=proxy,coverage=vocab,sites=len(target) if target else None)


def verify(data, selected, pin, jobs, fixtures):
    require(digest(selected/'seal.json')==pin, 'unsealed choices')
    seal = read(selected/'seal.json')
    require(seal['worker']==sha256(WORKER.encode()).hexdigest(), 'worker drift')
    with TemporaryDirectory() as tmp:
        require(seal['code']==code_tree(Path(tmp)/'source'), 'code drift')
    ids = read(data/'ids.json')
    require(len(set(ids))==len(ids) and set(ids)==set(seal['decisions']) and
            seal['source']==FROZEN and all(i==Path(i).name and i not in ('.','..') for i in ids), 'scope')
    def check(i):
        file = selected/(i+'.json')
        require(digest(file)==seal['decisions'][i], 'selection drift')
        return verify_one(data/i,read(file),fixtures)
    with ThreadPoolExecutor(max_workers=jobs) as executor:
        rows = dict(zip(ids,executor.map(check,ids),strict=True))
    return dict(pin=pin,fixtures=fixtures,rows=rows)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('select','verify'))
    p.add_argument('data',type=Path)
    p.add_argument('selected',type=Path)
    p.add_argument('--pin')
    p.add_argument('--jobs',type=int,default=6)
    args=p.parse_args()
    if args.action=='select':
        select(args.data,args.selected,args.jobs)
    else:
        fixtures=['private','stress']
        print(json.dumps(verify(args.data,args.selected,args.pin,args.jobs,fixtures),indent=2,sort_keys=True))
