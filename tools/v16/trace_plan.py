"""Bounded experiment design under public, executable hypotheses."""
from itertools import combinations, product
import json

from tools.v14r2.spectrum import require
from tools.v16.trace_edges import unknown


def generate(alphabet, horizon, legal, hypotheses, budget=2):
    """Enumerate legal stimuli, maximising splits of still-compatible pairs.

    hypotheses consume only the proposed sequence. They return an entire
    predicted output vector or None. No candidate observations are read while
    planning. Fix the schedule before collecting responses.
    """
    letters = tuple(alphabet)
    require(0 < len(letters) <= 32 and type(horizon) is int and 0 < horizon <= 16
            and len(letters)**horizon <= 65536 and 2 <= len(hypotheses) <= 16
            and type(budget) is int and 1 <= budget <= 8, 'experiment bound')
    require(len(letters) == len(set(letters)), 'duplicate symbols')
    rows = []
    pairs = set(combinations(hypotheses, 2))
    for seq in product(letters, repeat=horizon):
        if not legal(seq):
            continue
        predictions = {k: fn(seq) for k, fn in hypotheses.items()}
        for v in predictions.values():
            require(v is None or (isinstance(v, tuple) and len(v) == horizon and
                    all(type(n) is int and n >= 0 for n in v)), 'invalid prediction')
        split = {p for p in pairs if None not in (predictions[p[0]], predictions[p[1]])
                 and predictions[p[0]] != predictions[p[1]]}
        if split:
            rows.append((seq, predictions, split))
    candidates = len(rows)
    selected = []
    while rows and len(selected) < budget:
        best = max(range(len(rows)), key=lambda i: (len(rows[i][2] & pairs), len(rows[i][2])))
        seq, predicted, split = rows.pop(best)
        selected.append(dict(stimulus=seq, predicted=predicted,
                             newly_separated=len(pairs & split), separated=len(split)))
        pairs -= split
    return dict(plan=selected, discriminating=candidates, unresolved=len(pairs))


def assess(plan, observed, baseline):
    """Only support a conditional hypothesis, never rule out an unmodelled fault."""
    if len(plan) != len(observed) or len(plan) < 2:
        return unknown('need two experiments')
    active = set(plan[0]['predicted'])
    failures = 0
    seen = set()
    for row, actual in zip(plan, observed, strict=True):
        predictions = row['predicted']
        require(baseline in predictions and predictions.keys() == plan[0]['predicted'].keys(),
                'hypothesis set drift')
        signature = json.dumps(row['stimulus'], allow_nan=False, separators=(',', ':'))
        if signature in seen:
            return unknown('duplicate experiment')
        seen.add(signature)
        if (actual is None or len(actual) != len(row['stimulus']) or predictions[baseline] is None or
                any(type(n) is not int or n < 0 for n in actual)):
            return unknown('incomplete observations')
        failures += tuple(actual) != tuple(predictions[baseline])
        active = {k for k in active if predictions[k] is None or tuple(predictions[k]) == tuple(actual)}
    if len(active) != 1 or failures < 2:
        return dict(unknown('ambiguous, outside dictionary or weak evidence'), compatible=len(active))
    hypothesis, = active
    if any(r['predicted'][hypothesis] is None for r in plan):
        return unknown('incomplete prediction')
    return dict(status='CONDITIONAL', hypothesis=hypothesis, outside_possible=True)
