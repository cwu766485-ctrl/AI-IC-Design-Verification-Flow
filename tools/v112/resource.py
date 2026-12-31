"""Infer shared enables and simultaneous count events from a single clock domain."""
from collections import defaultdict
from itertools import combinations, islice

from pyslang import ast

from tools.v14r5.brief import bind
from tools.v18.generate import unwrap
from tools.v19.source import Source, LIMIT
from tools.v112.enable import restore
from tools.v110.capture import _const, _names, _net, _sequence, _assignment
from tools.v111.transaction import Transaction, conjuncts, mask, value, MAX_SAMPLES


def _direction(write):
    expr = unwrap(write.expr)
    if not isinstance(expr, ast.BinaryExpression) or expr.op.name not in ('Add','Subtract'):
        return 0
    left, right = _net(expr.left), _net(expr.right)
    if left is not None and left == write.target and _const(expr.right) == 1:
        return 1 if expr.op.name == 'Add' else -1
    return int(expr.op.name == 'Add' and right is not None and right == write.target
               and _const(expr.left) == 1)


def _branches(tx):
    grouped = defaultdict(list)
    for writes in tx.writes.values():
        for w in writes:
            if w.sequential and w.path:
                tip = w.path[-1]
                if tip.positive and not tip.labels and tip.owner.ifFalse is None:
                    grouped[tip.owner].append(w)
    for owner, writes in grouped.items():
        # Changing a guard changes every dominated write, including invisible ones.
        real = [_assignment(s) for s in _sequence(owner.ifTrue)]
        if (len(real) != len(writes) or any(a is None or not a.isNonBlocking for a in real)
                or {a.right for a in real} != {w.expr for w in writes}
                or len({w.target for w in writes}) != len(writes)):
            continue
        first = writes[0]
        terms = {tx.src.text(t.expr): t.expr for t in conjuncts(first.path[-1])}
        if '' in terms or len(terms) > 5:
            continue
        yield (tuple(t.key(tx.src) for t in first.path[:-1]), first.path[-1], terms, writes)


def _replay(tx, targets, changes):
    """Two-state filter only. Follow aliases in the *changed* previous state too."""
    stop = min(MAX_SAMPLES, len(tx.trace['values']))
    if stop < 8 or not targets or not all(s in tx.fields for s in targets):
        return False
    if any(sum(a != b and b is not None for a,b in zip(*tx.fields[s][1:])) < 2 for s in targets):
        return False

    def step(target, i, phase, revised):
        def read(sym, stack=()):
            if sym in stack or len(stack) >= 8:
                return None
            rows = tx.writes.get(sym, ())
            if len(rows) == 1 and not rows[0].sequential and not rows[0].path:
                return value(rows[0].expr, lambda s: read(s, (*stack,sym)))
            return tx.read(i - phase if sym in tx.inputs else i - 1, sym, expected=revised)

        result = read(target)
        for write in tx.writes[target]:
            for test in write.path:
                old = value(test.expr, read)
                if old is None:
                    return
                active = old in test.labels if test.labels else bool(old)
                if revised and active and test.owner in changes:
                    peer, positive = changes[test.owner]
                    other = value(peer, read)
                    if other is None:
                        return
                    active = bool(other) == positive
                if active != test.positive:
                    break
            else:
                result = value(write.expr, read)
                if result is None:
                    return
                result &= mask(target)
        return result

    for phase in (0,1):
        if all(tx.fields[s][idx][i] is not None and step(s,i,phase,idx == 2) == tx.fields[s][idx][i]
               for idx in (1,2) for s in targets for i in range(1,stop)):
            return True
    return False


def _synchronize(tx, branches, emit):
    """Find sibling state and payload writes qualified by different event fragments."""
    for left, right in islice(combinations(branches, 2), 256):
        outer, a, aa, wa = left
        other, b, bb, wb = right
        if outer != other or not any(_direction(w) for w in wa+wb):
            continue
        da, db = aa.keys() - bb.keys(), bb.keys() - aa.keys()
        if len(da) > 1 or len(db) > 1 or not (da or db):
            continue
        # Independent counters move in opposite directions on one-cycle pulses.
        # Their simultaneous effects cancel out when there is no intervening load.
        opposite = (len(wa) == len(wb) == 1 and wa[0].target == wb[0].target and
                    _direction(wa[0]) * _direction(wb[0]) == -1)
        if not opposite and {w.target for w in wa} & {w.target for w in wb}:
            continue
        changes, edits = {}, []
        for test, missing, terms, peer in ((a, db, bb, b), (b, da, aa, a)):
            if not missing and not opposite:
                continue
            expr = peer.expr if opposite else terms[next(iter(missing))]
            text = tx.src.text(expr)
            if not text or any(not n.symbol.isDeclaredBefore(wa[0].process if test == a else wb[0].process)
                               for n in _names(expr)):
                break
            changes[test.owner] = (expr, not opposite)
            edits.append((test.expr, f"({tx.src.text(test.expr)}) && {'!' if opposite else ''}({text})"))
        else:
            targets = tuple(dict.fromkeys(w.target for w in wa+wb))
            if not edits or len(targets) > 8:
                continue
            if _replay(tx, targets, changes):
                emit('resource-cancel' if opposite else 'resource-transaction', edits,
                     'Original and reconstructed updates replay on every sampled field.')
            elif opposite and not set(targets) & tx.fields.keys():
                emit('resource-cancel-structural', edits,
                     'Opposite unit updates share one register. Check simultaneous transfers in simulation.')


def _bounds(tx, branches, emit):
    """Generate boundary and release hypotheses using existing resource expressions."""
    for _, test, terms, writes in branches:
        for guard in terms.values():
            node = unwrap(guard)
            if not isinstance(node, ast.BinaryExpression):
                continue
            if node.op.name not in ('LessThan', 'LessThanEqual', 'GreaterThan', 'GreaterThanEqual',
                                     'Equality', 'Inequality'):
                continue
            for side, bound in ((node.left,node.right),(node.right,node.left)):
                reg = _net(side)
                if reg not in tx.writes or not any(_direction(w) for w in tx.writes[reg]):
                    continue
                if _const(bound) is None:
                    continue
                for w in tx.writes[reg]:
                    if not _direction(w) or not w.path or w in writes:
                        continue
                    peer = w.path[-1]
                    if (peer.labels or not peer.positive or peer.owner == test.owner
                            or any(n.symbol == reg for n in _names(peer.expr))):
                        continue
                    rhs = tx.src.text(peer.expr)
                    if rhs and all(n.symbol.isDeclaredBefore(writes[0].process) for n in _names(peer.expr)):
                        emit('resource-release', [(guard,f'({tx.src.text(guard)}) || ({rhs})')],
                             'A simultaneous counter update may free capacity.')
                break


def proposals(folder, case, trace):
    if not trace.get('values') or trace['values'] == case['expected'] or not trace.get('probes'):
        return []
    if len(trace['values']) != len(case['expected']) or not {'pins','width'} <= trace.keys():
        return []
    driver, compilation, dut = bind(folder.resolve(), case)
    src = Source(folder, case, driver)
    tx = Transaction(src, dut, case, trace)
    if not tx.domain:
        return []
    def emit(kind, edits, reason):
        count = len(src.proposals)
        src.emit(kind, edits)
        if count < len(src.proposals):
            src.proposals[next(reversed(src.proposals))]['reasons'] = [reason]
    branches = list(islice(_branches(tx), 64))
    _synchronize(tx, branches, emit)
    restore(tx, branches, emit)
    _bounds(tx, branches, emit)
    return list(src.proposals.values())[:LIMIT]
