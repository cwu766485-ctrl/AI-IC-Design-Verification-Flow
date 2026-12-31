"""Infer RTL expressions from mandatory branch outcomes, never from example IDs.

The first half of the public trace selects the simplest consistent grammar layer.
The second may reject that layer but cannot promote a more complex one. Every
proposal still needs actual HDL simulation and independent verification.
"""
from collections import defaultdict
from itertools import combinations, islice
import operator

from pyslang import ast

from tools.v14r5.brief import bind
from tools.v19.gates import observed_outputs
from tools.v19.source import Source, LIMIT
from tools.v110.capture import VALUED, _effectful, _local, _names
from tools.v111.transaction import Transaction, mask, value

MAX_ROWS = 192
MAX_TERMS = 20
MAX_SITES = 48
MAX_FORMULAS = 2048


def fit(forms, wanted, original, *, preserved=()):
    """None in wanted means both counterfactual branches produce the right value."""
    n = len(wanted)
    if n < 10 or len(original) != n:
        return []
    mid = n // 2
    blocks = [range(mid), range(mid, n)]
    for block in blocks:
        required = [i for i in block if wanted[i] is not None]
        if (len(required) < 3 or not any(wanted[i] != original[i] for i in required)
                or not (any(wanted[i] == original[i] for i in required)
                        or any(i in preserved for i in block))):
            return []
    if len(set(wanted[:mid]) - {None}) < 2:
        return []
    best, rows = None, []
    for cost, text, vector in islice(forms, MAX_FORMULAS):
        if best is not None and cost > best:
            break
        if len(vector) != n or any(wanted[i] is not None and vector[i] != wanted[i] for i in blocks[0]):
            continue
        best = cost
        if all(wanted[i] is None or vector[i] == wanted[i] for i in blocks[1]):
            rows.append(text)
    # No arbitrary truncation of a large set of observationally indistinguishable rules.
    return list(dict.fromkeys(rows)) if len(rows) <= 8 else []


def grammar(columns, width):
    """Operators on existing local wires only. No literal learned from observations."""
    limit = (1 << width) - 1
    same = [(name, vals) for name, bits, vals in columns if bits == width]
    for name, vals in same:
        yield 1, name, vals
    for name, vals in same:
        yield 2, f'(~{name})', [limit ^ v for v in vals]
        if width > 1:
            for token, op in [('+', operator.add), ('-', operator.sub), ('<<', operator.lshift),
                              ('>>', operator.rshift)]:
                yield 2, f"({name} {token} 1'b1)", [op(v, 1) & limit for v in vals]
    for (a, wa, av), (b, wb, bv) in combinations(columns, 2):
        if wa != wb:
            continue
        ops = []
        if width == wa:
            ops.extend([('&', operator.and_), ('|', operator.or_), ('^', operator.xor)])
            if width > 1:
                ops.extend([('+', operator.add), ('-', operator.sub)])
        if width == 1 and wa > 1:
            ops.extend([('==', operator.eq), ('!=', operator.ne), ('<', operator.lt),
                        ('<=', operator.le), ('>', operator.gt), ('>=', operator.ge)])
        for token, op in ops:
            yield 3, f'({a} {token} {b})', [op(v, w) & limit for v, w in zip(av, bv)]
            if token == '-':
                yield 3, f'({b} - {a})', [(w - v) & limit for v, w in zip(av, bv)]
    if width == 1:
        for (a, av), (b, bv) in combinations(same, 2):
            for op, fn in [('&', operator.and_), ('|', operator.or_)]:
                for x, y in ((1, 0), (0, 1), (1, 1)):
                    expr = f"({'!' * x}{a} {op} {'!' * y}{b})"
                    yield 4, expr, [fn(v ^ x, w ^ y) for v, w in zip(av, bv)]
    else:
        for ctrl, bits, flags in columns:
            if bits != 1:
                continue
            for (a, av), (b, bv) in combinations(same, 2):
                for x, xv, y, yv in ((a, av, b, bv), (b, bv, a, av)):
                    yield 4, f'({ctrl} ? {x} : {y})', [u if t else v for t, u, v in zip(flags, xv, yv)]


