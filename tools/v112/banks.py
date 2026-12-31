"""Trace-validated realignment of packed fields along existing register transfers."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cache
from itertools import groupby
from pathlib import Path

from pyslang import ast

from tools.v110.capture import (
    VALUED, _assignment, _body, _condition, _const, _effectful, _level, _local,
    _names, _net, _predicate, _processes, _sequence,
)
from tools.v111.transaction import MAX_SAMPLES, Test, assignment_counts, mask, value
from tools.v14r5.brief import bind
from tools.v19.gates import observed_outputs
from tools.v19.source import LIMIT, Source

MAX_WIDTH = 256
MAX_STEPS = 512
MAX_BITS = 4096
MAX_STAGES = 12
MAX_TRIALS = 96


@dataclass(frozen=True)
class Write:
    bits: tuple
    expr: ast.Expression
    process: ast.ProceduralBlockSymbol
    path: tuple
    symbols: tuple


def _vector(typ):
    return typ.isSimpleBitVector and not typ.isSigned and 0 < typ.bitWidth <= MAX_WIDTH


def _select(expr):
    typ = expr.value.type
    if not _vector(typ) or typ.isScalar:
        return
    shape = typ.fixedRange
    if isinstance(expr, ast.ElementSelectExpression):
        first = last = _const(expr.selector)
    else:
        first, last = _const(expr.left), _const(expr.right)
        if first is None or last is None:
            return
        if expr.selectionKind.name != 'Simple':
            if last < 1:
                return
            if expr.selectionKind.name == 'IndexedUp':
                low, high = first, first + last - 1
            elif expr.selectionKind.name == 'IndexedDown':
                low, high = first - last + 1, first
            else:
                return
            first, last = (high, low) if shape.isDescending else (low, high)
    if first is None or not shape.containsPoint(first) or not shape.containsPoint(last):
        return
    start, stop = shape.translateIndex(last), shape.translateIndex(first) + 1
    if stop - start == expr.type.bitWidth:
        return slice(start, stop)


def _wire(expr, body, *, lvalue=False, depth=0):
    """Describe an unmodified transfer in least-significant-bit order."""
    if depth > MAX_STAGES or not _vector(expr.type):
        return
    if not lvalue and (literal := _const(expr)) is not None:
        return tuple((literal >> i) & 1 for i in range(expr.type.bitWidth))
    if isinstance(expr, ast.NamedValueExpression):
        if isinstance(expr.symbol, VALUED) and _local(body, expr.symbol):
            return tuple((expr.symbol, i) for i in range(expr.type.bitWidth))
    if isinstance(expr, (ast.ElementSelectExpression, ast.RangeSelectExpression)):
        bounds = _select(expr)
        if bounds is not None:
            vector = _wire(expr.value, body, lvalue=lvalue, depth=depth + 1)
            if vector:
                return vector[bounds]
    if isinstance(expr, ast.ConcatenationExpression):
        parts = [_wire(item, body, lvalue=lvalue, depth=depth + 1) for item in reversed(expr.operands)]
        if all(parts):
            return tuple(bit for part in parts for bit in part)
    if not lvalue and isinstance(expr, ast.ConversionExpression) and expr.isImplicit:
        base = _wire(expr.operand, body, depth=depth + 1)
        if base:
            padding = (0,) * max(0, expr.type.bitWidth - len(base))
            return (base + padding)[:expr.type.bitWidth]


def _domain(dut, inputs):
    domain = _processes(dut, inputs)
    if domain:
        return domain[2]
    # The existing domain detector only recognizes reset arms with scalar LHS nodes.
    # Admit an async concatenated reset only on a matching explicit sensitivity edge.
    procs = []

    def collect(node):
        if isinstance(node, ast.InstanceSymbol) or (
            isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated
        ):
            return ast.VisitAction.Skip
        if isinstance(node, ast.ProceduralBlockSymbol):
            procs.append(node)
            return ast.VisitAction.Skip

    dut.body.visit(collect)
    clocked = []
    edges, resets = set(), set()
    for proc in procs:
        if proc.parentScope != ast.Scope(dut.body):
            return
        if proc.procedureKind.name in ('Initial', 'Final', 'AlwaysComb'):
            continue
        if proc.procedureKind.name not in ('Always', 'AlwaysFF') or not isinstance(proc.body, ast.TimedStatement):
            return
        timing = proc.body.timing
        if isinstance(timing, ast.ImplicitEventControl):
            continue
        events = timing.events if isinstance(timing, ast.EventListControl) else [timing]
        if not 1 <= len(events) <= 2 or any(
            not isinstance(e, ast.SignalEventControl) or e.iffCondition is not None
            or e.edge.name not in ('PosEdge', 'NegEdge') or _net(e.expr) not in inputs
            or _net(e.expr).type.bitWidth != 1 for e in events
        ):
            return
        active = {(_net(e.expr), int(e.edge.name == 'PosEdge')) for e in events}
        if len(events) == 2:
            statements = _sequence(proc.body.stmt)
            if len(statements) != 1 or not isinstance(statements[0], ast.ConditionalStatement):
                return
            first = statements[0]
            reset = _level(_condition(first), inputs)
            arm = [_assignment(s) for s in _sequence(first.ifTrue)]
            if (reset not in active or len(active) != 2 or first.ifFalse is None or not arm or
                    not all(a and a.isNonBlocking and _const(a.right) is not None
                            and _wire(a.left, dut.body, lvalue=True) for a in arm)):
                return
            active.remove(reset)
            resets.add(reset)
        edges.update(active)
        clocked.append(proc)
    if len(edges) == 1 and len(resets) == 1 and not ({symbol for symbol, _ in edges} & {s for s, _ in resets}):
        return clocked


def _writes(src, dut, processes):
    """Record source-ordered nonblocking writes and reject competing or unmodeled drivers."""
    body = dut.body
    writes = []
    remaining = MAX_STEPS

    def walk(stmt, proc, path):
        nonlocal remaining
        if stmt is None or remaining < 0 or len(path) > MAX_STAGES:
            return
        remaining -= 1
        stmt = _body(stmt)
        if isinstance(stmt, ast.StatementList):
            for child in stmt.list:
                walk(child, proc, path)
            return
        if isinstance(stmt, ast.ConditionalStatement):
            expr = _condition(stmt)
            if expr is not None and _predicate(src, body, expr):
                walk(stmt.ifTrue, proc, (*path, Test(expr)))
                walk(stmt.ifFalse, proc, (*path, Test(expr, False)))
            return
        if isinstance(stmt, ast.CaseStatement):
            if stmt.condition.name != 'Normal' or not _predicate(src, body, stmt.expr):
                return
            labels = [tuple(_const(item) for item in row.expressions) for row in stmt.items]
            flat = tuple(item for group in labels for item in group)
            if None in flat or len(set(flat)) != len(flat):
                return
            for row, group in zip(stmt.items, labels, strict=True):
                walk(row.stmt, proc, (*path, Test(stmt.expr, labels=group)))
            if flat:
                walk(stmt.defaultCase, proc, (*path, Test(stmt.expr, False, flat)))
            return
        assign = _assignment(stmt)
        if assign is None or not assign.isNonBlocking or _effectful(assign.right):
            return
        bits = _wire(assign.left, body, lvalue=True)
        if bits and len(set(bits)) == len(bits) and len(bits) == assign.right.type.bitWidth:
            symbols = tuple(ref.symbol for ref in _names(assign.left) if isinstance(ref.symbol, VALUED))
            writes.append(Write(bits, assign.right, proc, path, symbols))

    for process in processes:
        if process.parentScope == ast.Scope(body):
            walk(process.body.stmt, process, ())
    if remaining < 0:
        return []
    counts = assignment_counts(body)
    modeled = Counter(symbol for row in writes for symbol in row.symbols)
    owners = defaultdict(set)
    for row in writes:
        for symbol in row.symbols:
            owners[symbol].add(row.process)
    excluded = {symbol for symbol in modeled if modeled[symbol] != counts[symbol] or len(owners[symbol]) != 1}
    return [row for row in writes if not excluded.intersection(row.symbols)]


def _event(src, write):
    return tuple(test.key(src) for test in write.path)


def _lineage(src, body, writes, inputs):
    """Index actual per-bit edges. Every nonconstant driver must agree on each edge."""
    parents = defaultdict(set)
    for row in writes:
        rhs = _wire(row.expr, body)
        event = _event(src, row)
        for i, bit in enumerate(row.bits):
            if rhs is None:
                parents[bit].add(None)
            elif isinstance(rhs[i], tuple):
                parents[bit].add((rhs[i], event))

    def follow(bit):
        cursor = bit
        events = []
        seen = set()
        while cursor in parents:
            incoming = parents[cursor]
            if len(incoming) != 1 or None in incoming:
                break
            if cursor in seen or len(events) >= MAX_STAGES:
                return
            seen.add(cursor)
            cursor, event = next(iter(incoming))
            events.append(event)
        return cursor, tuple(reversed(events))

    offsets = dict.fromkeys(parents)
    for signal in inputs:
        offsets.update(dict.fromkeys((signal, bit) for bit in range(signal.type.bitWidth)))
    if len(offsets) > MAX_BITS:
        return {}, {}
    routes = {}
    stages = defaultdict(lambda: defaultdict(list))
    for bit in offsets:
        route = follow(bit)
        if route:
            routes[bit] = route
            stages[route[1]][route[0]].append(bit)
    return routes, stages


def _aliases(body):
    """Bind driven output views so a combinational alias can expose a register bank."""
    counts = assignment_counts(body)
    expressions = {}
    for member in body:
        if isinstance(member, ast.ContinuousAssignSymbol):
            target = _net(member.assignment.left)
            expr = member.assignment.right
        elif isinstance(member, ast.NetSymbol) and member.initializer is not None:
            target, expr = member, member.initializer
        else:
            continue
        if (isinstance(target, VALUED) and counts[target] == 1 and _local(body, target)
                and _vector(target.type) and not _effectful(expr)):
            expressions[target] = expr
    return expressions


def _registers(body, fields, aliases, registers):
    touched = set()
    pending = list(fields)
    seen = set()
    while pending and len(seen) <= MAX_STEPS:
        symbol = pending.pop()
        if symbol in seen:
            continue
        seen.add(symbol)
        if symbol in registers:
            touched.add(symbol)
        elif symbol in aliases:
            pending.extend(ref.symbol for ref in _names(aliases[symbol]) if _local(body, ref.symbol))
    return touched if len(seen) <= MAX_STEPS else set()


def _operands(expr, body):
    """Find editable wire operands without descending into select indices."""
    refs = []
    valid = True

    def visit(node):
        nonlocal valid
        if not isinstance(node, (ast.NamedValueExpression, ast.ElementSelectExpression, ast.RangeSelectExpression)):
            return
        if isinstance(node, ast.NamedValueExpression) and not isinstance(node.symbol, VALUED):
            return
        bits = _wire(node, body)
        if not bits or not all(isinstance(bit, tuple) for bit in bits):
            valid = False
        else:
            refs.append((node, bits))
        return ast.VisitAction.Skip

    expr.visit(visit)
    return refs if valid else []


def _indices(symbol, low, high):
    shape = symbol.type.fixedRange
    if shape.isDescending:
        return shape.right + low, shape.right + high
    return shape.right - low, shape.right - high


def _format(bits):
    chunks = []
    for symbol, part in groupby(bits, key=lambda bit: bit[0]):
        offsets = tuple(bit[1] for bit in part)
        start = offsets[0]
        while offsets:
            length = 1
            while length < len(offsets) and offsets[length] == start + length:
                length += 1
            end = start + length - 1
            low, high = _indices(symbol, start, end)
            if length == symbol.type.bitWidth:
                text = symbol.name
            elif length == 1:
                text = f'{symbol.name}[{low}]'
            else:
                text = f'{symbol.name}[{high}:{low}]'
            chunks.append(text)
            offsets = offsets[length:]
            if offsets:
                start = offsets[0]
    return chunks[0] if len(chunks) == 1 else '{' + ', '.join(reversed(chunks)) + '}'


def _replacement(src, row, node, old, new):
    if old == new:
        return
    targets = {symbol for symbol, _ in new}
    if any(symbol.isDeclaredBefore(row.process) is not True for symbol in targets):
        return
    if len(targets) == 1 and isinstance(node, (ast.RangeSelectExpression, ast.ElementSelectExpression)):
        peer, = targets
        base = node.value
        if (isinstance(base, ast.NamedValueExpression) and
                base.type.fixedRange == peer.type.fixedRange and
                tuple(offset for _, offset in old) == tuple(offset for _, offset in new)):
            return base, peer.name
    if any(isinstance(ref.symbol, ast.ParameterSymbol) for ref in _names(node)):
        return
    if src.span(node):
        return node, _format(new)


def _plans(src, body, writes, observed, routes, stages):
    consumers = defaultdict(list)
    for row in writes:
        if observed.intersection(row.symbols) and _const(row.expr) is None:
            consumers[_event(src, row)].append(row)
    for sites in consumers.values():
        refs = [(row, node, bits) for row in sites for node, bits in _operands(row.expr, body)]
        if not 1 <= len(refs) <= 64:
            continue
        for available in stages.values():
            replacements = []
            revised = defaultdict(dict)
            retained = defaultdict(set)
            support = 0
            for row, node, bits in refs:
                destinations = [available.get(routes[bit][0], ()) if bit in routes else () for bit in bits]
                if any(len(targets) != 1 for targets in destinations):
                    retained[row].update(bits)
                    continue
                new = tuple(targets[0] for targets in destinations)
                if any(symbol in observed for symbol, _ in new) and new != bits:
                    retained[row].update(bits)
                    continue
                support += 1
                if new == bits:
                    retained[row].update(bits)
                    continue
                replacement = _replacement(src, row, node, bits, new)
                if replacement:
                    replacements.append(replacement)
                    revised[row].update(zip(bits, new, strict=True))
                else:
                    retained[row].update(bits)
            if any(retained[row].intersection(mapping) for row, mapping in revised.items()):
                continue
            destinations = {symbol for mapping in revised.values() for symbol, _ in mapping.values()}
            if replacements and (support >= 2 or len(destinations) >= 2):
                yield replacements, revised


class _Replay:
    def __init__(self, writes, inputs, aliases, fields, trace):
        self.writes = writes
        self.inputs = inputs
        self.aliases = aliases
        self.fields = fields
        self.trace = trace
        self.registers = {symbol for row in writes for symbol, _ in row.bits}

    def run(self, phase, revised=None):
        stop = min(len(self.trace['values']), MAX_SAMPLES)
        registers = {}
        samples = {symbol: [] for symbol in self.fields}
        for i in range(stop):
            # The first checkpoint seeds only registers whose first edge cannot be modeled.
            index = max(0, i - phase)
            pins = self.trace['pins'][index]
            probes = self.trace['probes'][i]
            read = self._reader(registers, pins)
            update = dict(registers)
            guards = {}
            for row in self.writes:
                active = self._active(row.path, read, guards)
                if active is False:
                    continue
                change = revised.get(row) if revised else None
                values = value(row.expr, self._redirect(read, change)) if active else None
                self._assign(update, row.bits, values)
            if i == 0:
                for symbol in self.registers:
                    _, valid = update.get(symbol, (0, 0))
                    initial = probes.get(symbol.name)
                    if initial is None and symbol in self.fields:
                        initial = self.fields[symbol][1][0]
                    if initial is not None and valid != mask(symbol):
                        update[symbol] = (initial, mask(symbol))
            registers = update
            read = self._reader(registers, self.trace['pins'][i])
            for symbol in samples:
                samples[symbol].append(read(symbol))
        return samples

    def _reader(self, registers, pins):
        active = set()

        @cache
        def read(symbol):
            if symbol in self.inputs:
                return pins.get(symbol.name)
            if symbol in registers:
                bits, valid = registers[symbol]
                return bits if valid == mask(symbol) else None
            if symbol in self.aliases and symbol not in active and len(active) < MAX_STAGES:
                active.add(symbol)
                result = value(self.aliases[symbol], read)
                active.remove(symbol)
                return result

        return read

    @staticmethod
    def _active(path, read, cache):
        for test in path:
            if test not in cache:
                cache[test] = value(test.expr, read)
            result = cache[test]
            if result is None:
                return
            active = result in test.labels if test.labels else bool(result)
            if active != test.positive:
                return False
        return True

    @staticmethod
    def _assign(update, targets, result):
        for position, (symbol, index) in enumerate(targets):
            bits, valid = update.get(symbol, (0, 0))
            flag = 1 << index
            if result is None:
                update[symbol] = bits & ~flag, valid & ~flag
            else:
                bits = (bits & ~flag) | (((result >> position) & 1) << index)
                update[symbol] = bits, valid | flag

    @staticmethod
    def _redirect(read, change):
        if not change:
            return read
        overlays = defaultdict(list)
        for (symbol, index), destination in change.items():
            overlays[symbol].append((index, destination))

        def redirected(symbol):
            original = read(symbol)
            if symbol not in overlays:
                return original
            if original is None and len(overlays[symbol]) != symbol.type.bitWidth:
                return
            result = original or 0
            for index, (peer, offset) in overlays[symbol]:
                sample = read(peer)
                if sample is None:
                    return
                result = (result & ~(1 << index)) | (((sample >> offset) & 1) << index)
            return result

        return redirected


def _errors(fields, samples):
    return tuple(sum(got != want for got, want in zip(samples[symbol], expected))
                 for symbol, (_, _, expected) in fields.items())


def _fits_baseline(fields, samples):
    return all(all(got == want for got, want in zip(samples[symbol], actual))
               for symbol, (_, actual, _) in fields.items())


def _joined(left, right):
    combined = {row: mapping.copy() for row, mapping in left.items()}
    for row, mapping in right.items():
        available = combined.setdefault(row, {})
        if any(bit in available and available[bit] != dest for bit, dest in mapping.items()):
            return
        available.update(mapping)
    return combined


def proposals(folder: Path, case: dict, trace: dict) -> list[dict]:
    """Find coordinated stage substitutions that reproduce all observed output fields."""
    rows = len(trace.get('values', ()))
    if (rows < 8 or rows != len(case['expected']) or trace['values'] == case['expected']
            or 'width' not in trace or any(len(trace.get(key, ())) != rows for key in ('pins', 'probes'))):
        return []
    driver, compilation, dut = bind(folder.resolve(), case)
    src = Source(folder, case, driver)
    body = dut.body
    if not all(isinstance(port, ast.PortSymbol) for port in body.portList):
        return []
    inputs = {port.internalSymbol for port in body.portList if port.direction.name == 'In'
              and isinstance(port.internalSymbol, VALUED) and _local(body, port.internalSymbol)
              and _vector(port.type)}
    fields = observed_outputs(dut, case, trace)
    fields = {port.internalSymbol: fields[port.name] for port in body.portList if port.name in fields}
    if not fields or any(not isinstance(symbol, VALUED) or not _vector(symbol.type) for symbol in fields):
        return []
    processes = _domain(dut, inputs)
    if not processes:
        return []
    writes = _writes(src, dut, processes)
    if not writes:
        return []
    aliases = _aliases(body)
    replay = _Replay(writes, inputs, aliases, fields, trace)
    observed = _registers(body, fields, aliases, replay.registers)
    if not observed:
        return []
    routes, stages = _lineage(src, body, writes, inputs)
    if len(stages) < 2:
        return []
    phases = [phase for phase in (0, 1) if _fits_baseline(fields, replay.run(phase))]
    if not phases:
        return []
    baseline = _errors(fields, {symbol: actual[:MAX_SAMPLES] for symbol, (_, actual, _) in fields.items()})
    if sum(baseline) < 2:
        return []

    def check(change):
        errors = [_errors(fields, replay.run(phase, change)) for phase in phases]
        viable = [row for row in errors if all(got <= old for got, old in zip(row, baseline))]
        return min(viable, key=sum) if viable else baseline

    trials = 0
    partial = []
    for splices, change in _plans(src, body, writes, observed, routes, stages):
        if trials >= MAX_TRIALS or len(src.proposals) >= LIMIT:
            break
        trials += 1
        errors = check(change)
        if not any(errors):
            src.emit('bank-stage-align', splices)
        elif errors != baseline:
            partial.append((sum(errors), splices, change))

    # A publication trigger can be decoded in several branches. Try merging
    # independently improving groups within the same bounded replay budget.
    partial.sort(key=lambda row: row[0])
    for index, (_, left_splices, left) in enumerate(partial):
        for _, right_splices, right in partial[index + 1:]:
            if trials >= MAX_TRIALS or len(src.proposals) >= LIMIT:
                break
            change = _joined(left, right)
            if change:
                trials += 1
                if not any(check(change)):
                    src.emit('bank-stage-align', [*left_splices, *right_splices])

    return [dict(row, reasons=[
        'Packed assignments establish the bit paths through the original register stages.',
        'The coordinated replacements fit the observed outputs at a validated sampling phase.',
    ]) for row in src.proposals.values()]
