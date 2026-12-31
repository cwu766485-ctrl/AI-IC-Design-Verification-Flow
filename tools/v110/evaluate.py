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
from tools.v110.search import ARMS
from tools.v110.compat import profile
from tools.v110.cohorts import hashes
from tools.v19.source import identity
from tools.v17.repair import choose

ROOT = Path(__file__).resolve().parents[2]
FROZEN = '7dfd0f07aa0d12060c45754c569052ccb727b555'
DOC = ROOT/'docs/v1.10'


def modes(data, ids):
    profiles = read(DOC/'preflight.json')
    keys = set(ids) & set(profiles)
    if keys:
        pins = read(DOC/'selection.json')
        actual = hashes(data)
        require(keys==set(ids) and any(group['files']==actual for group in pins.values()),
                'fresh cohort changed')
    return {uid:profiles.get(uid,{}).get('profile','strict') for uid in ids}


WORKER = """
import sys
sys.path.insert(0, '/source')
from pathlib import Path
from tools.v14r6.observe import record
from tools.v110.search import run
from tools.v14r2.spectrum import encoded
root = Path('/public')
assert not Path('/private').exists() and not Path('/source/tools/v17/holdout.py').exists()
for ver in ('v17','v18'):
    for mod in ('holdout','upstream','evaluate'):
        assert not Path('/source/tools',ver,mod+'.py').exists()
assert not any(Path('/source/tools/v19').glob('history*'))
from tools.v110.compat import profile
assert not any(Path('/source/tools/v110').glob('history*'))
with profile(sys.argv[1]):
    result=run(root,record(root),compare=True)
result['profile']=sys.argv[1]
sys.stdout.buffer.write(encoded(result))
"""


def isolated(src, code, mode, worker=WORKER):
    before = packet(src)
    exe = Path(shutil.which('iverilog')).resolve()
    prefix = exe.parent.parent
    mounts = {'/source':code, '/public':src}
    if not prefix.is_relative_to('/usr'):
        for name in ('bin/iverilog','bin/vvp','lib/ivl'):
            mounts[str(prefix/name)] = prefix/name
    cmd = sandbox(mounts) + ['--symlink','usr/bin','/bin','--chdir','/source',
          '--setenv','PATH',str(exe.parent)+':/usr/bin','--',sys.executable,'-B','-c',worker,mode]
    proc = subprocess.run(cmd,stdin=subprocess.DEVNULL, capture_output=True, timeout=600,
                          env={'LANG':'C.UTF-8','PATH':'/usr/bin'})
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode(errors='replace')[-1000:])
    result = json.loads(proc.stdout)
    require(packet(src)==result['inputs']==before, 'changed worker inputs')
    return result


def code_tree(out, version=FROZEN):
    out.mkdir()
    data = subprocess.check_output(['git','archive',version,'tools','runtime','configs',
                                    'skills/rtl-ppa-optimization/scripts','docs/v1.6/policy.json',
                                    ':(exclude)tools/v17/holdout.py',':(exclude)tools/v17/upstream.py',
                                    ':(exclude)tools/v17/evaluate.py',
                                    ':(exclude)tools/v18/upstream.py',':(exclude)tools/v18/holdout.py',
                                    ':(exclude)tools/v18/evaluate.py',
                                    ':(exclude)tools/v19/history*.py',':(exclude)tools/v19/cohorts.py',
                                    ':(exclude)tools/v19/evaluate.py',':(exclude)tools/v19/robustness.py',
                                    ':(exclude)tools/v19/inventory.py',':(exclude)tools/v19/reach.py',
                                    ':(exclude)tools/v19/replay.py'],cwd=ROOT)
    subprocess.run(['tar','-xf','-','-C',str(out)],input=data,check=True)
    # Later snapshots contain an earlier batch's evaluator code.
    if version!=FROZEN:
        for path in (out/'tools/v110').glob('*.py'):
            if path.name not in {'__init__.py','__main__.py','assist.py','state.py','capture.py',
                                 'events.py','search.py','compat.py','align.py'}:
                path.unlink()
    return sha256(data).hexdigest()


def select(public, out, jobs, *, version=FROZEN, worker=WORKER, profiles=modes):
    ids = read(public/'ids.json')
    require(ids and len(set(ids))==len(ids) and all(
        Path(i).name==i and i not in ('.','..') for i in ids),'invalid ids')
    adapters = profiles(public, ids)
    out.mkdir(mode=0o700)
    with TemporaryDirectory() as tmp:
        code = Path(tmp)/'frozen'
        source = code_tree(code, version)
        def process(key):
            folder = public/key/'public'
            try:
                if adapters[key]=='blocked':
                    result = dict(inputs=packet(folder),error='PREFLIGHT_BLOCKED')
                else:
                    result = isolated(folder,code,adapters[key],worker)
            except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
                print(key, type(exc).__name__, str(exc)[-600:],flush=True)
                result = dict(inputs=packet(folder),error=type(exc).__name__)
            save(out/(key+'.json'), result)
            print(key, 'recorded', flush=True)
        with ThreadPoolExecutor(max_workers=jobs) as executor:
            list(executor.map(process,ids))
    save(out/'seal.json',dict(code=source,source=version,worker=sha256(worker.encode()).hexdigest(),
         decisions={i:digest(out/(i+'.json')) for i in ids}))
    print('decisions',digest(out/'seal.json'),flush=True)


