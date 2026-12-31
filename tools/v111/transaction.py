"""Elaborated, single-clock transaction paths and bounded trace witnesses."""
from collections import defaultdict
from dataclasses import dataclass
import operator

from pyslang import ConstantValue, SVInt, ast

from tools.v110.capture import (
    VALUED, _assignment, _body, _condition, _const, _effectful, _local,
    _names, _net, _predicate, _processes,
)
from tools.v18.generate import unwrap
from tools.v19.gates import observed_outputs

MAX_SITES = 512
MAX_SAMPLES = 128


@dataclass(frozen=True)
class Test:
    expr: ast.Expression
    positive: bool = True
    labels: tuple = ()
    owner: object = None
    label_node: ast.Expression | None = None

    def key(self, src):
        if self.labels:
            return ('case', _net(self.expr), self.labels, self.positive)
        return ('if', src.text(self.expr), self.positive)


@dataclass(frozen=True)
class Write:
    target: ast.Symbol
    expr: ast.Expression
    process: object
    sequential: bool
    path: tuple


def paths(src, dut, clocked, combinational):
    """Record exclusive paths and explicitly reject unmodeled writes later."""
    found = []
    steps = 0

    def walk(stmt, proc, is_clocked, path):
        nonlocal steps
        if stmt is None:
            return
        steps += 1
        if steps > MAX_SITES or len(path) > 12:
            return
        stmt = _body(stmt)
        if isinstance(stmt, ast.StatementList):
            for child in stmt.list:
                walk(child, proc, is_clocked, path)
        elif isinstance(stmt, ast.ConditionalStatement):
            cond = _condition(stmt)
            if cond is None or not _predicate(src, dut.body, cond):
                return
            walk(stmt.ifTrue, proc, is_clocked, (*path, Test(cond, owner=stmt)))
            walk(stmt.ifFalse, proc, is_clocked, (*path, Test(cond, False, owner=stmt)))
        elif isinstance(stmt, ast.CaseStatement) and stmt.condition.name == 'Normal':
            if not _predicate(src, dut.body, stmt.expr):
                return
            labels = [tuple(_const(x) for x in item.expressions) for item in stmt.items]
            flat = tuple(x for group in labels for x in group)
            if None in flat or len(set(flat)) != len(flat):
                return
            for item, group in zip(stmt.items, labels, strict=True):
                walk(item.stmt, proc, is_clocked, (*path, Test(stmt.expr, labels=group, label_node=item.expressions[0])))
            walk(stmt.defaultCase, proc, is_clocked, (*path, Test(stmt.expr, False, flat)))
        else:
            write = _assignment(stmt)
            target = _net(write.left) if write is not None else None
            if (isinstance(target, VALUED) and _local(dut.body, target)
                    and target.type.isIntegral and write.isNonBlocking == is_clocked
                    and not _effectful(write.right)):
                found.append(Write(target, write.right, proc, is_clocked, path))

    for proc in (*clocked, *combinational):
        if proc.parentScope != ast.Scope(dut.body):
            continue
        stmt = proc.body.stmt if isinstance(proc.body, ast.TimedStatement) else proc.body
        walk(stmt, proc, proc in clocked, ())
    for member in dut.body:
        if isinstance(member, ast.ContinuousAssignSymbol):
            expr = member.assignment
            target = _net(expr.left)
            if (isinstance(target, VALUED) and _local(dut.body, target)
                    and target.type.isIntegral and expr.timingControl is None
                    and not _effectful(expr.right)):
                found.append(Write(target, expr.right, member, False, ()))
        elif isinstance(member, ast.NetSymbol) and member.initializer is not None:
            if member.type.isIntegral and _local(dut.body, member) and not _effectful(member.initializer):
                found.append(Write(member, member.initializer, member, False, ()))
    return found if steps <= MAX_SITES and len(found) <= MAX_SITES else []


def assignment_counts(body):
    """Count potential overlapping drivers, including writes through selects."""
    counts = defaultdict(int)

    def visit(node):
        if isinstance(node, ast.InstanceSymbol) or (
            isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated
        ):
            return ast.VisitAction.Skip
        if isinstance(node, ast.AssignmentExpression):
            for ref in _names(node.left):
                if isinstance(ref.symbol, VALUED):
                    counts[ref.symbol] += 1
        if isinstance(node, (ast.VariableSymbol, ast.NetSymbol)) and node.initializer is not None:
            counts[node] += 1

    body.visit(visit)
    return counts


