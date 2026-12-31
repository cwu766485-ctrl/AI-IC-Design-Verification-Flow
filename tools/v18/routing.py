"""Typed, public RTL routing proposals. AST order is the only tie-breaker."""
from collections import defaultdict
from itertools import combinations, islice
from pathlib import Path
import re

from pyslang import SVInt, ast

from tools.v14r5.brief import bind
from tools.v14r5.packet import sources
from tools.v161.repair import _UNSUPPORTED

LIMIT = 500
SELECT = (ast.ElementSelectExpression, ast.RangeSelectExpression)
SIGNAL = (ast.NetSymbol, ast.VariableSymbol)
NAME = re.compile(r'[a-zA-Z_][a-zA-Z_0-9$]*')


def _scalar_or_vector(t):
    return (t.isSimpleBitVector and (t.isScalar or t.isPackedArray)
            and not t.isEnum and 0 < t.bitWidth <= 4096)


def _shape(t):
    return t.bitWidth, t.isSigned, t.isFourState


def _same(a, b):
    return (_scalar_or_vector(a) and _scalar_or_vector(b) and a.isEquivalent(b)
            and a.isSigned == b.isSigned and a.isFourState == b.isFourState)


def _net(expr):
    if isinstance(expr, SELECT):
        expr = expr.value
    if isinstance(expr, ast.NamedValueExpression) and isinstance(expr.symbol, SIGNAL):
        return expr.symbol


def _integer(expr):
    value = expr.constant
    if value is not None and isinstance(value.value, SVInt) and not value.value.hasUnknown:
        return int(value.value)


def _lane(expr):
    """Resolve a constant part-select into physical low index and packed bounds."""
    t = expr.value.type
    if not (t.isPackedArray and _scalar_or_vector(t) and t.hasFixedRange):
        return
    bounds = t.fixedRange
    lo, hi = sorted((bounds.left, bounds.right))
    size = expr.type.bitWidth
    if isinstance(expr, ast.ElementSelectExpression):
        start = _integer(expr.selector)
    else:
        a, b = _integer(expr.left), _integer(expr.right)
        if a is None or b is None:
            return
        if expr.selectionKind == ast.RangeSelectionKind.Simple:
            start = min(a, b)
        elif expr.selectionKind == ast.RangeSelectionKind.IndexedDown:
            start = a-size+1
        else:
            start = a
    if start is not None and lo <= start <= hi-size+1:
        return start, size, lo, hi, bounds.left < bounds.right


def _shifts(expr):
    lane = _lane(expr)
    if not lane:
        return
    start, size, lo, hi, ascending = lane
    for at in dict.fromkeys((start-size, start+size, lo, hi-size+1, start-1, start+1)):
        if at != start and lo <= at <= hi-size+1:
            end = at+size-1
            left, right = (at, end) if ascending else (end, at)
            yield expr.value.symbol.name + (f'[{at}]' if size == 1 else f'[{left}:{right}]')


def _index(dut):
    """Keep one copy of identical instantiations. Exclude mixed specializations."""
    bodies, mixed, events, drivers, wires = {}, set(), set(), set(), []
    def visit(n):
        if isinstance(n, ast.GenerateBlockSymbol) and n.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(n, ast.InstanceSymbol):
            if not n.isModule:
                return ast.VisitAction.Skip
            original = bodies.setdefault(n.definition, n.body)
            if not original.hasSameType(n.body):
                mixed.add(n.definition)
            if n is not dut:
                for conn in n.portConnections:
                    p, x = conn.port, conn.expression
                    if not isinstance(p, ast.PortSymbol):
                        continue
                    if p.direction == ast.ArgumentDirection.Out and isinstance(x, ast.AssignmentExpression):
                        drivers.add(_net(x.left))
                    elif p.direction == ast.ArgumentDirection.In and _net(x):
                        wires.append((p.internalSymbol, _net(x)))
        elif isinstance(n, ast.SignalEventControl) and n.edge.name != "None_":
            n.expr.visit(lambda x: events.add(x.symbol) if isinstance(x, ast.NamedValueExpression) else None)
        elif isinstance(n, ast.AssignmentExpression):
            drivers.add(_net(n.left))
        elif isinstance(n, ast.PortSymbol) and n.direction == ast.ArgumentDirection.In:
            drivers.add(n.internalSymbol)
        elif isinstance(n, SIGNAL) and n.initializer is not None:
            drivers.add(n)
    dut.visit(visit)
    for pin, signal in reversed(wires):
        if pin in events:
            events.add(signal)
    return [b for d,b in bodies.items() if d not in mixed], drivers - events, events


