"""Reconstruct transaction payload state from guards in single-clock elaborated RTL."""
from collections import defaultdict, deque
from dataclasses import dataclass
from itertools import chain

from pyslang import SVInt, analysis, ast

from tools.v14r5.brief import bind
from tools.v18.generate import unwrap
from tools.v18.routing import _integer
from tools.v19.gates import observed_outputs
from tools.v19.source import LIMIT, NAME, Source

VALUED = (ast.NetSymbol, ast.VariableSymbol)
SIDE_EFFECT = (ast.CallExpression, ast.AssignmentExpression, ast.HierarchicalValueExpression)
STEP_LIMIT = 2048
CONSUMER_LIMIT = 64


@dataclass(frozen=True)
class Predicate:
    text: str
    refs: frozenset

    def inverted(self):
        return Predicate(f'!({self.text})', self.refs)


@dataclass(frozen=True)
class Write:
    target: ast.Symbol
    value: ast.Expression
    process: ast.Symbol
    sequential: bool
    guards: tuple
    nonblocking: bool = False


def _net(expr):
    expr = unwrap(expr)
    if isinstance(expr, ast.NamedValueExpression):
        return expr.symbol


def _const(expr):
    value = _integer(expr)
    if value is not None:
        return value
    expr = unwrap(expr)
    symbol = _net(expr)
    if isinstance(symbol, (ast.ParameterSymbol, ast.EnumValueSymbol)):
        value = symbol.value.value
    elif isinstance(expr, (ast.IntegerLiteral, ast.UnbasedUnsizedIntegerLiteral)):
        value = expr.value
    if isinstance(value, SVInt) and not value.hasUnknown:
        return int(value)


def _body(stmt):
    while isinstance(stmt, ast.BlockStatement):
        stmt = stmt.body
    return stmt


def _sequence(stmt):
    stmt = _body(stmt)
    return list(stmt.list) if isinstance(stmt, ast.StatementList) else [stmt]


def _condition(node):
    if len(node.conditions) == 1 and node.conditions[0].pattern is None:
        return node.conditions[0].expr


def _names(expr):
    result = []
    expr.visit(lambda n: result.append(n) if isinstance(n, ast.NamedValueExpression) else None)
    return result


def _effectful(expr):
    bad = False

    def check(node):
        nonlocal bad
        if isinstance(node, SIDE_EFFECT) or (
            isinstance(node, ast.UnaryExpression)
            and node.op.name in ('Preincrement', 'Predecrement', 'Postincrement', 'Postdecrement')
        ):
            bad = True
            return ast.VisitAction.Skip

    expr.visit(check)
    return bad


def _local(body, sym):
    if sym is None or not NAME.fullmatch(sym.name):
        return False
    visible = body.lookupName(sym.name)
    return visible is not None and visible == sym


def _predicate(src, body, expr):
    text = src.text(expr)
    if not text or len(text) > 256 or _effectful(expr):
        return
    names = _names(expr)
    if all(_local(body, n.symbol) and src.text(n) == n.symbol.name for n in names):
        return Predicate(text, frozenset(n.symbol for n in names))


def _level(expr, inputs):
    if expr is None:
        return
    expr = unwrap(expr)
    symbol = _net(expr)
    if symbol in inputs and symbol.type.bitWidth == 1:
        return symbol, 1
    if isinstance(expr, ast.UnaryExpression) and expr.op.name in ('LogicalNot', 'BitwiseNot'):
        symbol = _net(expr.operand)
        if symbol in inputs and symbol.type.bitWidth == 1:
            return symbol, 0
    if isinstance(expr, ast.BinaryExpression) and expr.op.name in (
        'Equality', 'CaseEquality', 'Inequality', 'CaseInequality'
    ):
        for left, right in ((expr.left, expr.right), (expr.right, expr.left)):
            symbol, value = _net(left), _const(right)
            if symbol in inputs and symbol.type.bitWidth == 1 and value in (0, 1):
                return symbol, value ^ ('Inequality' in expr.op.name)


def _assignment(stmt):
    if isinstance(stmt, ast.ExpressionStatement) and isinstance(stmt.expr, ast.AssignmentExpression):
        assign = stmt.expr
        if not assign.isCompound and assign.timingControl is None:
            return assign


