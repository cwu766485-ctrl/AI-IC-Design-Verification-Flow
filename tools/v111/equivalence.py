"""Prove same-site RTL substitutions over the full typed input domain."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import product
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from pyslang import ConstantValue, LiteralBase, SVInt, analysis, ast

from tools.v14r2.isolation import read
from tools.v14r5.brief import bind
from tools.v14r5.packet import packet
from tools.v161.repair import apply_answer
from tools.v19.source import Source

MAX_CASES = 4096
MAX_WIDTH = 256
MAX_NODES = 160
RELATIONS = {'LessThan', 'LessThanEqual', 'GreaterThan', 'GreaterThanEqual'}
BITWISE = {'BinaryAnd', 'BinaryOr', 'BinaryXor', 'BinaryXnor'}
BINARY = RELATIONS | BITWISE | {
    'Add', 'Subtract', 'Multiply', 'Divide', 'Mod', 'Equality', 'Inequality',
    'CaseEquality', 'CaseInequality', 'LogicalAnd', 'LogicalOr',
    'LogicalShiftLeft', 'LogicalShiftRight', 'ArithmeticShiftLeft', 'ArithmeticShiftRight',
}
UNARY = {'Plus', 'Minus', 'BitwiseNot', 'BitwiseAnd', 'BitwiseOr', 'BitwiseXor',
         'BitwiseNand', 'BitwiseNor', 'BitwiseXnor', 'LogicalNot'}
LITERALS = (ast.IntegerLiteral, ast.UnbasedUnsizedIntegerLiteral)
VALUES = (ast.NetSymbol, ast.VariableSymbol)


class _Unsupported(Exception):
    """A fixed reason code with no source data."""


@dataclass
class _Site:
    footprint: tuple
    scope: ast.InstanceBodySymbol
    expr: ast.Expression
    owners: tuple
    guard: bool


def _type(typ):
    if typ.isSimpleBitVector and 0 < typ.bitWidth <= MAX_WIDTH:
        return typ.bitWidth, typ.isSigned, typ.isFourState
    raise _Unsupported('UNSUPPORTED_TYPE')


def _value(expr, scope):
    if isinstance(expr, ast.NamedValueExpression):
        symbol = expr.symbol
        if isinstance(symbol, VALUES) and symbol.parentScope == scope:
            return symbol
    raise _Unsupported('UNSUPPORTED_BINDING')


def _read_set(expr, scope):
    leaves = {}
    count = 0

    def visit(node):
        nonlocal count
        count += 1
        if count > MAX_NODES:
            raise _Unsupported('EXPRESSION_BUDGET')
        _type(node.type)
        if isinstance(node, ast.NamedValueExpression):
            symbol = node.symbol
            if not (isinstance(symbol, ast.ParameterSymbol) and symbol.isLocalParam
                    and symbol.parentScope == scope):
                symbol = _value(node, scope)
                leaves[symbol.hierarchicalPath] = symbol
        elif isinstance(node, ast.BinaryExpression) and node.op.name in BINARY:
            visit(node.left)
            visit(node.right)
        elif isinstance(node, ast.UnaryExpression) and node.op.name in UNARY:
            visit(node.operand)
        elif isinstance(node, ast.ConversionExpression):
            visit(node.operand)
        elif isinstance(node, ast.ConditionalExpression) and len(node.conditions) == 1 and (
                node.conditions[0].pattern is None):
            visit(node.conditions[0].expr)
            visit(node.left)
            visit(node.right)
        elif not isinstance(node, LITERALS):
            raise _Unsupported('UNSUPPORTED_EXPRESSION')

    visit(expr)
    return leaves


def _source_syntax(expr):
    while isinstance(expr, ast.ConversionExpression) and expr.isImplicit:
        expr = expr.operand
    return expr.syntax or expr


def _lhs(expr, scope):
    if not isinstance(expr, ast.AssignmentExpression) or expr.isCompound or (
            expr.isLValueArg or expr.timingControl is not None):
        raise _Unsupported('UNSUPPORTED_ASSIGNMENT')
    return _value(expr.left, scope)


def _guard_targets(stmt, scope):
    targets = set()

    def visit(node):
        if isinstance(node, ast.AssignmentExpression):
            targets.add(_lhs(node, scope))
        if isinstance(node, (ast.CallExpression, ast.ProceduralAssignStatement,
                             ast.ProceduralDeassignStatement)) or (
                isinstance(node, ast.UnaryExpression) and node.op.name not in UNARY):
            raise _Unsupported('SIDE_EFFECT')

    if stmt.ifTrue is not None:
        stmt.ifTrue.visit(visit)
    if stmt.ifFalse is not None:
        stmt.ifFalse.visit(visit)
    return tuple(targets)


def _drivers(manager, symbols):
    for symbol in symbols:
        rows = manager.getDrivers(symbol)
        if len(rows) > 1:
            raise _Unsupported('MULTIPLE_DRIVERS')
        if rows and rows[0].flags & analysis.DriverFlags.FromSideEffect:
            raise _Unsupported('SIDE_EFFECT')


def _sites(folder, case, edits, *, typed):
    driver, comp, dut = bind(folder, case)
    scope = dut.body
    if any(not parameter.isLocalParam for parameter in scope.parameters):
        raise _Unsupported('PARAMETERIZED_CONTEXT')
    matches = []

    def instances(node):
        if isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(node, ast.InstanceSymbol) and node.definition == dut.definition:
            matches.append(node.hierarchicalPath)

    comp.getRoot().visit(instances)
    if set(matches) != {dut.hierarchicalPath}:
        raise _Unsupported('MULTIPLE_INSTANCES')

    source = Source(folder, case, driver)
    possible = defaultdict(list)
    buffers = Counter(
        path.resolve()
        for buffer in source.manager.getAllBuffers()
        if (path := source.manager.getFullPath(buffer)).is_absolute()
    )

    def add(expr, guard, owners, kind):
        span = source.span(_source_syntax(expr))
        if not span:
            return
        path, line, start, end, _ = span
        if (path.name, line) not in edits or buffers[path] != 1:
            return
        content = source.files[path]
        left = content.rfind(b'\n', 0, start) + 1
        right = content.find(b'\n', end)
        if right < 0:
            right = len(content)
        prefix, suffix = content[left:start], content[end:right].rstrip(b' \r\t')
        footprint = (kind, prefix, suffix, scope.parentInstance.hierarchicalPath)
        possible[path.name, line].append(_Site(footprint, scope, expr, owners, guard))

    for member in scope:
        if isinstance(member, ast.ContinuousAssignSymbol):
            a = member.assignment
            if (member.delay is None and isinstance(a, ast.AssignmentExpression)
                    and isinstance(a.left, ast.NamedValueExpression)
                    and a.left.symbol.parentScope == scope):
                add(a.right, False, (a.left.symbol,), 'continuous')
        if not isinstance(member, ast.ProceduralBlockSymbol) or member.procedureKind.name in (
                'Initial', 'Final'):
            continue

        def statements(node):
            if isinstance(node, ast.ConditionalStatement) and (
                    len(node.conditions) == 1 and node.conditions[0].pattern is None
                    and node.check.name == 'None_'):
                add(node.conditions[0].expr, True, (node,), member.procedureKind.name)
            if isinstance(node, ast.ExpressionStatement) and isinstance(
                    node.expr, ast.AssignmentExpression):
                a = node.expr
                if (not a.isCompound and not a.isLValueArg and a.timingControl is None
                        and isinstance(a.left, ast.NamedValueExpression)
                        and a.left.symbol.parentScope == scope):
                    add(a.right, False, (a.left.symbol,), member.procedureKind.name)

        member.body.visit(statements)

    result = {}
    for key in edits:
        # Ignore unchanged same-line neighbors. A protected footprint must also
        # match the original after replacing only the candidate expression span.
        rows = possible[key]
        if not typed:
            result[key] = {r.footprint for r in rows}
            continue
        rows = [r for r in rows if r.footprint in edits[key]]
        if len(rows) != 1:
            raise _Unsupported('UNBOUND_SITE')
        result[key], = rows
    return comp, result


def _candidate(folder, case, original, row):
    with TemporaryDirectory() as tmp:
        target = Path(tmp) / 'fixture'
        shutil.copytree(folder, target)
        actual = apply_answer(target, dict(root_cause='Local equivalence proof', edits=row['edits']))
        if actual != row['tree']:
            raise _Unsupported('TREE_MISMATCH')
        comp, sites = _sites(target, case, original, typed=True)
        manager = analysis.AnalysisManager()
        manager.analyze(comp)
        checked = {}
        for loc, site in sites.items():
            reads = _read_set(site.expr, site.scope)
            owners = _guard_targets(site.owners[0], site.scope) if site.guard else site.owners
            _drivers(manager, (*reads.values(), *owners))
            checked[loc] = _Program(comp, site, reads, owners)
        return checked


class _Program:
    def __init__(self, comp, site, reads, targets):
        self.comp = comp
        self.site = site
        self.reads = dict(sorted(reads.items()))
        self.inputs = tuple((key, _type(symbol.type)) for key, symbol in self.reads.items())
        # The guard input's own vector width is irrelevant after procedural truth
        # conversion. An assignment keeps its exact contextual type.
        output = None if site.guard else _type(site.expr.type)
        owners = tuple(sorted((symbol.hierarchicalPath, _type(symbol.type)) for symbol in targets))
        self.binding = site.footprint, self.inputs, owners, output

    def value(self, values, bit=None):
        ctx = ast.EvalContext(self.site.scope)
        ctx.pushEmptyFrame()
        for symbol, val in zip(self.reads.values(), values, strict=True):
            ctx.createLocal(symbol, val)
        result = self.site.expr.eval(ctx)
        if not isinstance(result.value, SVInt):
            raise _Unsupported('EVALUATION_FAILED')
        if self.site.guard:
            return bool(result.value.reductionOr())
        value = result.value
        if bit is not None:
            value = value.slice(bit, bit)
        return value.toString(LiteralBase.Binary, False)


def _constant(width, signed, digits):
    if isinstance(digits, int):
        digits = format(digits, "b")
    integer = SVInt(f"{width}'b{digits}")
    integer.setSigned(signed)
    return ConstantValue(integer)


def _cases(spec):
    width, signed, four_state = spec
    if four_state:
        return tuple(_constant(width, signed, ''.join(bits)) for bits in product('01xz', repeat=width))
    return tuple(_constant(width, signed, num) for num in range(1 << width))


def _full(programs):
    specs = tuple(shape for _, shape in programs[0].inputs)
    bits = sum(width * (1 + four_state) for width, _, four_state in specs)
    if bits > MAX_CASES.bit_length() - 1:
        return
    cases = 0
    for values in product(*map(_cases, specs)):
        cases += 1
        expected = programs[0].value(values)
        if any(program.value(values) != expected for program in programs[1:]):
            return False, cases
    return True, cases


def _wide_relation(program):
    """Return the two monotone integer-domain segments of a pure relational guard."""
    if not program.site.guard or len(program.inputs) != 1:
        return
    expr = program.site.expr
    if not isinstance(expr, ast.BinaryExpression) or expr.op.name not in RELATIONS:
        return
    left, right = expr.left, expr.right
    if _type(left.type)[:2] != _type(right.type)[:2]:
        return

    def direct(operand):
        # Width-preserving and widening casts make the known integer value
        # nondecreasing within each original sign-bit segment. No original
        # unknown bit can be dropped or flattened.
        while isinstance(operand, ast.ConversionExpression):
            old, new = _type(operand.operand.type), _type(operand.type)
            if old[0] > new[0] or (old[2] and not new[2]):
                return False
            operand = operand.operand
        return isinstance(operand, ast.NamedValueExpression) and operand.symbol in program.reads.values()

    if direct(right):
        left, right = right, left
    if not direct(left) or _read_set(right, program.site.scope):
        return
    constant = right.eval(ast.EvalContext(program.site.scope))
    if not isinstance(constant.value, SVInt) or constant.hasUnknown():
        return

    _, (width, signed, _) = program.inputs[0]
    midpoint = 1 << (width - 1)
    segments = []
    evaluations = 0

    def taken(num):
        nonlocal evaluations
        evaluations += 1
        return program.value((_constant(width, signed, num),))

    for first, stop in ((0, midpoint), (midpoint, 2 * midpoint)):
        low, high = first, stop - 1
        initial, final = taken(low), taken(high)
        if initial == final:
            segments.append((initial, stop))
            continue
        while high - low > 1:
            mid = (low + high) // 2
            if taken(mid) == initial:
                low = mid
            else:
                high = mid
        segments.append((initial, high))
    # Every X/Z in the input survives the conversion and relational evaluation
    # returns X, so the procedural guard never takes the true branch there.
    return tuple(segments), evaluations


def _pointwise(programs):
    """Cover independent per-bit four-state operators without a vector explosion."""
    if programs[0].site.guard:
        return
    width, _, _ = _type(programs[0].site.expr.type)
    specs = tuple(shape for _, shape in programs[0].inputs)

    if any(shape[0] != width for shape in specs):
        return
    # In each candidate scope, constant subtrees may contain arbitrary supported
    # constant arithmetic. A subtree that reads a signal must be pointwise.
    for program in programs:
        if not _separable(program, width):
            return
    cases = width * (1 << sum(1 + four_state for _, _, four_state in specs))
    if cases > MAX_CASES:
        return
    checked = 0
    for bit in range(width):
        for values in product(*('01xz' if four_state else '01' for _, _, four_state in specs)):
            vals = tuple(_constant(width, signed, '0' * (width-bit-1) + v + '0' * bit)
                         for (_, signed, _), v in zip(specs, values, strict=True))
            checked += 1
            expected = programs[0].value(vals, bit)
            if any(p.value(vals, bit) != expected for p in programs[1:]):
                return False, checked
    return True, checked


def _separable(program, width):
    def check(node):
        if not _read_set(node, program.site.scope):
            return True
        if _type(node.type)[0] != width:
            return False
        if isinstance(node, ast.NamedValueExpression):
            return True
        if isinstance(node, ast.ConversionExpression):
            return check(node.operand)
        if isinstance(node, ast.UnaryExpression) and node.op.name == 'BitwiseNot':
            return check(node.operand)
        if isinstance(node, ast.BinaryExpression) and node.op.name in BITWISE:
            return check(node.left) and check(node.right)
        return False

    return check(program.site.expr)


def _compare(programs):
    if any(p.binding != programs[0].binding for p in programs[1:]):
        raise _Unsupported('CONTEXT_MISMATCH')
    wide = [_wide_relation(p) for p in programs]
    if all(wide):
        equal = all(row[0] == wide[0][0] for row in wide[1:])
        return equal, 'RELATIONAL_CUTPOINTS', sum(row[1] for row in wide)
    result = _full(programs)
    if result is not None:
        return result[0], 'COMPLETE_FOUR_STATE_DOMAIN', result[1]
    result = _pointwise(programs)
    if result is not None:
        return result[0], 'COMPLETE_POINTWISE_DOMAIN', result[1]
    raise _Unsupported('DOMAIN_BUDGET')


def _edit_sites(candidates, case):
    common = None
    for row in candidates:
        edits = row['edits']
        if row['status'] != 'PASS' or not isinstance(edits, list) or not 1 <= len(edits) <= 8:
            raise _Unsupported('INVALID_CANDIDATES')
        keys = set()
        for edit in edits:
            if (edit['file'] not in case['files'] or type(edit['line']) is not int
                    or edit['after'].splitlines() != [edit['after']]):
                raise _Unsupported('UNSUPPORTED_EDIT')
            keys.add((edit['file'], edit['line']))
        if len(keys) != len(edits) or (common is not None and keys != common):
            raise _Unsupported('UNALIGNED_EDITS')
        common = keys
    return sorted(common)


def certify(folder: Path, candidates: list[dict]) -> dict:
    """Certify all tied candidates or fail closed without disclosing source data."""
    evidence = dict(version=1, candidates=len(candidates))
    if not 2 <= len(candidates) <= 24:
        return dict(status='UNKNOWN', reason='INVALID_CANDIDATES', **evidence)
    try:
        seal = packet(folder)
        with TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / 'public'
            shutil.copytree(folder, snapshot)
            if packet(snapshot) != seal:
                raise _Unsupported('PACKET_DRIFT')
            case = read(snapshot / 'case.json')
            edits = _edit_sites(candidates, case)
            _, original = _sites(snapshot, case, edits, typed=False)
            bound = [_candidate(snapshot, case, original, row) for row in candidates]
            checks = [_compare([candidate[loc] for candidate in bound]) for loc in edits]
        if packet(folder) != seal:
            raise _Unsupported('PACKET_DRIFT')
        evidence.update(sites=len(edits), proofs=[
            dict(method=method, evaluations=cases, equivalent=equal)
            for equal, method, cases in checks])
        status = 'PROVED' if all(check[0] for check in checks) else 'DISTINCT'
        return dict(status=status, reason='COMPARED_LOCAL_SEMANTICS', **evidence)
    except _Unsupported as exc:
        return dict(status='UNKNOWN', reason=str(exc), **evidence)
    except (ValueError, AttributeError, TypeError, IndexError, KeyError, OverflowError,
            OSError, RuntimeError):
        return dict(status='UNKNOWN', reason='BINDING_FAILED', **evidence)