def conjuncts(test):
    """Flatten positive conjunctions only, never split a negated group or a case."""
    expr = unwrap(test.expr)
    if (test.positive and not test.labels and isinstance(expr, ast.BinaryExpression)
            and expr.op.name == 'LogicalAnd'):
        yield from conjuncts(Test(expr.left, owner=test.owner))
        yield from conjuncts(Test(expr.right, owner=test.owner))
    else:
        yield test


def arm(test):
    """Return a single positive state membership test in a path."""
    if test.labels:
        state = _net(test.expr)
        if test.positive and state is not None and len(test.labels) == 1:
            return state, test.labels[0]
        return
    expr = unwrap(test.expr)
    flag = expr
    level = test.positive
    if isinstance(flag, ast.UnaryExpression) and flag.op.name in ('LogicalNot', 'BitwiseNot'):
        flag = unwrap(flag.operand)
        level = not level
    if isinstance(flag, ast.NamedValueExpression) and isinstance(flag.symbol, VALUED) and flag.type.bitWidth == 1:
        return flag.symbol, int(level)
    if not isinstance(expr, ast.BinaryExpression):
        return
    modes = {('Equality', True), ('CaseEquality', True),
             ('Inequality', False), ('CaseInequality', False)}
    if (expr.op.name, test.positive) in modes:
        for left, right in ((expr.left, expr.right), (expr.right, expr.left)):
            state, value = _net(left), _const(right)
            if isinstance(state, VALUED) and value is not None:
                return state, value


def test_text(src, test):
    if test.labels:
        selector = src.text(test.expr)
        label = src.text(test.label_node) if test.label_node is not None else ''
        if test.positive and len(test.labels) == 1 and selector and label:
            return f'({selector} == {label})'
        return
    expr = src.text(test.expr)
    if expr:
        return expr if test.positive else f'!({expr})'


def bit_gate(expr, inputs):
    """A bounded directional gate assembled only from bound existing signal leaves."""
    expr = unwrap(expr)
    symbol = _net(expr)
    if symbol in inputs and symbol.type.bitWidth == 1:
        return frozenset({(symbol, True)})
    if isinstance(expr, ast.UnaryExpression) and expr.op.name in ('LogicalNot', 'BitwiseNot'):
        symbol = _net(expr.operand)
        if symbol in inputs and symbol.type.bitWidth == 1:
            return frozenset({(symbol, False)})
    if isinstance(expr, ast.BinaryExpression) and expr.op.name == 'LogicalAnd':
        left, right = bit_gate(expr.left, inputs), bit_gate(expr.right, inputs)
        if left and right and all((s, not p) not in right for s, p in left):
            value = left | right
            if len(value) <= 2:
                return value


def mask(symbol):
    return (1 << symbol.type.bitWidth) - 1


_BIN = dict(
    Add=operator.add, Subtract=operator.sub, Multiply=operator.mul,
    BinaryAnd=operator.and_, BinaryOr=operator.or_, BinaryXor=operator.xor,
    Equality=lambda a, b: int(a == b), Inequality=lambda a, b: int(a != b),
    CaseEquality=lambda a, b: int(a == b), CaseInequality=lambda a, b: int(a != b),
    LogicalAnd=lambda a, b: int(bool(a) and bool(b)),
    LogicalOr=lambda a, b: int(bool(a) or bool(b)),
)
_UNARY = dict(LogicalNot=lambda a: int(not a), BitwiseNot=operator.invert)


def _typed_value(expr, read, replacements):
    """Use the elaborated widths and range direction for packed selects and muxes."""
    if _effectful(expr):
        return
    names = list(dict.fromkeys(n.symbol for n in _names(expr) if isinstance(n.symbol, VALUED)))
    if not names or len(names) > 16:
        return
    ctx = ast.EvalContext(names[0])
    ctx.pushEmptyFrame()
    for sym in names:
        if not sym.type.isSimpleBitVector or not 0 < sym.type.bitWidth <= 256:
            return
        sample = read(replacements.get(sym, sym) if replacements else sym)
        if sample is None:
            return
        bits = SVInt(f"{sym.type.bitWidth}'b{sample:b}")
        bits.setSigned(sym.type.isSigned)
        ctx.createLocal(sym, ConstantValue(bits))
    result = expr.eval(ctx).value
    if isinstance(result, SVInt) and not result.hasUnknown:
        return int(result) & mask(expr)


