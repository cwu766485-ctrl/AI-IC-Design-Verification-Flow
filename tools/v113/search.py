"""V1.13 bounded ablation. No decision consumes a different arm's untried observations."""
from hashlib import sha256

from tools.v14r2.isolation import read
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import packet
from tools.v17.repair import trial
from tools.v19.search import weave
from tools.v19.source import LIMIT
from tools.v111.search import augment, admit
from tools.v112 import search as prior, structural
from tools.v113 import induction, transactions

BASE = ('joint', 'bank', 'resource', 'structural')
ARMS = dict(A=BASE, B=(*BASE, 'induction'), C=(*BASE, 'transactions'),
            D=(*BASE, 'induction', 'transactions'))
CHANNELS = dict(prior.CHANNELS, structural=structural, induction=induction, transactions=transactions)


def run(folder, trace, *, compare=False, cap=192):
    seal = packet(folder)
    require(cap in (24, 192) and trace['inputs'] == seal, 'packet or budget drift')
    case = read(folder / 'case.json')
    channels, errors = {}, {}
    for name, module in CHANNELS.items():
        try:
            proposals = module.proposals(folder, case, trace)
            require(len(proposals) <= LIMIT, 'channel limit')
            channels[name] = proposals
        except prior.ERRORS as exc:
            if not compare:
                raise
            errors[name] = type(exc).__name__
    index, results, accounting, decisions, strict, trajectories = {}, {}, {}, {}, {}, {}

    def measure(root, rows, expected, width):
        key = sha256(encoded([r['edit'] for r in rows])).hexdigest()
        if key not in index:
            index[key] = trial(root, rows, expected, width)
        return index[key]

    for arm in (ARMS if compare else ('D',)):
        error = next((errors[key] for key in ARMS[arm] if key in errors), None)
        if error:
            for n in (24, 192) if cap == 192 else (24,):
                strict[arm+str(n)] = decisions[arm+str(n)] = dict(error=error)
            continue
        extra = tuple(k for k in ARMS[arm] if k not in BASE and channels[k])
        if extra not in trajectories:
            def extend(phase, names):
                old = prior._combine(phase, names, channels['joint'],
                                     [channels[k] for k in BASE[1:] if channels[k]])
                return augment(old, names, weave([channels[k] for k in extra])) if extra else old

            trajectories[extra] = prior.baseline.run(folder, trace, cap=cap,
                                                     phase_hook=extend, trial_fn=measure)
        report = trajectories[extra]
        results.update(report['results'])
        accounting[arm] = {k: report[k] for k in ('proxy', 'generation', 'simulations')}
        for key, raw in report['decisions'].items():
            name = arm + key.removeprefix('rebuild')
            strict[name] = raw
            decisions[name] = admit(folder, raw, report['results'])
    require(packet(folder) == seal and results.keys() == index.keys(), 'simulation or source drift')
    return dict(inputs=seal, decisions=decisions, strict=strict, results=results,
                channels=channels, errors=errors, accounting=accounting,
                simulations=1 + sum(item[0]['simulations'] for item in index.values()))
