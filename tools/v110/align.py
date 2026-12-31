"""One-edge output alignment hypotheses from public checker streams and elaborated RTL."""
from collections import defaultdict
from dataclasses import dataclass

from pyslang import analysis, ast

from tools.v14r5.brief import bind
from tools.v18.generate import unwrap
from tools.v18.routing import _same
from tools.v19.gates import observed_outputs
from tools.v19.source import LIMIT, Source
from tools.v110.capture import (
    VALUED, _assignment, _condition, _const, _effectful, _level, _local, _names, _net,
    _processes, _sequence, _shape,
)

MAX_FIELDS = 64


@dataclass(frozen=True)
class Route:
    target: ast.Symbol
    process: ast.Symbol
    value: ast.Expression
    left: ast.Expression | None
    clocked: bool
    reset_left: ast.Expression | None = None
    reset_value: ast.Expression | None = None


@dataclass(frozen=True)
class Shift:
    offset: int
    corrected: int
    residual: int
    samples: int


def _shifts(actual, expected):
    """Compare equal-size shifted windows. Checkpoints need not be clock edges."""
    if len(actual) != len(expected) or len(actual) < 6 or actual == expected:
        return []
    fits = []
    # Use the same interior checkpoints to compare earlier and later evidence.
    for offset in (1, -1):
        rows = [(actual[i], actual[i - offset], expected[i]) for i in range(1, len(expected) - 1)]
        wrong = sum(a != e for a, _, e in rows)
        corrected = sum(a != e and b == e for a, b, e in rows)
        residual = sum(b != e for _, b, e in rows)
        if corrected >= 2 and residual * 2 <= wrong and len({e for _, _, e in rows}) >= 2:
            fits.append(Shift(offset, corrected, residual, len(rows)))
    if len(fits) == 2 and (fits[0].corrected, fits[0].residual) == (fits[1].corrected, fits[1].residual):
        return []
    return fits


def _whole(expr, body):
    if expr is not None and isinstance(symbol := _net(expr), VALUED) and _local(body, symbol):
        if symbol.parentScope == ast.Scope(body):
            return symbol


def _writes(stmt, body, clocked):
    writes = {}
    for sub in _sequence(stmt):
        a = _assignment(sub)
        if a is None or a.isNonBlocking != clocked:
            return {}
        dest = _whole(a.left, body)
        if not dest or dest in writes:
            return {}
        writes[dest] = a
    return writes


def _routes(body, clocked, combinational, reset):
    grouped = defaultdict(list)
    for member in body:
        if isinstance(member, ast.ContinuousAssignSymbol):
            a = member.assignment
            if a.timingControl is None and (dest := _whole(a.left, body)):
                grouped[dest].append(Route(dest, member, a.right, a.left, False))
        elif isinstance(member, ast.NetSymbol) and member.initializer is not None:
            grouped[member].append(Route(member, member, member.initializer, None, False))
    for proc in [*clocked, *combinational]:
        if proc.parentScope != ast.Scope(body):
            continue
        sequential = proc in clocked
        stmt = proc.body.stmt if isinstance(proc.body, ast.TimedStatement) else proc.body
        seq = _sequence(stmt)
        initial = {}
        if sequential and reset and len(seq) == 1 and isinstance(seq[0], ast.ConditionalStatement):
            cond = seq[0]
            if _level(_condition(cond), {reset[0]}) != reset or cond.ifFalse is None:
                continue
            initial = _writes(cond.ifTrue, body, True)
            active = _writes(cond.ifFalse, body, True)
            if initial.keys() != active.keys():
                continue
        else:
            active = _writes(stmt, body, sequential)
        for dest, a in active.items():
            value = a.right
            reset_left = reset_value = None
            if dest in initial:
                reset_left, reset_value = initial[dest].left, initial[dest].right
            elif sequential and reset and isinstance(conditional := unwrap(value), ast.ConditionalExpression):
                level = _level(_condition(conditional), {reset[0]})
                if level == reset:
                    value, reset_value = conditional.right, conditional.left
                elif level and level[0] == reset[0]:
                    value, reset_value = conditional.left, conditional.right
            if reset_value is not None and _const(reset_value) is None:
                continue
            grouped[dest].append(Route(dest, proc, value, a.left, sequential, reset_left, reset_value))
    return grouped