def value(expr, read, replacements=None, depth=0):
    """Evaluate the supported unsigned expression subset over known 2-state samples."""
    if depth > 16 or not expr.type.isIntegral or not 0 < expr.type.bitWidth <= 256:
        return
    fixed = _const(expr)
    if fixed is not None:
        return fixed & mask(expr)
    if expr.type.isSigned:
        return
    if isinstance(expr, ast.ConversionExpression):
        result = value(expr.operand, read, replacements, depth + 1)
    elif isinstance(expr, ast.NamedValueExpression):
        sym = expr.symbol
        result = read(replacements.get(sym, sym) if replacements else sym)
    elif isinstance(expr, ast.BinaryExpression) and expr.op.name in _BIN:
        lhs = value(expr.left, read, replacements, depth + 1)
        rhs = value(expr.right, read, replacements, depth + 1)
        result = _BIN[expr.op.name](lhs, rhs) if lhs is not None and rhs is not None else None
    elif isinstance(expr, ast.UnaryExpression) and expr.op.name in _UNARY:
        arg = value(expr.operand, read, replacements, depth + 1)
        result = _UNARY[expr.op.name](arg) if arg is not None else None
    elif isinstance(expr, (ast.RangeSelectExpression, ast.ElementSelectExpression,
                           ast.ConditionalExpression)):
        return _typed_value(expr, read, replacements)
    elif isinstance(expr, ast.ConcatenationExpression):
        result = 0
        for operand in expr.operands:
            field = value(operand, read, replacements, depth + 1)
            if field is None:
                return
            result = (result << operand.type.bitWidth) | field
    else:
        return
    if result is not None:
        return result & mask(expr)


