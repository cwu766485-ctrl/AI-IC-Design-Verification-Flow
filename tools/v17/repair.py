"""Budgeted multi-site repair. Only a successful public simulation can select a patch."""
from collections import Counter
from hashlib import sha256
from itertools import combinations
import shutil
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path

from tools.v14r2.isolation import read
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import measure, packet
from tools.v161.edits import portfolios
from tools.v161.repair import apply_answer
from tools.v17.links import links
from tools.v17.vocabulary import expansions, ordered, site

STAGES = ((16, 8), (32, 16))
ARMS = ('legacy', 'single', 'static', 'joint')


def answer(rows):
    return dict(root_cause='Source-bound RTL hypothesis. Verify against unseen stimuli.',
                edits=[r['edit'] for r in rows])


def error_bits(values, expected, width):
    """Pack sampled error bits. A zero bit means a correct output at that checkpoint."""
    byte_width = (width+7)//8
    return int.from_bytes(b''.join((a ^ b).to_bytes(byte_width, 'little')
                                   for a,b in zip(values,expected,strict=True)), 'little')


def plans(singles, graph, residuals, initial, feedback):
    """Use linear superposition only to propose changes. Simulate every joint result."""
    candidates = []
    for i,j in combinations(range(len(singles)), 2):
        left, right = site(singles[i]), site(singles[j])
        if left == right:
            continue
        link = graph.relation(left, right)
        key = (link, left[0] == right[0], i+j, j, i)
        if feedback:
            a, b = residuals[i], residuals[j]
            if a is None or b is None or not a or not b:
                continue
            fixed_a, fixed_b = initial & ~a, initial & ~b
            predicted = (a ^ b ^ initial).bit_count()
            coverage = (fixed_a | fixed_b).bit_count()
            complementary = bool(fixed_a & ~fixed_b) and bool(fixed_b & ~fixed_a)
            # The second change can mask the first. Leave room for such interactions.
            key = (not complementary, predicted, -coverage, a.bit_count()+b.bit_count(), *key)
        candidates.append((key,i,j))
    return [(i,j) for _,i,j in sorted(candidates)]


def choose(tried, results):
    passing = [h for h in tried if results[h]['status'] == 'PASS']
    if not passing:
        return dict(status='UNKNOWN', passing=0, selected=None)
    least = min(len(results[h]['edits']) for h in passing)
    best = [h for h in passing if len(results[h]['edits']) == least]
    return dict(status='UNIQUE' if len(best)==1 else 'AMBIGUOUS',
                passing=len(passing), selected=best[0] if len(best)==1 else None)


def trial(folder, rows, expected, width):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)/'copy'
        shutil.copytree(folder, root)
        try:
            tree = apply_answer(root, answer(rows))
        except ValueError:
            return dict(status='REJECTED', simulations=0), None
        try:
            actual, bits = measure(root)
        except (ValueError, subprocess.SubprocessError) as exc:
            return dict(tree=tree,status=type(exc).__name__,simulations=1), None
        if bits != width:
            return dict(tree=tree,status='WIDTH_DRIFT',simulations=1), None
        errors = error_bits(actual, expected, bits)
        return dict(status='FAIL' if errors else 'PASS', tree=tree, simulations=1,
                    wrong_bits=errors.bit_count(), outcomes=sha256(encoded(actual)).hexdigest()), errors


def search(folder, trace, *, cap=24, compare=False):
    require(cap in (24,72), 'unsupported trial cap')
    seal = packet(folder)
    require(seal == trace['inputs'], 'trace input drift')
    case = read(folder/'case.json')
    expected, width = case['expected'], trace['width']
    initial = error_bits(trace['values'], expected, width)
    require(initial, 'public design already passes')
    pool, order = portfolios(folder,trace)
    graph = links(folder, trace)
    singles = ordered(pool, expansions(folder, case), graph)
    decisions, results, errors = {}, {}, {}

    def attempt(rows):
        edits = [r['edit'] for r in rows]
        key = sha256(encoded(edits)).hexdigest()
        if key not in results:
            receipt, errors[key] = trial(folder, rows, expected, width)
            results[key] = dict(edits=edits, kinds=[r['kind'] for r in rows], **receipt)
        return key

    def seal_arm(arm, budget, tried):
        require(len(tried)==len(set(tried))<=budget, 'attempt drift')
        decisions.setdefault(arm,{})[str(budget)] = dict(
            attempts=tried.copy(), **choose(tried,results))

    if compare:
        seal_arm('legacy', 24, [attempt([pool[k]]) for k in order['guided']])
        single = [attempt([r]) for r in singles[:cap]]
        for budget in (24,72):
            if budget <= cap:
                seal_arm('single',budget,single[:budget])
    for arm in (('static','joint') if compare else ('joint',)):
        tried, seen, observed = [], set(), []
        n = budget = 0
        for s, p in STAGES:
            budget += s+p
            if budget > cap:
                break
            for row in singles[n:n+s]:
                h = attempt([row])
                tried.append(h)
                observed.append(errors[h])
            n += s
            choices = plans(singles[:n],graph,observed,initial,arm=='joint')
            take = 0
            for i,j in choices:
                if (i,j) not in seen:
                    tried.append(attempt([singles[i],singles[j]]))
                    seen.add((i,j))
                    take += 1
                    if take == p:
                        break
            seal_arm(arm,budget,tried)
    require(packet(folder)==seal, 'source drift')
    return dict(inputs=seal, original_errors=initial.bit_count(), width=width,
                pool=len(singles), legacy_pool=len(pool), decisions=decisions, results=results,
                simulations=1+sum(r['simulations'] for r in results.values()))