def _known_routes(comp, body, grouped):
    analyzer = analysis.AnalysisManager()
    analyzer.analyze(comp)
    known = {}
    for target, rows in grouped.items():
        if len(rows) != 1 or not target.type.isIntegral:
            continue
        row, = rows
        drivers = analyzer.getDrivers(target)
        if isinstance(row.process, ast.NetSymbol):
            if not drivers:
                known[target] = row
            continue
        if len(drivers) != 1:
            continue
        driver, = drivers
        if not driver.flags and driver.containingSymbol == row.process and (
            driver.bounds == (0, target.type.bitWidth - 1)
        ):
            known[target] = row
    return known


def _unique_source(src, comp, dut):
    manager = src.manager
    origin = dut.definition.location
    if not manager.isFileLoc(origin):
        return
    path = manager.getFullPath(origin.buffer)
    safe = True

    def visit(node):
        nonlocal safe
        if isinstance(node, ast.InstanceSymbol) and node != dut:
            loc = node.definition.location
            if node.definition == dut.definition or (
                manager.isFileLoc(loc) and loc.buffer != origin.buffer and manager.getFullPath(loc.buffer) == path
            ):
                safe = False
                return ast.VisitAction.Skip
        if isinstance(node, ast.ProceduralBlockSymbol) or (
            isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated
        ):
            return ast.VisitAction.Skip

    comp.getRoot().visit(visit)
    if safe:
        return origin.buffer


def _terminal(body, route):
    """A stage on a port must not feed the existing logic with the delayed value."""
    written = {route.left, route.reset_left}
    terminal = True

    def visit(node):
        nonlocal terminal
        if isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(node, ast.InstanceSymbol):
            for c in node.portConnections:
                if c.expression and any(n.symbol == route.target for n in _names(c.expression)):
                    terminal = False
            return ast.VisitAction.Skip
        if isinstance(node, ast.NetAliasSymbol):
            terminal = False
        if isinstance(node, ast.NamedValueExpression) and node.symbol == route.target and node not in written:
            terminal = False

    body.visit(visit)
    return terminal


def _visible(src, body, expr, site):
    text = src.text(expr)
    if not text or len(text) > 256 or _effectful(expr):
        return
    if all(_local(body, n.symbol) and src.text(n) == n.symbol.name
           and n.symbol.isDeclaredBefore(site) is True for n in _names(expr)):
        return text


def _same_source(node, buffer):
    return node and node.sourceRange.start.buffer == buffer


def _shape_text(src, symbol):
    return _shape(src, symbol) if 0 < symbol.type.bitWidth <= 1024 else None


def _delay(src, body, route, anchor, clock, reset, asynchronous, name, shape, buffer):
    clk, level = clock
    token = anchor.syntax.keyword
    dtype = 'reg' if route.target.type.isFourState else 'bit'
    edge = 'posedge' if level else 'negedge'
    sensitivity, clear = f'{edge} {clk.name}', ''
    if reset:
        pin, active = reset
        if asynchronous:
            sensitivity += f" or {'posedge' if active else 'negedge'} {pin.name}"
        test = pin.name if active else '!' + pin.name
        initial = "'0"
        if route.reset_value is not None:
            initial = _visible(src, body, route.reset_value, anchor)
            if not initial:
                return
        clear = f'if ({test}) {route.target.name} <= {initial}; else '
    if route.clocked:
        decl = f'{dtype}{shape}{name};'
        code = f'{decl} always @({sensitivity}) {clear}{route.target.name} <= {name};'
        lefts = [n for n in (route.left, route.reset_left) if n is not None]
    else:
        raw = name + '_raw'
        # Keep expression and sizing context in the original combinational process.
        raw_type = 'wire' if route.target.type.isFourState and not isinstance(
            route.process, ast.ProceduralBlockSymbol
        ) else dtype
        decl = f'{raw_type}{shape}{raw}; {dtype}{shape}{name};'
        reset_shadow = clear.replace(f'{route.target.name} <= ', f'{name} <= ', 1)
        code = (f'{decl} always @({sensitivity}) {reset_shadow}{name} <= {raw}; '
                f'assign {route.target.name} = {name};')
        lefts = [route.left]
        name = raw
    if all(_same_source(n, buffer) and src.text(n) == route.target.name for n in lefts):
        return [(token, f'{code} {token.rawText}'), *((n, name) for n in lefts)]