class Transaction:
    def __init__(self, src, dut, case, trace):
        self.src, self.dut, self.trace = src, dut, trace
        self.writes = defaultdict(list)
        self.inputs = {
            p.internalSymbol for p in dut.body.portList if isinstance(p, ast.PortSymbol)
            and p.direction.name == 'In' and isinstance(p.internalSymbol, VALUED)
            and p.type.isIntegral and 0 < p.type.bitWidth <= 256
            and _local(dut.body, p.internalSymbol)
        }
        self.domain = _processes(dut, self.inputs)
        self.fields = {}
        if not self.domain:
            return
        self.clock, (self.reset, self.async_reset), self.clocked, comb = self.domain
        self.flags = self.inputs - {self.clock[0]} - ({self.reset[0]} if self.reset else set())
        for row in paths(src, dut, self.clocked, comb):
            self.writes[row.target].append(row)
        counts = assignment_counts(dut.body)
        self.writes = {
            target: rows for target, rows in self.writes.items()
            if len(rows) == counts[target] and len({w.process for w in rows}) == 1
        }
        if trace.get('probes') and all(isinstance(p, ast.PortSymbol) for p in dut.body.portList):
            output = observed_outputs(dut, case, trace)
            for p in dut.body.portList:
                if p.name not in output or p.direction.name != 'Out':
                    continue
                signal = p.internalSymbol
                seen = set()
                while signal in self.writes and signal not in seen:
                    seen.add(signal)
                    rows = self.writes[signal]
                    if len(rows) != 1 or rows[0].sequential or rows[0].path:
                        break
                    source = _net(rows[0].expr)
                    if not isinstance(source, VALUED) or source == signal or source in self.fields:
                        break
                    if source.type.bitWidth != signal.type.bitWidth or source in self.inputs:
                        break
                    signal = source
                if signal and signal in self.writes and self.writes[signal][0].sequential:
                    self.fields[signal] = output[p.name]

            # Reconstruct a partially observed register only through an explicit
            # output qualifier. Never fabricate a label for a masked sample.
            for p in dut.body.portList:
                if p.direction.name == 'Out' and p.name in output:
                    self._qualified(p.internalSymbol, output[p.name], output)

    def _qualified(self, port, field, outputs):
        writes = self.writes.get(port, ())
        if len(writes) != 1 or writes[0].sequential or writes[0].path:
            return
        expr = unwrap(writes[0].expr)
        if not isinstance(expr, ast.ConditionalExpression) or len(expr.conditions) != 1:
            return
        gate = _net(expr.conditions[0].expr)
        if not isinstance(gate, VALUED) or gate.name not in outputs:
            return
        width, actual_gate, expected_gate = outputs[gate.name]
        if width != 1 or actual_gate != expected_gate or set(actual_gate) != {0, 1}:
            return
        for branch, literal, active in ((expr.left, expr.right, 1), (expr.right, expr.left, 0)):
            source = _net(branch)
            constant = _const(literal)
            if (not isinstance(source, VALUED) or source not in self.writes or
                    source in self.fields or not self.writes[source][0].sequential or
                    source.type.bitWidth != field[0] or constant is None):
                continue
            raw = [row.get(source.name) for row in self.trace['probes']]
            if len(raw) != len(actual_gate) or None in raw:
                continue
            inactive = constant & mask(source)
            if [x if g == active else inactive for x,g in zip(raw,actual_gate)] != field[1]:
                continue
            if any(x != inactive for x,g in zip(field[2],actual_gate) if g != active):
                continue
            visible = [x if g == active else None for x,g in zip(field[2],actual_gate)]
            self.fields[source] = field[0], raw, visible

    def read(self, row, symbol, *, expected=False):
        if row < 0:
            return
        if symbol in self.fields:
            return self.fields[symbol][2 if expected else 1][row]
        key = 'pins' if symbol in self.inputs else 'probes'
        samples = self.trace.get(key, ())
        return samples[row].get(symbol.name) if row < len(samples) else None

    def eval(self, target, row, phase, *, expected=False, gates=None, swaps=None, held=None, bank=None):
        def read(symbol):
            if bank and row > 0 and symbol in bank:
                return bank[symbol][row - 1]
            return self.read(row - phase if symbol in self.inputs else row - 1, symbol,
                             expected=expected)

        result = read(target)
        for write in self.writes[target]:
            active = True
            for test in write.path:
                event = gates.get(test.owner) if gates else None
                cond = value(test.expr, read)
                if cond is not None and test.labels:
                    cond = cond in test.labels
                if event and cond:
                    terms = [(read(s), p) for s, p in event]
                    cond = None if any(v is None for v, _ in terms) else all(bool(v) == p for v, p in terms)
                if cond is None:
                    return
                if bool(cond) != test.positive:
                    active = False
                    break
            if active:
                change = swaps.get(write) if swaps else None
                shadow = held.get(write, {}) if held else {}
                result = value(write.expr, lambda s: shadow[s][row - 1] if s in shadow else read(s), change)
                if result is None:
                    return
                result &= mask(target)
        return result

    def stage_values(self, symbols, phase, stop):
        """Reconstruct only named adjacent banks missing from the observation cone."""
        known = {}
        for symbol in symbols:
            if symbol not in self.writes or not self.writes[symbol][0].sequential:
                continue
            history = []
            known[symbol] = history
            for i in range(stop):
                sample = self.read(i, symbol)
                if sample is None:
                    sample = self.eval(symbol, i, phase, bank={symbol: history})
                history.append(sample)
        return known

    def fit(self, targets, *, gates=None, swaps=None, stage=()):
        """Demand a validated sampling phase and exact independent field recurrences."""
        if not targets or any(target not in self.fields for target in targets):
            return False
        stop = min(len(self.trace['values']), MAX_SAMPLES)
        if stop < 8:
            return False
        for phase in (0, 1):
            bank = self.stage_values(stage, phase, stop)
            if all(self._fit_target(target, phase, stop, gates, swaps, bank) for target in targets):
                return True
        return False

    def _fit_target(self, target, phase, stop, gates, swaps, bank):
        _, actual, expected = self.fields[target]
        baseline = [self.eval(target, i, phase, bank=bank) for i in range(1, stop)]
        if baseline != actual[1:stop] or sum(y is not None and x != y for x, y in zip(actual[1:stop], expected[1:stop])) < 2:
            return False
        revised = [self.eval(target, i, phase, expected=True, gates=gates, swaps=swaps, bank=bank)
                   for i in range(1, stop)]
        return all(y is None or x == y for x, y in zip(revised, expected[1:stop], strict=True))
