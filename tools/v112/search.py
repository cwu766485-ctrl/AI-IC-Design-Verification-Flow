"""Paired, fixed-budget search over original, bank, resource and combined queues."""
from hashlib import sha256

from tools.v14r2.isolation import read
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import packet
from tools.v17.repair import trial
from tools.v19.search import weave
from tools.v19.source import LIMIT, identity
from tools.v110.replica import search as baseline
from tools.v111 import joint
from tools.v111.search import admit, augment
from tools.v112 import banks, resource


CHANNELS = dict(joint=joint, bank=banks, resource=resource)
ARMS = dict(A=(), B=('bank',), C=('resource',), D=('bank','resource'))
ERRORS = (ValueError, AttributeError, TypeError, KeyError, RuntimeError, IndexError, OverflowError)


def _combine(phase, names, original, extra):
    previous = augment(phase, names, original)
    # A repeat across channels should never consume another queue position.
    unique = {}
    for row in weave(extra):
        unique.setdefault(identity(row['edits']), row)
    return augment(previous, names, list(unique.values())) if unique else previous


def run(folder, trace, *, cap=192, compare=False):
    inputs = packet(folder)
    require(cap in (24,192) and inputs == trace['inputs'], 'budget or input drift')
    case = read(folder/'case.json')
    channels, errors = {}, {}
    for name, module in CHANNELS.items():
        try:
            rows = module.proposals(folder, case, trace)
            require(len(rows) <= LIMIT, 'generator cap')
            channels[name] = rows
        except ERRORS as exc:
            if not compare:
                raise
            errors[name] = type(exc).__name__
    trials, reports, decisions, strict, accounting = {}, {}, {}, {}, {}

    def measure(root, rows, expected, width):
        key = sha256(encoded([r['edit'] for r in rows])).hexdigest()
        if key not in trials:
            trials[key] = trial(root, rows, expected, width)
        return trials[key]

    for arm in (ARMS if compare else ('D',)):
        required = ('joint', *ARMS[arm])
        problem = next((errors[k] for k in required if k in errors), None)
        if problem:
            for n in (24,192) if cap == 192 else (24,):
                strict[arm+str(n)] = decisions[arm+str(n)] = dict(error=problem)
            continue
        active = tuple(k for k in ARMS[arm] if channels[k])
        if active not in reports:
            def extend(phase, names):
                return _combine(phase, names, channels['joint'], [channels[k] for k in active])
            reports[active] = baseline.run(folder, trace, cap=cap, phase_hook=extend, trial_fn=measure)
        report = reports[active]
        accounting[arm] = {k:report[k] for k in ('proxy','generation','simulations')}
        for key, raw in report['decisions'].items():
            name = arm+key.removeprefix('rebuild')
            strict[name] = raw
            decisions[name] = admit(folder, raw, report['results'])
    results = {}
    for report in reports.values():
        results.update(report['results'])
    require(packet(folder) == inputs and set(results) == set(trials), 'changed request or trial scope')
    return dict(inputs=inputs, decisions=decisions, strict=strict, results=results,
                channels=channels, errors=errors, accounting=accounting,
                simulations=1+sum(v[0]['simulations'] for v in trials.values()))