def reference(path,case):
    """Evaluator-only comparison of whole file contents, including the unchanged files."""
    return {f:digest(path/'private/rtl'/f) for f in sources(case)}


LIMITS=dict.fromkeys(ARMS,24)


def verify_one(path,record,fixtures,limits=LIMITS):
    require(packet(path/'public')==record['inputs'],'public drift')
    if 'error' in record:
        return dict(error=record['error'])
    source=read(path/'public/case.json')
    for f in fixtures:
        other=read(path/f/'case.json')
        require(sources(other)==sources(source) and other['top']==source['top'],'changed design')
    require(len({digest(path/k/'bench.sv') for k in ['public',*fixtures]})==3,'duplicate fixture')
    reference_files=reference(path,source)
    truth=sha256(encoded(reference_files)).hexdigest()
    changed=sum(digest(path/'public'/f)!=h for f,h in reference_files.items())
    require(changed>0,'empty reference')
    cache=record['results']
    decisions=record['decisions']
    require(set(decisions)==set(limits) and set(cache)==set().union(
        *(set(x.get('attempts',[])) for x in decisions.values())),'trial scope')
    for h,c in cache.items():
        edits=c['edits']
        require(h==sha256(encoded(edits)).hexdigest() and 1<=len(edits)<=8 and
                len({(e['file'],e['line']) for e in edits})==len(edits)
                and c['simulations'] in (0,1),'trial integrity')
    require(record['simulations']==1+sum(v['simulations'] for v in cache.values()),'cache count')
    require(record['proxy']['single']<=192 and record['proxy']['fit']<=10 and
            all(n<=160 for n in record['generation'].values()),'proposal budget')
    summary,seen={},{}
    for arm,choice in decisions.items():
        if 'error' in choice:
            summary[arm]=dict(error=choice['error'],passed=False)
            continue
        tried=choice['attempts']
        require(len(tried)==len(set(tried))<=limits[arm] and set(choice['kinds'])==set(tried) and
                choice['proxy_pairs']<=64 and all(choice[k]==v for k,v in choose(tried,cache).items())
                and len({identity(cache[h]['edits']) for h in tried})==len(tried),'verdict drift')
        h=choice['selected']
        trials=[dict(hash=j,kind=choice['kinds'][j],lines=len(cache[j]['edits']),
                     files=len({e['file'] for e in cache[j]['edits']}),status=cache[j]['status'],
                     simulations=cache[j]['simulations'],errors=cache[j].get('wrong_bits'),
                     tree=cache[j].get('tree')) for j in tried]
        meta=dict(status=choice['status'],attempts=len(tried),public_passes=choice['passing'],
                  blocked=choice['blocked'],proxy_pairs=choice['proxy_pairs'],passed=False,selected=h,
                  trials=trials)
        if h:
            patch=cache[h]
            if h not in seen:
                seen[h]=test_extra(path,patch,fixtures)
            meta.update(extra=seen[h],passed=all(r['passed'] for r in seen[h].values()),
                        lines=len(patch['edits']),tree=patch['tree'],kind=choice['kinds'][h],
                        identical_to_upstream=truth==patch['tree'])
        summary[arm]=meta
    return dict(arms=summary,profile=record['profile'],public_runs=record['simulations'],unique_selected=len(seen),
                reference_files_changed=changed,reference_tree=truth,
                proxy=record['proxy'],prior=record['prior'],generation=record['generation'])


def verify(data, selected, pin, jobs, fixtures, *, version=FROZEN, worker=WORKER,
           profiles=modes, limits=LIMITS):
    require(digest(selected/'seal.json')==pin, 'unsealed choices')
    seal = read(selected/'seal.json')
    require(seal['worker']==sha256(worker.encode()).hexdigest(), 'worker drift')
    with TemporaryDirectory() as tmp:
        require(seal['code']==code_tree(Path(tmp)/'source', version), 'code drift')
    ids = read(data/'ids.json')
    require(len(set(ids))==len(ids) and set(ids)==set(seal['decisions']) and
            seal['source']==version and all(i==Path(i).name and i not in ('.','..') for i in ids), 'scope')
    adapters=profiles(data, ids)
    def check(i):
        file = selected/(i+'.json')
        require(digest(file)==seal['decisions'][i], 'selection drift')
        row=read(file)
        if 'error' in row:
            return verify_one(data/i,row,fixtures,limits)
        require(row['profile']==adapters[i],'profile drift')
        with profile(adapters[i]):
            return verify_one(data/i,row,fixtures,limits)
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
