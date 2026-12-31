"""Post hoc replay of five public proposal generators, without search or patch tests."""
import argparse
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
from tools.v19.evaluate import code_tree, FROZEN
from tools.v19.reach import DOC, changes
from tools.v19.source import identity

WORKER = """
import sys
sys.path.insert(0, '/source')
from pathlib import Path
from hashlib import sha256
from tools.v14r6.observe import record
from tools.v14r2.isolation import read
from tools.v14r2.spectrum import encoded
from tools.v19.search import alternate, new_candidates
from tools.v19.source import symbols_preserved
root=Path('/public')
assert not Path('/private').exists()
assert not any(Path('/source/tools/v19').glob('history*'))
trace=record(root)
channels,names=alternate(root,read(root/'case.json'),trace)
kept={}
for arm in ('symbolic','blocks'):
    kept[arm]=[p for p in new_candidates(channels,arm)
               if p['kind'].startswith('param-') or symbols_preserved(p['edits'],names)]
sys.stdout.buffer.write(encoded(dict(inputs=trace['inputs'],channels=channels,kept=kept,
    observation=sha256(encoded(trace['values'])).hexdigest())))
"""


def generate(public, code):
    inputs = packet(public)
    exe = Path(shutil.which('iverilog')).resolve()
    prefix = exe.parent.parent
    mounts = {'/source':code, '/public':public}
    if not prefix.is_relative_to('/usr'):
        for name in ('bin/iverilog','bin/vvp','lib/ivl'):
            mounts[str(prefix/name)] = prefix/name
    cmd = sandbox(mounts) + ['--symlink','usr/bin','/bin','--chdir','/source',
          '--setenv','PATH',str(exe.parent)+':/usr/bin','--',sys.executable,'-B','-c',WORKER]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=600,
                          env={'LANG':'C.UTF-8','PATH':'/usr/bin'}, check=True)
    replay = json.loads(proc.stdout)
    require(packet(public) == replay['inputs'] == inputs, 'public drift')
    return replay


def coverage(keys, sites, ambiguous):
    overlaps = [{(f,n) for f,n,_ in key} & sites for key in keys]
    best = max(map(len,overlaps), default=0)
    return dict(count=len(overlaps), touching=sum(map(bool,overlaps)),
                touched_union=len(set().union(*overlaps)), most_together=best,
                complete=None if ambiguous or not sites else best == len(sites))


def summarize(replay, recorded, sites, ambiguous):
    channels = replay['channels']
    require(replay['inputs'] == recorded['inputs'] and
            {k:len(v) for k,v in channels.items()} == recorded['generation'], 'generation drift')
    channel_keys = {k:{identity(p['edits']) for p in rows} for k,rows in channels.items()}
    arms = {}
    for k,rows in replay['kept'].items():
        active = {'parameters','geometry','bounds'}
        if k == 'blocks':
            active.update(['qualifiers','blocks'])
        pool = set().union(*(channel_keys[name] for name in active))
        kept = {identity(p['edits']) for p in rows}
        require(kept <= pool and len(kept) == len(rows), 'novel pool drift')
        tried = {identity(recorded['results'][h]['edits'])
                 for h in recorded['decisions'][k]['attempts']}
        arms[k] = {stage:coverage(keys,sites,ambiguous) for stage,keys in
                   [('generated',pool),('eligible',kept),('filtered',pool-kept),
                    ('tried',kept & tried),('untried',kept-tried)]}
    return dict(channels={k:coverage(keys,sites,ambiguous) for k,keys in channel_keys.items()},
                arms=arms)


def inventory(a,b,choices,out):
    out.mkdir(mode=0o700)
    groups = {'a':a,'b':b}
    pins = read(DOC/'offline/pins.json')
    sealed = {}
    with TemporaryDirectory() as tmp:
        code = Path(tmp)/'frozen'
        source = code_tree(code)
        for g,root in groups.items():
            raw = choices/(g+'choices')
            require(digest(raw/'seal.json') == pins[g], 'choice drift')
            seal = read(raw/'seal.json')
            require(seal['code'] == source and seal['source'] == FROZEN, 'code drift')
            require(set(seal['decisions']) == set(read(root/'ids.json')), 'scope drift')
            for uid,pin in seal['decisions'].items():
                path = raw/(uid+'.json')
                require(uid not in sealed and pin == digest(path), 'record drift')
                public = root/uid/'public'
                record = read(path)
                require(packet(public) == record['inputs'], 'input drift')
                save(out/(uid+'.json'), generate(public,code))
                sealed[uid] = (root/uid, record)
    require(len(sealed) == 7, 'missing project')
    save(out/'seal.json', dict(code=source, worker=sha256(WORKER.encode()).hexdigest(),
        outputs={uid:digest(out/(uid+'.json')) for uid in sealed}))
    # All workers have exited before accessing the reference.
    for g,root in groups.items():
        expected = read(DOC/'selection.json')[g]['files']
        require({str(p.relative_to(root)):digest(p) for p in root.rglob('*') if p.is_file()} == expected,
                'sample drift')
    result = {}
    for uid,(path,record) in sealed.items():
        files = sources(read(path/'public/case.json'))
        sites, meta = changes({f:(path/'public'/f).read_text() for f in files},
                              {f:(path/'private/rtl'/f).read_text() for f in files})
        result[uid] = summarize(read(out/(uid+'.json')),record,sites,meta['unequal_hunks'])
    return dict(rows=result,seal=digest(out/'seal.json'),original_observations=len(sealed),
                new_patch_simulations=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('a','b','choices','out'):
        parser.add_argument(name,type=Path)
    print(json.dumps(inventory(**vars(parser.parse_args())),indent=2,sort_keys=True))
