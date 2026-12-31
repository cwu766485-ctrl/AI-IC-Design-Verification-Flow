"""Structural alternatives built from sibling writes, data widths and existing predicates."""
from collections import defaultdict
from itertools import combinations, islice

from pyslang import ast

from tools.v14r5.brief import bind
from tools.v18.generate import unwrap
from tools.v19.search import weave
from tools.v19.source import Source, LIMIT, identity
from tools.v110.capture import _condition, _const, _effectful, _local, _names
from tools.v110.replica.updates import clocked, drivers, edges
from tools.v110.state import occurrences, ref


def _usable(s):
    return s.type.isSimpleBitVector and not s.type.isSigned and 0 < s.type.bitWidth <= 128


def _event(src, branch):
    if not isinstance(branch, ast.ConditionalStatement):
        return
    node = _condition(branch)
    if node is None or _effectful(node):
        return
    text = src.text(node)
    if text and len(text) <= 120:
        return node, text


def _insert(stmt, text, src):
    if isinstance(stmt, ast.BlockStatement) and stmt.syntax:
        token = stmt.syntax.getFirstToken()
        if token.rawText == 'begin' and not getattr(stmt.syntax, 'beginName', None):
            return token, 'begin ' + text
    if isinstance(stmt, ast.ExpressionStatement) and src.text(stmt):
        return stmt, f'begin {text} {src.text(stmt)} end'


def _couple(src, body, proc):
    """Move dependent updates together or decouple two mutually exclusive transfers."""
    for block in occurrences(proc, ast.StatementList):
        for left, right in zip(block.list, block.list[1:]):
            a, b = _event(src, left), _event(src, right)
            if not a or not b or a[1] == b[1]:
                continue
            x, y = list(drivers(left.ifTrue, body)), list(drivers(right.ifTrue, body))
            if not x or not y:
                continue
            written = {s for s, _ in x}
            read = {n.symbol for _, w in y for n in _names(w.right)}
            if left.ifFalse is None and right.ifFalse is None:
                if written & read:
                    src.emit('transfer-qualify', [(b[0], f'({a[1]}) && ({b[1]})')])
                    src.emit('transfer-synchronize', [(b[0], a[1])])
                # A stage may need the accepted data itself on a simultaneous bypass.
                for symbol, write in x:
                    data = src.text(write.right)
                    if not data or _effectful(write.right) or len(data) > 128:
                        continue
                    uses = [r for _, w in y for r in _names(w.right) if r.symbol == symbol]
                    if uses and all(src.text(r) == symbol.name for r in uses):
                        mux = f'(({a[1]}) ? ({data}) : {symbol.name})'
                        src.emit('transfer-forward', [(r, mux) for r in uses])
                if written & {s for s, _ in y}:
                    src.emit('transfer-serialize', [(a[0], f'({a[1]}) && !({b[1]})')])
                    src.emit('transfer-serialize', [(b[0], f'({b[1]}) && !({a[1]})')])
    for _, stmt in edges(proc):
        nested = stmt.ifFalse
        if not isinstance(nested, ast.ConditionalStatement) or not stmt.syntax:
            continue
        a, b = _event(src, stmt), _event(src, nested)
        if not a or not b:
            continue
        x = {s for s, _ in drivers(stmt.ifTrue, body)}
        y = {s for s, _ in drivers(nested.ifTrue, body)}
        if not x or not y:
            continue
        if x & y:
            src.emit('transfer-reprioritize', [(a[0], f'({a[1]}) && !({b[1]})')])
        elif nested.ifFalse is None:
            # Preserve the enclosing else scope and split the internal priority chain.
            token = getattr(getattr(stmt.syntax, 'elseClause', None), 'elseKeyword', None)
            begin = stmt.syntax.getFirstToken()
            end = nested.syntax.getLastToken() if nested.syntax else None
            if token and begin.rawText == 'if' and end and end.rawText in ('end', ';'):
                src.emit('transfer-independent', [(begin, 'begin if'), (token, ' '),
                                                  (end, end.rawText + ' end')])


