"""Read-only capability lists. The training process sees only canonical training vectors."""
from pathlib import Path
import inspect
import sys
import subprocess
import pyslang

from runtime.phase16 import read, digest
from runtime.phase16f import canonical_sha, items_from, exact_delivery
from runtime.phase16q import QUERIES, query_run
from tools.v12.phase23 import packet
from tools.v12.transfer.predict import deliver
from tools.v12.offline import write
from tools.v13.isolate import ROOT, _code, _public, _directory, _require
from runtime.phase9_offline import keyword_ranking, waveform_baseline

POLICY = ROOT/'configs/v1.4/protocol.json'
ARMS = ('forward', 'reverse')
ENV = {'PATH':'/usr/bin', 'LANG':'C.UTF-8'}


def bridge():
    """Export unmodified production functions without importing the historical evaluators."""
    imports = ('import hashlib, json, time, re\nfrom runtime.evidence.context_budget import cost\n'
               'from runtime.evidence.evidence_packet import rtl_candidates\n'
               'from runtime.localization.ranking_forensics import key\n')
    return imports + 'QUERIES = '+repr(QUERIES)+'\n' + '\n'.join(
        inspect.getsource(f) for f in (canonical_sha, items_from, exact_delivery, query_run, packet, deliver, keyword_ranking, waveform_baseline))


def code():
    paths = [p for p in _code('5') if str(p).startswith('runtime/') and
             not p.name.startswith(('phase','campaign_evaluator'))]
    paths += [Path('tools')/(p+'.py') for p in (
        'v12/transfer/localize','v13/monitor','v13/drivers','v13/portfolio','v13/structure',
        'v14/admit','v14/rank_infer','v14/worker')]
    return {str(p):digest(ROOT/p) for p in paths}


def sandbox(mounts):
    cmd = ['bwrap','--unshare-all','--die-with-parent','--proc','/proc','--dev','/dev',
           '--tmpfs','/tmp','--setenv','HOME','/tmp','--setenv','PATH','/usr/bin',
           '--setenv','PYTHONDONTWRITEBYTECODE','1']
    dirs = (Path('/usr'),Path('/lib64'),Path(sys.prefix).resolve(),Path(pyslang.__file__).resolve().parents[1])
    cmd += ['--setenv','PYTHONPATH',str(dirs[-1])]
    for d in dict.fromkeys(dirs):
        _require(d != Path('/') and not ROOT.is_relative_to(d), 'isolate interpreter')
        cmd += ['--ro-bind',str(d),str(d)]
    for dest, src in mounts.items():
        _require(not src.is_symlink() and src.exists() and not any(src.resolve().is_relative_to(d.resolve())
                 for d in dirs), 'unsafe mount')
        cmd += ['--ro-bind',str(src.resolve()),dest]
    return cmd


def snapshot(src, weights, extract):
    names = _public(src/'public')
    waves = None
    if not extract and (src/'waves').exists():
        wave = src/'waves'
        _directory(wave, {'waves.json'} | {n+'.vcd' for n in names})
        _require(read(wave/'waves.json') == {n:digest(wave/(n+'.vcd')) for n in names}, 'wave seal')
        waves = digest(wave/'waves.json')
    return dict(public=digest(src/'public/public.json'), code=canonical_sha(code()),
                bridge=canonical_sha(bridge()), policy=digest(POLICY), waves=waves,
                model=digest(weights) if weights else None, features=extract,
                network='unshared', count=len(names))


def validate(dst, src, weights=None, extract=False):
    seal = snapshot(src, weights, extract)
    _require(read(dst/'inputs.json') == seal and (dst/'bridge.py').read_text() == bridge(), 'input drift')
    names = read(src/'public/public.json')
    hashes = set()
    for order in ARMS:
        side = dst/order
        _directory(side, {'freeze.json','perf.json'} | {n+'.json' for n in names})
        _require(read(side/'freeze.json') == {n:digest(side/(n+'.json')) for n in names}, 'prediction drift')
        _require(read(side/'perf.json').keys()==names.keys(), 'perf scope')
        hashes.add(digest(side/'freeze.json'))
    _require(len(hashes)==1, 'order mismatch')
    return dict(**seal, predictions=hashes.pop(), perf=[digest(dst/o/'perf.json') for o in ARMS])


def predict(dst, src, weights=None, extract=False):
    dst.mkdir(mode=0o700, parents=True)
    seal = snapshot(src, weights, extract)
    write(dst/'inputs.json',seal)
    (dst/'bridge.py').write_text(bridge())
    mounts = {'/code/'+p:ROOT/p for p in code()}
    mounts['/code/runtime/phase9_offline.py'] = dst/'bridge.py'
    mounts.update({'/packets':src/'public', '/code/bridge.py':dst/'bridge.py','/policy.json':POLICY})
    if weights:
        mounts['/model.json'] = weights
    if seal['waves']:
        mounts['/waves'] = src/'waves'
    cmd = sandbox(mounts) + ['--chdir','/code']
    for order in ARMS:
        out = dst/order
        out.mkdir(mode=0o700)
        subprocess.run(cmd + ['--bind',str(out.resolve()),'/output','--',sys.executable,'-B','-m',
                       'tools.v14.worker','features' if extract else 'rank',order], env=ENV, check=True)
        _require(seal == snapshot(src, weights, extract), 'input changed')
    write(dst/'receipt.json',validate(dst, src, weights, extract))