def proposals(folder: Path, case: dict) -> list[dict]:
    """Read only manifest RTL, specialized through the public bench. Never simulate."""
    root = folder.resolve()
    driver, comp, dut = bind(root, case)
    manager = driver.sourceManager
    raw = {root/name: (root/name).read_bytes() for name in sources(case)}
    bodies, drivers, events = _index(dut)
    sites = defaultdict(list)
    seen = set()

    def span(expr):
        r = expr.sourceRange
        if (not expr.syntax or not manager.isFileLoc(r.start) or not manager.isFileLoc(r.end)
                or r.start.buffer != r.end.buffer):
            return
        path = Path(str(manager.getFullPath(r.start.buffer))).resolve()
        if path not in raw:
            return
        data = raw[path]
        i, j = r.start.offset, r.end.offset
        old = data[i:j]
        if (not old or old != str(expr.syntax).strip().encode()
                or any(s in old for s in (b'\n', b'\r', b'/*', b'//', b'`'))):
            return
        n = manager.getLineNumber(r.start)
        lo = data.rfind(b'\n', 0, i)+1
        hi = data.find(b'\n', j)
        hi = hi if hi != -1 else len(data)
        if hi-lo <= 4000 and n == 1+data.count(b'\n', 0, i):
            return path, n, lo, hi, i, j

    def emit(loc, value, kind, other=None):
        if not loc or len(seen) >= 4*LIMIT or len(sites[loc[:2]]) >= 32:
            return
        path, n, lo, hi, i, j = loc
        data = raw[path]
        if other:
            if other[:4] != loc[:4]:
                return
            k, l = other[4:]
            if k < i:
                i,j,k,l = k,l,i,j
            if j > k:
                return
            value = data[k:l]+data[j:k]+data[i:j]
            j = l
        else:
            value = value.encode()
        before = data[lo:hi].decode().strip()
        after = (data[lo:i]+value+data[j:hi]).decode().strip()
        key = path, n, after
        if after != before and len(after) <= 4096 and not _UNSUPPORTED.search(after) and key not in seen:
            seen.add(key)
            sites[path,n].append(dict(kind='route-'+kind,
                edit=dict(file=path.name, line=n, before=before, after=after)))

    def leaf(x):
        sym = _net(x)
        return (sym is not None and sym.parentScope == body and sym not in events
                and NAME.fullmatch(sym.name) and _scalar_or_vector(x.type)
                and (not isinstance(x, SELECT) or _lane(x) is not None))

    def route(x, excluded, kind):
        if isinstance(x, ast.ConditionalExpression):
            route(x.left, excluded, kind)
            route(x.right, excluded, kind)
        elif isinstance(x, ast.ConcatenationExpression):
            parts = list(islice(x.operands, 16))
            for a,b in zip(parts,parts[1:]):
                if leaf(a) and leaf(b) and _same(a.type,b.type) and (other := span(b)):
                    emit(span(a), None, 'concat-swap', other)
            for part in parts:
                route(part, excluded, 'concat-source')
        elif leaf(x) and (loc := span(x)):
            sym = _net(x)
            if isinstance(x, SELECT):
                for new in _shifts(x):
                    emit(loc, new, 'lane')
            for alt in candidates[_shape(sym.type)]:
                if alt == sym or alt in excluded or not _same(sym.type,alt.type):
                    continue
                if alt.isDeclaredBefore(owner) is not True:
                    continue
                value = alt.name
                if isinstance(x, SELECT):
                    if (sym.type.fixedRange != alt.type.fixedRange or
                            not str(x.syntax).strip().startswith(sym.name)):
                        continue
                    value += str(x.syntax).strip()[len(sym.name):]
                emit(loc, value, kind)
                if len(sites[loc[:2]]) >= 32:
                    break

    for body in bodies:
        candidates = defaultdict(list)
        for n in body:
            if (isinstance(n, SIGNAL) and n in drivers and _scalar_or_vector(n.type)
                    and NAME.fullmatch(n.name)):
                candidates[_shape(n.type)].append(n)
        for owner in body:
            if len(seen) >= 4*LIMIT:
                break
            if isinstance(owner, ast.InstanceSymbol) and owner.isModule:
                inputs, excluded = [], set()
                for conn in owner.portConnections:
                    p, x = conn.port, conn.expression
                    if not isinstance(p, ast.PortSymbol) or x is None:
                        continue
                    if p.direction == ast.ArgumentDirection.Out and isinstance(x, ast.AssignmentExpression):
                        excluded.add(_net(x.left))
                    elif (p.direction == ast.ArgumentDirection.In and p.internalSymbol not in events
                          and _same(p.type,x.type) and x.syntax):
                        inputs.append(x)
                for a,b in combinations(islice(inputs, 16), 2):
                    if leaf(a) and leaf(b) and _same(a.type,b.type) and (other := span(b)):
                        emit(span(a), None, 'port-swap', other)
                for x in inputs:
                    route(x, excluded, 'port')
            elif isinstance(owner, ast.NetSymbol) and owner.initializer is not None:
                if _same(owner.type, owner.initializer.type) and owner not in events:
                    route(owner.initializer, {owner}, 'source')
            elif isinstance(owner, (ast.ContinuousAssignSymbol, ast.ProceduralBlockSymbol)):
                if isinstance(owner, ast.ProceduralBlockSymbol) and owner.blocks:
                    continue
                def assignment(n):
                    if isinstance(n, ast.AssignmentExpression):
                        dest = _net(n.left)
                        if (dest is not None and dest.parentScope == body and dest not in events
                                and _same(n.left.type,n.right.type)):
                            route(n.right, {dest}, 'source')
                        return ast.VisitAction.Skip
                owner.visit(assignment)
    # Avoid filling the entire pool with alternatives at a single wide fan-in site.
    return list(islice((rows[k] for k in range(max(map(len, sites.values()), default=0))
                        for rows in sites.values() if k < len(rows)), LIMIT))