def _events(src, body, proc):
    """Link pulse retirement and counter progress to a neighboring transaction."""
    writers = defaultdict(list)
    for symbol, write in drivers(proc, body):
        if _usable(symbol):
            writers[symbol].append(write)
    for symbol, writes in writers.items():
        if symbol.type.bitWidth == 1:
            levels = {_const(w.right) for w in writes}
            if 0 not in levels or 1 not in levels:
                continue
            # An explicit default before dispatch remains lower priority than the arm.
            for level in (0, 1):
                change = _insert(proc, f"{symbol.name} <= 1'b{level};", src)
                if change:
                    src.emit('transfer-default', [change])
        for w in writes:
            op = unwrap(w.right)
            if (not isinstance(op, ast.BinaryExpression) or op.op.name not in ('Add', 'Subtract')
                    or not ref(op.left) or ref(op.left) != symbol or _const(op.right) != 1):
                continue
            operand = src.text(op)
            if not operand:
                continue
            up = op.op.name == 'Add'
            terminal = ('&' if up else '~|') + symbol.name
            src.emit('transfer-saturate', [(op, f'(({terminal}) ? {symbol.name} : ({operand}))')])
            for cond, branch in islice(edges(proc), 24):
                if branch.ifFalse is None or _effectful(cond):
                    continue
                if not any(z is w or z.sourceRange == w.sourceRange for _, z in drivers(branch.ifFalse, body)):
                    continue
                on_true = list(drivers(branch.ifTrue, body))
                if not on_true or any(t == symbol for t, _ in on_true):
                    continue
                change = _insert(branch.ifTrue, f'{symbol.name} <= {operand};', src)
                if change:
                    src.emit('transfer-progress', [change])


def _data(src, body, proc):
    """Recover lost bus lanes, endian ordering and positive/negative extension."""
    for target, write in drivers(proc, body):
        if not _usable(target):
            continue
        rhs = unwrap(write.right)
        if _effectful(rhs):
            continue
        width = target.type.bitWidth
        raw = src.text(rhs)
        if not raw or len(raw) > 160:
            continue
        if isinstance(rhs, (ast.ElementSelectExpression, ast.RangeSelectExpression)):
            signal = ref(rhs.value)
            if signal and _usable(signal) and signal.type.bitWidth == width:
                src.emit('transfer-whole', [(rhs, signal.name)])
        if isinstance(rhs, ast.BinaryExpression) and rhs.op.name in ('BinaryOr', 'BinaryAnd', 'BinaryXor'):
            for side in (rhs.left, rhs.right):
                text = src.text(side)
                if text and side.type.bitWidth == width:
                    src.emit('transfer-unmask', [(rhs, text)])
        signal = ref(rhs)
        if not signal or not _usable(signal) or not _local(body, signal):
            continue
        bits = signal.type.bitWidth
        if bits > width and signal.type.fixedRange.right == 0:
            src.emit('transfer-high', [(rhs, f'{raw}[{bits-1}:{bits-width}]')])
        if bits < width and bits > 1:
            src.emit('transfer-sign', [(rhs, f'$signed({raw})')])
        if width == bits and bits >= 4 and bits % 2 == 0 and signal.type.fixedRange.right == 0:
            for unit in dict.fromkeys([bits//2, 8, 4]):
                if bits % unit or not 2 <= bits//unit <= 16:
                    continue
                parts = [f'{raw}[{i+unit-1}:{i}]' for i in range(0, bits, unit)]
                src.emit('transfer-endian', [(rhs, '{'+', '.join(parts)+'}')])


def _bundle(src, body, proc):
    """Reassemble multi-field updates using repeated typed writes in one clock domain."""
    for block in occurrences(proc, ast.StatementList):
        rows = []
        for stmt in block.list:
            if isinstance(stmt, ast.ExpressionStatement):
                rows.extend(drivers(stmt, body))
        for (a, left), (b, right) in islice(combinations(rows, 2), 48):
            if a == b or not _usable(a) or not _usable(b) or a.type.bitWidth != b.type.bitWidth:
                continue
            u, v = src.text(left.right), src.text(right.right)
            if not u or not v or u == v or _effectful(left.right) or _effectful(right.right):
                continue
            src.emit('transfer-paired-rhs', [(left.right, v), (right.right, u)])
            # A pair of writes to the same constant is not evidence of a routing error.
            if ref(left.right) and ref(right.right):
                src.emit('transfer-common-source', [(left.right, v)])
                src.emit('transfer-common-source', [(right.right, u)])


def proposals(folder, case, trace):
    if trace['values'] == case['expected']:
        return []
    driver, comp, dut = bind(folder.resolve(), case)
    instances = []

    def collect(item):
        if isinstance(item, ast.GenerateBlockSymbol) and item.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(item, ast.InstanceSymbol) and item.isModule:
            if len(instances) == 24:
                return ast.VisitAction.Skip
            instances.append(item)

    dut.visit(collect)
    queues = []
    for inst in instances:
        body = inst.body
        processes = list(islice(clocked(body), 48))
        for generator in (_couple, _events, _data, _bundle):
            src = Source(folder, case, driver)
            for proc in processes:
                generator(src, body, proc)
                if len(src.proposals) >= LIMIT:
                    break
            if src.proposals:
                queues.append(src.proposals.values())
    rows = {}
    for row in weave(queues):
        rows.setdefault(identity(row['edits']), row)
        if len(rows) == LIMIT:
            break
    return list(rows.values())