def _reset(proc, inputs):
    statements = _sequence(proc.body.stmt)
    if len(statements) != 1:
        return
    first, = statements
    if isinstance(first, ast.ConditionalStatement) and first.ifFalse is not None:
        level = _level(_condition(first), inputs)
        initial = [_assignment(s) for s in _sequence(first.ifTrue)]
        if not level or not initial or not all(
            a and a.isNonBlocking and _net(a.left) is not None and _const(a.right) is not None
            for a in initial
        ):
            return
        normal = set()

        def visit(node):
            if isinstance(node, ast.AssignmentExpression) and node.isNonBlocking:
                normal.add(_net(node.left))

        first.ifFalse.visit(visit)
        if normal == {_net(a.left) for a in initial}:
            return level
    a = _assignment(first)
    expr = unwrap(a.right) if a else None
    if isinstance(expr, ast.ConditionalExpression) and a.isNonBlocking:
        level = _level(_condition(expr), inputs)
        left, right = _const(expr.left), _const(expr.right)
        if level and (left is None) != (right is None):
            return level if left is not None else (level[0], level[1] ^ 1)


def _processes(dut, inputs):
    """Require one module-local edge domain. Infer an async reset from its active arm."""
    procs = []

    def visit(node):
        if isinstance(node, ast.InstanceSymbol) or (
            isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated
        ):
            return ast.VisitAction.Skip
        if isinstance(node, ast.ProceduralBlockSymbol):
            procs.append(node)
            return ast.VisitAction.Skip

    dut.body.visit(visit)
    clocked, combinational, edges = [], [], set()
    async_resets, sync_resets = set(), []
    for proc in procs:
        style = proc.procedureKind.name
        if style in ('Initial', 'Final'):
            continue
        if style == 'AlwaysComb':
            combinational.append(proc)
            continue
        if style not in ('Always', 'AlwaysFF') or not isinstance(proc.body, ast.TimedStatement):
            return
        timing = proc.body.timing
        if isinstance(timing, ast.ImplicitEventControl):
            combinational.append(proc)
            continue
        events = timing.events if isinstance(timing, ast.EventListControl) else [timing]
        if not 1 <= len(events) <= 2 or not all(
            isinstance(e, ast.SignalEventControl) and e.iffCondition is None
            and e.edge.name in ('PosEdge', 'NegEdge') and _net(e.expr) in inputs
            and _net(e.expr).type.bitWidth == 1 for e in events
        ):
            return
        event = [(_net(e.expr), int(e.edge.name == 'PosEdge')) for e in events]
        reset = _reset(proc, inputs)
        if len(event) == 2:
            if event[0][0] == event[1][0] or reset not in event:
                return
            async_resets.add(reset)
            event.remove(reset)
        elif reset and reset[0] != event[0][0]:
            sync_resets.append(reset)
        edges.add(event[0])
        clocked.append(proc)
    if len(edges) != 1 or len(async_resets) > 1:
        return
    reset = next(iter(async_resets), None)
    if reset is None and len(sync_resets) == len(clocked) and len(set(sync_resets)) == 1:
        reset = sync_resets[0]
    return next(iter(edges)), (reset, bool(async_resets)), clocked, combinational


def _writes(src, dut, clocked, combinational):
    body = dut.body
    result = []
    steps = STEP_LIMIT

    def descend(stmt, proc, sequential, guards, depth):
        nonlocal steps
        if steps <= 0 or depth > 16 or stmt is None:
            return
        steps -= 1
        stmt = _body(stmt)
        if isinstance(stmt, ast.StatementList):
            for sub in stmt.list:
                descend(sub, proc, sequential, guards, depth + 1)
        elif isinstance(stmt, ast.ConditionalStatement):
            expr = _condition(stmt)
            pred = _predicate(src, body, expr) if expr is not None else None
            descend(stmt.ifTrue, proc, sequential, (*guards, pred), depth + 1)
            descend(stmt.ifFalse, proc, sequential, (*guards, pred.inverted() if pred else None), depth + 1)
        elif isinstance(stmt, ast.CaseStatement):
            selector = _predicate(src, body, stmt.expr)
            for item in stmt.items:
                labels = [
                    _predicate(src, body, n) for n in item.expressions if _const(n) is not None
                ]
                pred = None
                if (selector and len(labels) == len(item.expressions) and labels and all(labels)
                        and stmt.condition.name == 'Normal'):
                    text = ' || '.join(f'({selector.text} == {n.text})' for n in labels)
                    pred = Predicate(text, selector.refs.union(*(n.refs for n in labels)))
                descend(item.stmt, proc, sequential, (*guards, pred), depth + 1)
            descend(stmt.defaultCase, proc, sequential, (*guards, None), depth + 1)
        else:
            a = _assignment(stmt)
            if a and (target := _net(a.left)) is not None and _local(body, target):
                result.append(Write(target, a.right, proc, sequential, guards, a.isNonBlocking))

    for proc in chain(clocked, combinational):
        if proc.parentScope != ast.Scope(body):
            continue
        stmt = proc.body.stmt if isinstance(proc.body, ast.TimedStatement) else proc.body
        descend(stmt, proc, proc in clocked, (), 0)
    for member in body:
        if isinstance(member, ast.ContinuousAssignSymbol):
            a = member.assignment
            if not a.timingControl and (target := _net(a.left)) is not None and _local(body, target):
                result.append(Write(target, a.right, member, False, ()))
        elif isinstance(member, ast.NetSymbol) and member.initializer is not None:
            result.append(Write(member, member.initializer, member, False, ()))
    return result if steps and len(result) < STEP_LIMIT else []