def _fan_in(body, known, inputs, expr, forbidden):
    """Require a local acyclic expression up to an input or a known register."""
    def valid(symbol, path):
        if symbol in forbidden or symbol in path or len(path) >= 32:
            return False
        if symbol in inputs or isinstance(symbol, (ast.ParameterSymbol, ast.EnumValueSymbol)):
            return True
        route = known.get(symbol)
        if route is None or _effectful(route.value):
            return False
        return route.clocked or all(valid(n.symbol, path | {symbol}) for n in _names(route.value))

    return all(_local(body, n.symbol) and valid(n.symbol, set()) for n in _names(expr))


def _earlier_stage(symbol, known):
    seen = set()
    while symbol not in seen and len(seen) < 16:
        seen.add(symbol)
        stage = known.get(symbol)
        if stage is None or stage.clocked:
            return stage
        other = _net(stage.value)
        if not isinstance(other, VALUED) or not _same(symbol.type, other.type):
            return
        symbol = other


def _selected_symbols(expr):
    selected = set()

    def visit(n):
        if isinstance(n, (ast.ElementSelectExpression, ast.RangeSelectExpression)):
            selected.add(_net(n.value))

    expr.visit(visit)
    return selected


def _tap(src, body, route, known, inputs, reset, asynchronous, offset, buffer):
    """Move one coherent set of RHS occurrences across a proved adjacent transfer."""
    rhs = unwrap(route.value)
    if _effectful(rhs):
        return
    complete = _visible(src, body, rhs, route.process)
    if not complete or not _fan_in(body, known, inputs, rhs, {route.target}):
        return
    new_site = (asynchronous or isinstance(route.process, ast.NetSymbol)
                or isinstance(route.process, ast.ProceduralBlockSymbol) and not route.clocked)
    selected = _selected_symbols(rhs)
    refs = defaultdict(list)
    for leaf in _names(rhs):
        if _same_source(leaf, buffer) and src.text(leaf) == leaf.symbol.name:
            refs[leaf.symbol].append(leaf)
    for symbol, leaves in refs.items():
        if symbol == route.target or not isinstance(symbol, VALUED):
            continue
        if offset < 0:
            stage = _earlier_stage(symbol, known)
            if not stage or not stage.clocked:
                continue
            value = unwrap(stage.value)
            raw = _visible(src, body, value, route.process)
            if not raw or not value.type.isIntegral or value.type.bitWidth != symbol.type.bitWidth:
                continue
            if value.type.isFourState != symbol.type.isFourState:
                continue
            if not _fan_in(body, known, inputs, value, {route.target, symbol}):
                continue
            gated = stage.reset_value is not None and not route.clocked
            if symbol in selected and (gated or not isinstance(value, ast.NamedValueExpression)
                                       or not _same(symbol.type, value.type)
                                       or symbol.type.fixedRange != value.type.fixedRange):
                continue
            if gated:
                initial = _visible(src, body, stage.reset_value, route.process)
                if not reset or not initial or not reset[0].isDeclaredBefore(route.process):
                    continue
                test = reset[0].name if reset[1] else '!' + reset[0].name
                raw = f'({test} ? ({initial}) : ({raw}))'
            elif not new_site and isinstance(value, ast.NamedValueExpression):
                continue  # Existing literal adjacent-name substitution belongs to state.py.
            elif not isinstance(value, ast.NamedValueExpression):
                raw = f'({raw})'
            if gated or value.type.isSigned != symbol.type.isSigned:
                cast = '$signed' if symbol.type.isSigned else '$unsigned'
                raw = f'{cast}({raw})'
            yield 'align-tap-earlier', [(n, raw) for n in leaves]
        elif new_site:
            for stage in known.values():
                if (stage.clocked and (source := _net(stage.value)) is not None
                        and source == symbol and stage.target != route.target
                        and _same(symbol.type, stage.target.type)
                        and (symbol not in selected or symbol.type.fixedRange == stage.target.type.fixedRange)
                        and stage.target.isDeclaredBefore(route.process) is True):
                    yield 'align-tap-later', [(n, stage.target.name) for n in leaves]


