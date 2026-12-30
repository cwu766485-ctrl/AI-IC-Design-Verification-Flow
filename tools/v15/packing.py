"""Prove direct wiring from a sampled mismatch to elaborated DUT output bits.

This identifies connections only. Neither a clock edge nor a fault site follows
from a wire expression. No match is safer than treating a checker accumulator
or dynamic index as if it were a DUT output.
"""
from collections import defaultdict

from pyslang import ast

from tools.v14r5.brief import bind


def _flat(t):
    return (t.isIntegral and t.hasFixedRange and t.fixedRange.width == t.bitWidth
            and 0 < t.bitWidth <= 4096)


def _index(t, offset):
    """The right bound is the least significant bit, also for ascending buses."""
    r = t.fixedRange
    return r.right + (offset if r.isDescending else -offset)


def _wiring(top, dut):
    drivers = defaultdict(list)
    samples = []
    unsafe = False

    def put(left, source):
        if isinstance(left, ast.NamedValueExpression):
            drivers[left.symbol].append(source)
        else:
            # A partial or compound lvalue might drive a bit we need.
            def block(node):
                if isinstance(node, (ast.NamedValueExpression, ast.HierarchicalValueExpression)):
                    drivers[node.symbol].append(None)
            left.visit(block)

    def visit(node):
        nonlocal unsafe
        if isinstance(node, (ast.PrimitiveInstanceSymbol, ast.NetAliasSymbol)):
            unsafe = True
        elif isinstance(node, ast.InstanceSymbol):
            for conn in node.portConnections:
                port, expr = conn.port, conn.expression
                if expr is None or str(port.direction).endswith('.In'):
                    continue
                left = expr.left if isinstance(expr, ast.AssignmentExpression) else expr
                direct = (node == dut and str(port.direction).endswith('.Out')
                          and _flat(port.type) and _flat(left.type)
                          and port.type.bitWidth == left.type.bitWidth
                          and (not port.type.isFourState or left.type.isFourState))
                put(left, port if direct else None)
            return ast.VisitAction.Skip
        elif isinstance(node, ast.NetSymbol):
            if node.netType.name != 'wire' or node.delay is not None:
                drivers[node].append(None)
            if node.initializer is not None:
                drivers[node].append(node.initializer)
        elif isinstance(node, ast.VariableSymbol) and node.initializer is not None:
            drivers[node].append(None)
        elif isinstance(node, ast.ContinuousAssignSymbol):
            expr = node.assignment
            put(expr.left, expr.right if node.delay is None else None)
            return ast.VisitAction.Skip
        elif isinstance(node, ast.AssignmentExpression):
            put(node.left, None)  # Includes procedural sampling and updates.
        elif isinstance(node, ast.CallExpression) and node.subroutineName == '$display':
            args = node.arguments
            if (len(args) == 3 and isinstance(args[0], ast.StringLiteral)
                    and args[0].value == 'OBS %0d %b'):
                samples.append(args[2])

    top.body.visit(visit)
    return drivers, samples[0] if len(samples) == 1 and not unsafe else None


def _origin(expr, offset, drivers):
    # Limit aliases and cycles without recursively expanding a large concatenation.
    for _ in range(64):
        if expr is None or not _flat(expr.type) or not 0 <= offset < expr.type.bitWidth:
            return None
        if isinstance(expr, ast.PortSymbol):
            return expr.name, _index(expr.type, offset)
        if isinstance(expr, ast.NamedValueExpression):
            sources = drivers.get(expr.symbol, ())
            if len(sources) != 1:
                return None
            expr = sources[0]
        elif isinstance(expr, ast.ConversionExpression):
            operand = expr.operand
            if (expr.type.bitWidth != operand.type.bitWidth
                    or (operand.type.isFourState and not expr.type.isFourState)):
                return None
            expr = operand
        elif isinstance(expr, ast.ConcatenationExpression):
            for part in reversed(expr.operands):
                if offset < part.type.bitWidth:
                    expr = part
                    break
                offset -= part.type.bitWidth
            else:
                return None
        elif isinstance(expr, (ast.RangeSelectExpression, ast.ElementSelectExpression)):
            if not _flat(expr.value.type):
                return None
            if isinstance(expr, ast.ElementSelectExpression):
                c = expr.selector.constant
                if c is None or c.hasUnknown():
                    return None
                index = int(c.convertToInt().value)
            else:
                # Slang resolves constant +: and -: to the selected source range.
                if any(x.constant is None or x.constant.hasUnknown() for x in (expr.left, expr.right)):
                    return None
                index = _index(expr.type, offset)
            expr = expr.value
            if not expr.type.fixedRange.containsPoint(index):
                return None
            offset = expr.type.fixedRange.translateIndex(index)
        else:
            return None
    return None


def observe_bits(folder, case, trace, *, binding=None):
    """Return proved endpoint indices for the first failing checkpoint only."""
    values, expected = trace['values'], case['expected']
    if len(values) != len(expected):
        return {}
    mismatch = next((a ^ b for a, b in zip(values, expected) if a != b), 0)
    if not mismatch or not 0 < trace['width'] <= 4096 or mismatch.bit_length() > trace['width']:
        return {}
    driver, comp, dut = binding if binding is not None else bind(folder, case)
    top, = comp.getRoot().topInstances
    drivers, sample = _wiring(top, dut)
    if (not isinstance(sample, ast.NamedValueExpression)
            or sample.type.bitWidth != trace['width']):
        return {}
    result = defaultdict(set)
    while mismatch:
        bit = mismatch & -mismatch
        mismatch -= bit
        origin = _origin(sample, bit.bit_length() - 1, drivers)
        if origin:
            name, index = origin
            result[name].add(index)
    return {name: sorted(bits) for name, bits in result.items()}