def _direct_driver(write, reset):
    """Recognize a state register following a combinational next-state signal."""
    if not write.sequential or not write.nonblocking:
        return
    rhs = unwrap(write.value)
    if isinstance(rhs, ast.ConditionalExpression) and reset:
        test = _level(_condition(rhs), {reset[0]})
        if test == reset and _const(rhs.left) is not None:
            rhs = rhs.right
        elif test and test[1] != reset[1] and _const(rhs.right) is not None:
            rhs = rhs.left
    next_state = _net(rhs)
    if isinstance(next_state, VALUED) and next_state != write.target:
        return next_state, write.target


def _enables(src, dut, writes, flags, reset):
    transitions = defaultdict(set)
    for w in writes:
        if pair := _direct_driver(w, reset):
            transitions[pair[0]].add(pair[1])
    reset_guard = None
    if reset:
        pin, level = reset
        reset_guard = Predicate(pin.name, frozenset({pin}))
        if not level:
            reset_guard = reset_guard.inverted()
    choices = {}
    for write in writes:
        if not write.guards or None in write.guards or len(write.guards) > 3:
            continue
        rows, rank = write.guards, 1
        if not write.sequential:
            rhs = unwrap(write.value)
            if not isinstance(rhs, ast.ConditionalExpression):
                continue
            test = _condition(rhs)
            pred = _predicate(src, dut.body, test) if test is not None else None
            if not pred or not pred.refs.intersection(flags):
                continue
            left, right = rhs.left, rhs.right
            if (_net(right) in transitions[write.target]
                    and _const(left) is not None):
                rows = (*rows, pred)
            elif (_net(left) in transitions[write.target]
                    and _const(right) is not None):
                rows = (*rows, pred.inverted())
            else:
                continue
            rank = 0
        elif not write.nonblocking:
            continue
        # The generated reset arm already excludes the reset level.
        if reset_guard and reset_guard in rows:
            continue
        refs = frozenset().union(*(p.refs for p in rows))
        if not refs.intersection(flags):
            continue
        text = ' && '.join(f'({p.text})' for p in rows)
        if len(text) <= 360:
            pred = Predicate(text, refs)
            choices[pred] = min(rank, choices.get(pred, rank))
    return sorted(choices, key=choices.get)[:48]


def _source_order(symbol):
    return symbol.location.buffer.id, symbol.location.offset


def _upstream(edges, roots):
    distances = {sym: 0 for sym in roots}
    work = deque(roots)
    while work and len(distances) < STEP_LIMIT:
        symbol = work.popleft()
        for other in edges.get(symbol, ()):
            if other not in distances:
                distances[other] = distances[symbol] + 1
                work.append(other)
    return distances


