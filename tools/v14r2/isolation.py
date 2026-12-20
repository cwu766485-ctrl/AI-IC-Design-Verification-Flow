"""Read-only packet seal and disconnected inference, including single-case use."""
import hashlib
import inspect
import json
from pathlib import Path
import re
import subprocess
import sys

from runtime.localization.ranking_forensics import key
from tools.v14.isolate import ENV, sandbox
from tools.v14r2.spectrum import encoded, require

ROOT = Path(__file__).resolve().parents[2]
CFG = ROOT/'configs/v1.4/r2'
POLICY = CFG/'protocol.json'
MODULES = {
    'runtime/evidence':'event_extractor evidence_store log_parser excerpt_resolver',
    'runtime/hardware':'compile_manifest graph_store hierarchy rtl_ast signal_dependency symbol_index',
    'runtime/waveform':'waveform_index vcd_reader',
    'runtime/localization':'temporal_slice',
    'runtime/v12':'pool',
    'tools/v13':'portfolio drivers',
    'tools/v14r2':'spectrum worker'
}
SOURCE = [Path(folder)/(m+'.py') for folder, modules in MODULES.items() for m in modules.split()]


def read(p):
    return json.loads(p.read_text())


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def save(p, obj):
    with p.open('xb') as f:
        f.write(encoded(obj))


def method():
    return dict(programs={str(p):digest(ROOT/p) for p in SOURCE}, policy=digest(POLICY),
                key_sha256=hashlib.sha256(inspect.getsource(key).encode()).hexdigest(),
                python=sys.version.split()[0], network='bwrap --unshare-all')


def inputs(folder):
    require(folder.is_dir() and not folder.is_symlink(),'invalid root')
    files = {p.name for p in folder.iterdir()}
    require({'case.json','unit.sv'}<=files<={'case.json','unit.sv','trace.vcd'},'unexpected input')
    for p in folder.iterdir():
        require(p.is_file() and not p.is_symlink() and p.stat().st_nlink==1,'unsafe file')
    return {name:digest(folder/name) for name in sorted(files)}


def packets(public):
    require(public.is_dir() and not public.is_symlink(),'no public packets')
    items = {}
    for folder in sorted(public.iterdir()):
        require(re.fullmatch('[0-9a-f]{24}',folder.name),'invalid packet id')
        items[folder.name] = inputs(folder)
    require(items,'empty input')
    return items


def validate(public,out):
    original = read(out/'inputs.json')
    require(original==dict(method=method(),packets=packets(public)), 'inputs changed')
    require((out/'key.py').read_text()==inspect.getsource(key),'adapter changed')
    names = original['packets'].keys()
    ids = set()
    for order in ('forward','reverse'):
        folder = out/order
        require({p.name for p in folder.iterdir()}=={'timings.json'}|{n+'.json' for n in names}
                and names==read(folder/'timings.json').keys(), 'missing prediction')
        ids.add(hashlib.sha256(encoded({n:digest(folder/(n+'.json')) for n in names})).hexdigest())
    require(len(ids)==1,'order dependence')
    return dict(inputs=digest(out/'inputs.json'),predictions=ids.pop(),count=len(names),
                times=[digest(out/order/'timings.json') for order in ('forward','reverse')])


def launch(out, mapping, orders):
    # Export only the three-field key function from the old evaluator module.
    (out/'key.py').write_text(inspect.getsource(key))
    mounts = {'/code/'+str(p):ROOT/p for p in SOURCE}
    mounts['/code/runtime/localization/ranking_forensics.py'] = out/'key.py'
    cmd = sandbox({**mounts,**mapping,'/policy.json':POLICY})+['--chdir','/code']
    for order in orders:
        target = out/order
        target.mkdir(mode=0o700)
        subprocess.run(cmd+['--bind',str(target.resolve()),'/output','--',sys.executable,
                       '-B','-m','tools.v14r2.worker',order],check=True,env=ENV,timeout=600)


def execute(public,out):
    out.mkdir(mode=0o700,parents=True)
    save(out/'inputs.json',dict(method=method(),packets=packets(public)))
    launch(out,{'/inputs':public},('forward','reverse'))
    save(out/'receipt.json',validate(public,out))


def assist(folder,out):
    """Return one compact advisory only if supported. No direct-model invocation."""
    seal = inputs(folder)
    require(not out.resolve().is_relative_to(folder.resolve()),'output inside input')
    out.mkdir(mode=0o700,parents=True)
    launch(out,{'/inputs/local':folder},('forward',))
    require(seal==inputs(folder),'input changed')
    result = read(out/'forward/local.json')
    response = dict(route=result['route'],status=result['status'],evidence=result['compact'])
    save(out/'advice.json',response)
    save(out/'seal.json',dict(inputs=seal,method=method(),advice=digest(out/'advice.json')))
    return response
