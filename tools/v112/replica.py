"""A separate frozen experiment. Only share identical measurements within a packet."""
from pathlib import Path
import sys
from hashlib import sha256

from tools.v14r2.isolation import read
from tools.v14r5.packet import packet
from tools.v17.repair import trial
from tools.v19.source import LIMIT

from tools.v14r2.spectrum import encoded, require
from tools.v110.compat import profile
from tools.v110.replica.observer import record
from tools.v112 import search, structural


def run(folder, trace, *, compare=False, cap=192):
    seal = packet(folder)
    require(cap in (24,192) and trace['inputs']==seal, 'packet or budget drift')
    arms = dict(A=(), B=('bank','resource'), C=('structural',),
                D=('bank','resource','structural'))
    channels, errors, cache, trajectories = {}, {}, {}, {}
    results, strict, decisions, accounting = {}, {}, {}, {}
    case = read(folder/'case.json')
    for name,module in dict(search.CHANNELS, structural=structural).items():
        try:
            rows = module.proposals(folder,case,trace)
            require(len(rows)<=LIMIT, 'generator cap')
            channels[name] = rows
        except search.ERRORS as exc:
            if not compare:
                raise
            errors[name] = type(exc).__name__

    def measure(root, rows, expected, width):
        key = sha256(encoded([r['edit'] for r in rows])).hexdigest()
        if key not in cache:
            cache[key] = trial(root,rows,expected,width)
        return cache[key]

    for arm in (arms if compare else ('D',)):
        problem = next((errors[k] for k in ('joint',*arms[arm]) if k in errors),None)
        if problem:
            for n in (24,192) if cap==192 else (24,):
                strict[arm+str(n)] = decisions[arm+str(n)] = dict(error=problem)
            continue
        active = tuple(k for k in arms[arm] if channels[k])
        if active not in trajectories:
            def extend(phase,names):
                return search._combine(phase,names,channels['joint'],[channels[k] for k in active])
            trajectories[active] = search.baseline.run(folder,trace,cap=cap,phase_hook=extend,trial_fn=measure)
        report = trajectories[active]
        results.update(report['results'])
        accounting[arm] = {k:report[k] for k in ('proxy','generation','simulations')}
        for key,raw in report['decisions'].items():
            name = arm+key.removeprefix('rebuild')
            strict[name] = raw
            decisions[name] = search.admit(folder,raw,report['results'])
    require(packet(folder)==seal and set(results)==set(cache), 'packet or trial drift')
    return dict(inputs=seal, decisions=decisions, strict=strict, results=results,
                channels=channels, errors=errors, accounting=accounting,
                simulations=1+sum(v[0]['simulations'] for v in cache.values()))


def main():
    root = Path('/public')
    require(not Path('/private').exists() and not Path('/source/tests').exists()
            and not Path('/source/tools/v112/evaluate.py').exists(), 'unexpected input')
    with profile(sys.argv[1]):
        result = run(root,record(root),compare=True)
    sys.stdout.buffer.write(encoded(dict(result,profile=sys.argv[1])))