def _bypass_gates(comp, dut, writes, gates, inputs, edges):
    """Admit only acyclic whole-net continuous fan-in with matched single drivers."""
    aliases = False

    def visit(node):
        nonlocal aliases
        if isinstance(node, ast.NetAliasSymbol):
            aliases = True
        if isinstance(node, (ast.InstanceSymbol, ast.ProceduralBlockSymbol)) or (
            isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated
        ):
            return ast.VisitAction.Skip

    dut.body.visit(visit)
    if aliases:
        return set()
    explicit = defaultdict(list)
    for w in writes:
        if isinstance(w.process, ast.ContinuousAssignSymbol) and not _effectful(w.value):
            explicit[w.target].append(w.process)
    analyzer = analysis.AnalysisManager()
    analyzer.analyze(comp)
    checked = {}

    def complete(symbol, active):
        if isinstance(symbol, (ast.ParameterSymbol, ast.EnumValueSymbol)):
            return True
        if symbol in active or len(active) >= 64 or not isinstance(symbol, VALUED):
            return False
        if symbol in checked:
            return checked[symbol]
        drivers = analyzer.getDrivers(symbol)
        if symbol in inputs:
            ok = (len(drivers) == 1 and drivers[0].isInputPort
                  and drivers[0].containingSymbol == dut.body)
        else:
            recognized = explicit.get(symbol, ())
            ok = (len(drivers) == len(recognized) == 1
                  and not drivers[0].flags and drivers[0].containingSymbol == recognized[0]
                  and all(complete(dep, active | {symbol}) for dep in edges[symbol]))
        checked[symbol] = ok
        return ok

    return {gate for gate in gates if all(complete(sym, set())
            for sym in sorted(gate.refs, key=_source_order))}


def _shape(src, data):
    shape = data.type.canonicalType
    if isinstance(shape, ast.ScalarType):
        packed = ''
    elif isinstance(shape, ast.PackedArrayType) and isinstance(shape.elementType, ast.ScalarType):
        dims = getattr(data.declaredType.typeSyntax, 'dimensions', ())
        if len(dims) != 1 or not (packed := src.text(dims[0])):
            return
        packed += ' '
    else:
        return
    sign = ' signed ' if shape.isSigned else ' '
    return sign + packed


def _insert(anchor, names, data, shape, clock, reset, async_reset, gate, bypass):
    clk, high = clock
    shadow, live = names
    edge = 'posedge' if high else 'negedge'
    sensitivity, clear = f'{edge} {clk.name}', ''
    if reset:
        pin, level = reset
        polarity = 'posedge' if level else 'negedge'
        if async_reset:
            sensitivity += f' or {polarity} {pin.name}'
        active = pin.name if level else f'!{pin.name}'
        clear = f"if ({active}) {shadow} <= '0; else "
    dtype = 'reg' if data.type.isFourState else 'bit'
    decl = f'{dtype}{shape}{shadow};'
    if bypass:
        decl += f' wire{shape}{live} = ({gate.text}) ? {data.name} : {shadow};'
    return (
        f'{decl} always @({sensitivity}) {clear}'
        f'if ({gate.text}) {shadow} <= {data.name}; {anchor.rawText}'
    )


