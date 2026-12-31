"""Recover common hold/write controls from witnessed register transitions."""
from collections import defaultdict
from itertools import combinations, islice

from tools.v110.capture import _const, _names
from tools.v111.transaction import MAX_SAMPLES, value


def _terms(tx, proc):
    # Declaration order is preserved even across anonymous representations.
    for port in tx.dut.body.portList:
        symbol = getattr(port, 'internalSymbol', None)
        if (symbol in tx.flags and symbol.type.bitWidth == 1
                and symbol.isDeclaredBefore(proc)):
            yield symbol


def _events(tx, proc, phase, stop):
    rows = []
    for sym in islice(_terms(tx, proc), 16):
        bits = tuple(tx.read(i-phase, sym) for i in range(1,stop))
        if set(bits) == {0,1} and min(bits.count(0),bits.count(1)) >= 2:
            rows.append((sym.name, bits))
            rows.append(('!'+sym.name, tuple(1-x for x in bits)))
    yield from rows
    for (a, av), (b, bv) in combinations(rows, 2):
        if a.lstrip('!') == b.lstrip('!'):
            continue
        overlap = tuple(x & y for x,y in zip(av,bv))
        if sum(overlap) >= 2 and overlap not in (av,bv):
            yield f'({a} && {b})', overlap
        either = tuple(x | y for x,y in zip(av,bv))
        if either.count(0) >= 2 and either not in (av,bv):
            yield f'({a} || {b})', either


def _requirements(tx, target, change, phase, stop):
    """Derive a partially specified enable table without fitting arbitrary logic."""
    _, actual, expected = tx.fields[target]
    if any(x is None for x in expected[:stop]) or not any(x != y for x,y in zip(actual[:stop],expected[:stop])):
        return
    demands = {}
    for i in range(1,stop):
        if tx.eval(target,i,phase) != actual[i]:
            return
        def sample(symbol):
            return tx.read(i-phase if symbol in tx.inputs else i-1, symbol, expected=True)
        if tx.reset and sample(tx.reset[0]) == tx.reset[1]:
            if tx.eval(target,i,phase,expected=True) != expected[i]:
                return
            continue
        data = value(change.expr, sample)
        if data is None:
            return
        prior, wanted = expected[i-1:i+1]
        if wanted not in (prior,data):
            return
        if prior != data:
            demands[i-1] = int(wanted == data)
    if min(sum(demands.values()),len(demands)-sum(demands.values())) >= 2:
        return demands


def restore(tx, branches, emit):
    """Only rewrite direct positive branches with fully observed payloads."""
    stop = min(MAX_SAMPLES,len(tx.trace['values']))
    if stop < 8:
        return
    for phase in (0,1):
        groups = defaultdict(list)
        for outer,test,_,writes in branches:
            if any(t.labels or not tx.reset or {n.symbol for n in _names(t.expr)} != {tx.reset[0]}
                   or t.positive for t in writes[0].path[:-1]):
                continue
            if any(w.target not in tx.fields or _const(w.expr) is not None
                   or len([r for r in tx.writes[w.target] if _const(r.expr) is None]) != 1
                   for w in writes):
                continue
            if any(any(n.symbol not in tx.flags for n in _names(w.path[-1].expr)) for w in writes):
                continue
            tables = [_requirements(tx,w.target,w,phase,stop) for w in writes]
            if not all(tables):
                continue
            # Keep all incomparable shortest solutions. No tie-breaking by pin spelling.
            size = None
            for expr, vector in _events(tx,writes[0].process,phase,stop):
                degree = 2 if expr.startswith('(') else 1
                if size and degree > size:
                    break
                if not all(all(vector[i] == v for i,v in table.items()) for table in tables):
                    continue
                size = degree
                groups[expr].append((test.expr,expr))
        for replacements in groups.values():
            emit('resource-enable',replacements,
                 'A common hold/write event explains the observed non-reset register transitions.')