def _symbols(dut, tx=None):
    # Declaration order survives alpha-renaming. Never borrow from a sibling module.
    for p in dut.body.portList:
        if isinstance(p, ast.PortSymbol) and p.direction.name == 'In':
            sym = p.internalSymbol
            if isinstance(sym, VALUED) and (tx is None or sym in tx.flags):
                yield sym
    if tx is not None:
        yield from (s for s in tx.writes if tx.writes[s][0].sequential)


def _separate(columns):
    """Reject repeated replay and incomplete evidence, never replace a missing term.

    Even a fresh half is only a public consistency check. Independent tests
    remain mandatory. A transition counts only when both ends are in a half.
    """
    if not columns:
        return []
    rows = list(zip(*(v for _, _, v in columns), strict=True))
    if any(None in row for row in rows):
        return []
    cut = len(rows) // 2
    first, second = rows[:cut], rows[cut:]
    def transitions(block):
        return set(zip(block, block[1:]))
    if first == second or not transitions(second) - transitions(first):
        return []
    return columns


def _columns(dut, readers, tx=None):
    result = []
    for s in _symbols(dut, tx):
        if not _local(dut.body, s) or not s.type.isSimpleBitVector or s.type.isSigned:
            continue
        vs = [read(s) for read in readers]
        head = vs[:len(vs)//2]
        if None not in head and len(set(head)) >= 2 and s.type.bitWidth <= 128:
            result.append((s.name, s.type.bitWidth, vs))
        if len(result) == MAX_TERMS:
            break
    return _separate(result)


def _sequence(tx, target, read, override=None, forced=None):
    """Return last active update under NBA priority, or an implicit hold."""
    result, active = read(target), None
    for write in tx.writes[target]:
        for test in write.path:
            if override is not None and test.owner == override:
                flag = forced
            else:
                flag = value(test.expr, read)
                if flag is None:
                    return None, None
                if test.labels:
                    flag = flag in test.labels
            if bool(flag) != test.positive:
                break
        else:
            result, active = value(write.expr, read), write.expr
    return (None if result is None else result & mask(target)), active


def _reader(tx, i, phase, expected):
    return lambda sym: tx.read(i-phase if sym in tx.inputs else i-1, sym, expected=expected)


def _joint(tx, target, reads, columns, goal):
    """Solve the acceptance event and carried value together from hold constraints."""
    if not tx.reset or target.type.bitWidth <= 1:
        return
    writes = tx.writes[target]
    if len(writes) != 2:
        return
    init, data = writes
    if (len(init.path) != 1 or len(data.path) != 2
            or init.path[0].owner != data.path[0].owner or not init.path[0].positive
            or data.path[0].positive or not data.path[1].positive
            or any(t.labels for t in (*init.path, *data.path))
            or data.path[1].owner.ifFalse is not None):
        return
    guard = data.path[1].expr
    if not tx.src.text(guard) or not tx.src.text(data.expr):
        return
    flags = [value(guard, read) for read in reads]
    clears = [value(init.path[0].expr, read) for read in reads]
    old = [read(target) for read in reads]
    if None in flags or None in clears or None in old:
        return
    if any(on and value(init.expr, read) != y for on, read, y in zip(clears, reads, goal)):
        return
    active = [i for i, y in enumerate(goal) if not clears[i] and y != old[i]]
    mid = len(goal)//2
    if (sum(i < mid for i in active) < 3 or sum(i >= mid for i in active) < 3
            or len({goal[i] for i in active if i < mid}) < 2):
        return
    # Fit payload on mandatory writes. A half-trace mismatch cannot be repaired
    # by selecting a more complex expression on the validation half.
    layer = None
    for cost, text, vals in islice(grammar(columns, target.type.bitWidth), MAX_FORMULAS):
        if layer is not None and cost > layer:
            break
        if any(vals[i] != goal[i] for i in active if i < mid):
            continue
        layer = cost
        if text == tx.src.text(data.expr) or any(vals[i] != goal[i] for i in active):
            continue
        need = [None if clear or prev == v else int(y == v)
                for clear, prev, v, y in zip(clears, old, vals, goal)]
        for event in fit(grammar(columns, 1), need, [int(bool(x)) for x in flags]):
            if event != tx.src.text(guard):
                yield [(guard, event), (data.expr, text)]


def _changes(tx, target, stop, phase):
    width, actual, expected = tx.fields[target]
    if width > 128 or None in expected[:stop] or actual[:stop] == expected[:stop]:
        return
    writes = tx.writes[target]
    if len(writes) > 16:
        return
    for i in range(1, stop):
        if _sequence(tx, target, _reader(tx, i, phase, False))[0] != actual[i]:
            return
    reads = [_reader(tx, i, phase, True) for i in range(1, stop)]
    columns = _columns(tx.dut, reads, tx)
    transitions = [_sequence(tx, target, read) for read in reads]
    goal = expected[1:stop]
    for items in islice(_joint(tx, target, reads, columns, goal), 8):
        tx.src.emit('infer-event-data', items)
    tests = {t.owner: t.expr for w in writes for t in w.path if not t.labels and t.owner is not None}
    for owner, expr in tests.items():
        if not tx.src.text(expr) or _effectful(expr):
            continue
        wanted, original = [], []
        for read, y in zip(reads, goal):
            options = [_sequence(tx, target, read, owner, bit)[0] for bit in (0, 1)]
            flag = value(expr, read)
            if flag is None or None in options or y not in options:
                break
            wanted.append(None if options[0] == options[1] else options.index(y))
            original.append(int(bool(flag)))
        else:
            for text in fit(grammar(columns, 1), wanted, original):
                yield 'infer-guard', expr, text
    for write in writes:
        expr = write.expr
        if not tx.src.text(expr) or any(isinstance(x.symbol, ast.ParameterSymbol) for x in _names(expr)):
            continue
        # Inactive updates are don't-cares only if the other writes already fit.
        if any(active is not expr and v != y for (v, active), y in zip(transitions, goal)):
            continue
        wanted = [y if active is expr else None for (_, active), y in zip(transitions, goal)]
        original = [v for v, _ in transitions]
        # Inactive writes with a known unchanged successor provide negative
        # controls even when an incorrect datapath corrupts every active write.
        preserved = {i for i, (_, active) in enumerate(transitions)
                     if active is not expr and actual[i+1] == goal[i]}
        for text in fit(grammar(columns, width), wanted, original, preserved=preserved):
            yield 'infer-write', expr, text


def _continuous(src, dut, case, trace, stop):
    fields = observed_outputs(dut, case, trace)
    reads = [lambda sym, row=p: row.get(sym.name) for p in trace['pins'][:stop]]
    columns = _columns(dut, reads)
    for m in dut.body:
        if not isinstance(m, ast.ContinuousAssignSymbol):
            continue
        a = m.assignment
        if not isinstance(a, ast.AssignmentExpression) or not isinstance(a.left, ast.NamedValueExpression):
            continue
        s = a.left.symbol
        if s.name not in fields or not src.text(a.right) or _effectful(a.right):
            continue
        width, actual, expected = fields[s.name]
        if width > 128 or actual[:stop] == expected[:stop]:
            continue
        if [value(a.right, read) for read in reads] != actual[:stop]:
            continue
        for text in fit(grammar(columns, width), expected[:stop], actual[:stop]):
            yield 'infer-comb', a.right, text


def proposals(folder, case, trace):
    stop = min(len(trace['values']), MAX_ROWS)
    if stop < 10 or not trace.get('pins') or trace['values'] == case['expected']:
        return []
    driver, compilation, dut = bind(folder.resolve(), case)
    src = Source(folder, case, driver)
    tx = Transaction(src, dut, case, trace)
    groups = [_continuous(src, dut, case, trace, stop)]
    if tx.domain:
        for target in islice(tx.fields, 12):
            groups.extend(_changes(tx, target, stop, phase) for phase in (0, 1))
    updates = defaultdict(dict)
    for changes in groups:
        for kind, node, text in changes:
            span = src.span(node)
            if span and text != span[-1]:
                updates[span[:4]][text] = (kind, node, text)
            if len(updates) >= MAX_SITES:
                break
    singles = []
    for replacements in updates.values():
        for kind, node, text in replacements.values():
            src.emit(kind, [(node, text)])
        if len(replacements) == 1:
            _, node, text = next(iter(replacements.values()))
            singles.append((node, text))
    if 1 < len(singles) <= 8:
        src.emit('infer-transaction', singles)
    for pair in islice(combinations(singles, 2), 32):
        src.emit('infer-transaction', pair)
    return list(src.proposals.values())[:LIMIT]