def proposals(folder, case, trace):
    if trace.get('values') == case['expected']:
        return []
    driver, comp, dut = bind(folder.resolve(), case)
    src = Source(folder, case, driver)
    manager = driver.sourceManager
    origin = dut.definition.location
    if not manager.isFileLoc(origin):
        return []
    source_file = manager.getFullPath(origin.buffer)
    other = False

    def instances(node):
        nonlocal other
        if isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(node, ast.ProceduralBlockSymbol):
            return ast.VisitAction.Skip
        if isinstance(node, ast.InstanceSymbol) and node != dut:
            loc = node.definition.location
            if node.definition == dut.definition or (
                manager.isFileLoc(loc) and loc.buffer != origin.buffer
                and manager.getFullPath(loc.buffer) == source_file
            ):
                other = True
                return ast.VisitAction.Skip

    comp.getRoot().visit(instances)
    if other:
        return []
    inputs = {
        p.internalSymbol for p in dut.body.portList
        if isinstance(p, ast.PortSymbol) and p.direction.name == 'In'
        and isinstance(p.internalSymbol, VALUED) and p.type.isIntegral
        and 0 < p.type.bitWidth <= 1024 and _local(dut.body, p.internalSymbol)
    }
    domain = _processes(dut, inputs)
    if not domain:
        return []
    clock, (reset, async_reset), clocked, combinational = domain
    excluded = {clock[0], *([reset[0]] if reset else [])}
    flags = {sym for sym in inputs - excluded if sym.type.bitWidth == 1}
    writes = _writes(src, dut, clocked, combinational)
    gates = _enables(src, dut, writes, flags, reset)
    if not gates:
        return []
    fields = {}
    if all(k in trace for k in ('width', 'values', 'probes')) and all(
        isinstance(p, ast.PortSymbol) for p in dut.body.portList
    ):
        fields = observed_outputs(dut, case, trace)
    failing = {n for n, (_, actual, expected) in fields.items() if actual != expected}
    roots = [
        p.internalSymbol for p in dut.body.portList
        if isinstance(p, ast.PortSymbol) and p.direction.name == 'Out'
        and p.name in (failing or case.get('outputs', [case['observe']])) and p.internalSymbol
    ]
    edges = defaultdict(list)
    for w in writes:
        reads = [n.symbol for n in _names(w.value)]
        for pred in w.guards:
            if pred:
                reads.extend(sorted(pred.refs, key=_source_order))
        edges[w.target].extend(reads)
    cone = _upstream(edges, roots)
    drivers = {w.target for w in writes}
    gates = [p for p in gates if all(n in inputs or n in drivers or
             isinstance(n, (ast.ParameterSymbol, ast.EnumValueSymbol)) for n in p.refs)]
    gate_cones = {p: _upstream(edges, sorted(p.refs, key=_source_order)) for p in gates}
    bypass_gates = (
        _bypass_gates(comp, dut, writes, gates, inputs, edges)
        if any(not w.sequential and w.target in cone for w in writes) else set()
    )
    anchors = [
        p for p in clocked if p.parentScope == ast.Scope(dut.body) and p.syntax
        and not p.syntax.attributes and p.syntax.keyword.location.buffer == origin.buffer
        and src.text(p.syntax.keyword) == p.syntax.keyword.rawText
    ]
    if not anchors:
        return []
    stem = next((f'aicflow_capture_{i}' for i in range(128)
                 if all(f'aicflow_capture_{i}'.encode() not in data for data in src.files.values())), None)
    if stem is None:
        return []
    names = (stem, stem + '_live')
    consumers = defaultdict(list)
    sites = 0
    for w in sorted(writes, key=lambda w: cone.get(w.target, STEP_LIMIT)):
        if sites == CONSUMER_LIMIT:
            break
        if w.target not in cone or _effectful(w.value) or (w.sequential and not w.nonblocking):
            continue
        matches = [
            r for r in _names(w.value)
            if r.symbol in inputs - excluded and r.sourceRange.start.buffer == origin.buffer
            and src.text(r) == r.symbol.name
        ]
        if matches:
            for r in matches:
                consumers[r.symbol].append((w, r))
            sites += 1

    # Consumer distance and guard structure rank candidates. Checker samples are
    # used to select the output cone, never to infer clock edges.
    candidates = []
    for data, uses in consumers.items():
        shape = _shape(src, data)
        if not shape:
            continue
        by_write = defaultdict(list)
        for w, r in uses:
            by_write[w].append(r)
        for gate_index, gate in enumerate(gates):
            if data in gate.refs:
                continue
            needed = {data, *excluded, *gate.refs}
            anchor = next((a for a in anchors if all(n.isDeclaredBefore(a) is True for n in needed)), None)
            if anchor is None:
                continue
            token = anchor.syntax.keyword
            path = src.span(token)[0]
            usable = {
                w: rs for w, rs in by_write.items()
                if w.target not in gate_cones[gate]
                and all((span := src.span(r)) and span[0] == path for r in rs)
            }
            for bypass in (False, True):
                if bypass and gate not in bypass_gates:
                    continue
                selected = {
                    w: rs for w, rs in usable.items()
                    if not bypass or (not w.sequential and data.type.isFourState)
                }
                if not selected:
                    continue
                code = _insert(token, names, data, shape, clock, reset, async_reset, gate, bypass)
                target = names[int(bypass)]
                kind = 'capture-bypass' if bypass else 'capture-held'
                groups = [list(selected)] if len(selected) > 1 else []
                groups += [[w] for w in selected]
                for group in groups:
                    order = (min(cone[w.target] for w in group), gate_index, bypass, -len(group))
                    replacements = [(token, code)]
                    replacements.extend((r, target) for w in group for r in selected[w])
                    candidates.append((order, kind, replacements))
    for _, kind, replacements in sorted(candidates, key=lambda row: row[0]):
        src.emit(kind, replacements)
        if len(src.proposals) >= LIMIT:
            break
    return list(src.proposals.values())