def proposals(folder, case, trace):
    if not trace.get('values') or trace['values'] == case['expected'] or 'width' not in trace:
        return []
    driver, comp, dut = bind(folder.resolve(), case)
    src = Source(folder, case, driver)
    body = dut.body
    if not all(isinstance(p, ast.PortSymbol) for p in body.portList):
        return []
    fields = observed_outputs(dut, case, {**trace, 'probes': trace.get('probes', [])})
    outputs = {
        p.name: p.internalSymbol for p in body.portList
        if p.direction.name == 'Out' and isinstance(p.internalSymbol, VALUED)
    }
    evidence = [(outputs[n], fit) for n, (_, actual, expected) in fields.items() if n in outputs
                for fit in _shifts(actual, expected)]
    if not evidence or (buffer := _unique_source(src, comp, dut)) is None:
        return []
    inputs = {
        p.internalSymbol for p in body.portList if p.direction.name == 'In'
        and isinstance(p.internalSymbol, VALUED) and _local(body, p.internalSymbol)
    }
    domain = _processes(dut, inputs)
    if not domain:
        return []
    clock, (reset, asynchronous), clocked, combinational = domain
    known = _known_routes(comp, body, _routes(body, clocked, combinational, reset))
    anchors = [p for p in clocked if p.parentScope == ast.Scope(body) and p.syntax and not p.syntax.attributes
               and p.syntax.keyword.location.buffer == buffer and src.span(p.syntax.keyword)]
    name = next((f'aicflow_align_{i}' for i in range(128)
                 if all(f'aicflow_align_{i}'.encode() not in data for data in src.files.values())), None)
    if not anchors or name is None:
        return []
    pending = []
    for target, fit in evidence[:MAX_FIELDS]:
        route = known.get(target)
        if route is None or not _terminal(body, route):
            continue
        shape = _shape_text(src, target)
        if not shape:
            continue
        sampled = f'{fit.corrected} corrected and {fit.residual} remaining in {fit.samples} shifted checker samples'
        rank = (fit.residual, -fit.corrected)
        if fit.offset == 1 and route.left is not None:
            needed = (target, clock[0], *([reset[0]] if reset else []))
            anchor = next((p for p in anchors if all(n.isDeclaredBefore(p) is True for n in needed)), None)
            if anchor is not None:
                changes = _delay(src, body, route, anchor, clock, reset, asynchronous, name, shape, buffer)
                if changes:
                    kind = 'align-delay-nba' if route.clocked else 'align-delay-comb'
                    pending.append(((*rank, 0), kind, ['Earlier observations fit the expected output. ' + sampled,
                                    'Add one register on the existing clock at the observed port.'], changes))
        for kind, changes in _tap(src, body, route, known, inputs, reset, asynchronous, fit.offset, buffer):
            pending.append(((*rank, 1), kind, [sampled, 'Use an adjacent stage with a bound driver in the same module.'],
                            changes))
    for _, kind, reasons, changes in sorted(pending, key=lambda item: item[0]):
        before = len(src.proposals)
        src.emit(kind, changes)
        if len(src.proposals) > before:
            next(reversed(src.proposals.values()))['reasons'] = reasons
        if len(src.proposals) >= LIMIT:
            break
    return list(src.proposals.values())
