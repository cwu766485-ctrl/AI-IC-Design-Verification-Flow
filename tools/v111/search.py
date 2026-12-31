"""Joint transaction generation and conservative semantic tie admission."""
from hashlib import sha256

from tools.v14r2.isolation import read
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import packet
from tools.v17.repair import choose, trial
from tools.v19.search import weave
from tools.v19.source import identity, symbols_preserved, LIMIT
from tools.v110.replica import search as baseline
from tools.v111.equivalence import certify
from tools.v111.joint import proposals
from tools.v111.transition_proof import certify_transition


def minimum(tried, results):
    passed = [h for h in tried if results[h]['status'] == 'PASS']
    size = min((len(results[h]['edits']) for h in passed), default=0)
    return [h for h in passed if len(results[h]['edits']) == size]


def admit(folder, strict, results):
    """Never cherry-pick a proved subset of a tied minimum."""
    tried = strict['attempts']
    require(all(strict[k] == v for k, v in choose(tried, results).items()), 'strict drift')
    if strict['status'] != 'AMBIGUOUS':
        return strict.copy()
    keys = minimum(tried, results)
    candidates = [results[h] for h in keys]
    evidence = certify(folder, candidates)
    if evidence['status'] == 'UNKNOWN':
        full = certify_transition(folder, candidates)
        if full['status'] == 'UNKNOWN':
            evidence['transition_reason'] = full['reason']
        else:
            evidence = dict(full, local_reason=evidence['reason'])
    decision = dict(strict, proof=dict(evidence, members=keys))
    if evidence['status'] == 'PROVED' and evidence['candidates'] == len(keys):
        decision.update(status='EQUIVALENT', selected=keys[0])
    return decision


def augment(phase, names, joint):
    base = {identity(row['edits']) for row in phase}
    fresh = [r for r in joint if symbols_preserved(r['edits'], names)
             and identity(r['edits']) not in base]
    return list(weave([fresh, phase]))


def run(folder, trace, *, cap=192, compare=False):
    """A/B and C/D each share a trajectory. Only simulate exact repeats once."""
    seal = packet(folder)
    require(cap in (24, 192) and seal == trace['inputs'], 'budget or input drift')
    cache, results, decisions, accounting = {}, {}, {}, {}

    def measure(root, rows, expected, width):
        key = sha256(encoded([r['edit'] for r in rows])).hexdigest()
        if key not in cache:
            cache[key] = trial(root, rows, expected, width)
        return cache[key]

    def trajectory(a, b, hook=None):
        report = baseline.run(folder, trace, cap=cap, phase_hook=hook, trial_fn=measure)
        results.update(report['results'])
        accounting[a] = {k: report[k] for k in ('proxy', 'generation', 'simulations')}
        for name, strict in report['decisions'].items():
            budget = name.removeprefix('rebuild')
            decisions[a + budget] = strict
            decisions[b + budget] = admit(folder, strict, report['results'])

    if compare:
        trajectory('A', 'B')
    joint = []
    try:
        joint = proposals(folder, read(folder/'case.json'), trace)
        require(len(joint) <= LIMIT, 'joint proposal limit')
        if compare and not joint:
            accounting['C'] = accounting['A']
            for key, decision in list(decisions.items()):
                decisions[{'A':'C', 'B':'D'}[key[0]] + key[1:]] = decision
        else:
            trajectory('C', 'D', lambda phase, names: augment(phase, names, joint))
    except (ValueError, AttributeError, TypeError, KeyError, RuntimeError, IndexError, OverflowError) as exc:
        if not compare:
            raise
        for arm in 'CD':
            for n in (24, 192) if cap == 192 else (24,):
                decisions[arm + str(n)] = dict(error=type(exc).__name__)
    require(packet(folder) == seal, 'changed packet')
    return dict(inputs=seal, decisions=decisions, results=results, joint=joint,
                accounting=accounting, simulations=1 + sum(v[0]['simulations'] for v in cache.values()))
