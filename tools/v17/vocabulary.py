"""Expand only elaborated expressions. Preserve physical line binding and traversal order."""
from collections import Counter, defaultdict
from pathlib import Path
import re

from pyslang import ast
from tools.v14r5.brief import bind
from tools.v14r5.packet import sources

EXTRA = {'+':('^','|'), '-':('^',), '^':('+',), '&':('+',), '|':('+',),
         '<<':('>>',), '>>':('<<',), '>>>':('>>',), '==':('<','>','>=','<='),
         '!=':('>=','<'), '>=':('==',), '<=':('==',), '<':('==',), '>':('==',)}


def expansions(folder, case):
    """Typed alternatives, plus swapping ternary arms or bit ranges as a single edit."""
    root = folder.resolve()
    driver, comp, dut = bind(root, case)
    manager = driver.sourceManager
    data = {root/name:(root/name).read_bytes() for name in sources(case)}
    results = []
    transfers = defaultdict(list)

    def substitute(location, before, after, kind):
        if not before or not manager.isFileLoc(location) or before == after or '\n' in before:
            return
        path = Path(str(manager.getFullPath(location.buffer))).resolve()
        if path not in data:
            return
        raw = data[path]
        offset = location.offset
        old = before.encode()
        if raw[offset:offset+len(old)] != old:
            return
        lo = raw.rfind(b'\n',0,offset)+1
        hi = raw.find(b'\n',offset)
        hi = len(raw) if hi < 0 else hi
        if hi-lo > 4000 or b'`' in raw[lo:hi]:
            return
        n = manager.getLineNumber(location)
        if n != raw.count(b'\n',0,offset) + 1:
            return
        original = raw[lo:hi].decode().strip()
        replacement = (raw[lo:offset]+after.encode()+raw[offset+len(old):hi]).decode().strip()
        if replacement != original:
            results.append(dict(kind=kind, edit=dict(file=path.name, line=n,
                                before=original, after=replacement)))

    def negate(expr, kind):
        if not expr.syntax or not expr.type.isIntegral or expr.type.bitWidth != 1:
            return
        raw = str(expr.syntax).strip()
        if re.fullmatch(r'[A-Za-z_]\w*(?:\[\d+\])?', raw):
            substitute(expr.sourceRange.start, raw, '!'+raw, kind)

    def visit(node):
        if isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(node, ast.BinaryExpression) and hasattr(node.syntax, 'operatorToken'):
            op = node.syntax.operatorToken
            for new in EXTRA.get(op.rawText, ()):
                substitute(op.location, op.rawText, new, 'operator')
            if op.rawText in ('&&','||','&','|','^'):
                for operand in (node.left,node.right):
                    negate(operand, 'guard-input')
        elif isinstance(node, ast.AssignmentExpression):
            negate(node.right, 'boolean-write')
            # Parallel same-width register transfers may route the wrong lane.
            left, right = node.left, node.right
            if (node.isNonBlocking and isinstance(left, ast.NamedValueExpression)
                    and isinstance(right, ast.NamedValueExpression)
                    and left.type.isIntegral and right.type.isIntegral
                    and left.type.bitWidth == right.type.bitWidth and right.syntax):
                scope = left.symbol.hierarchicalPath.rpartition('.')[0]
                raw = str(right.syntax).strip()
                if (right.symbol.hierarchicalPath == scope + '.' + raw
                        and re.fullmatch(r'[A-Za-z_]\w*',raw)):
                    transfers[scope, right.type.bitWidth, right.type.isSigned].append(
                        (right.sourceRange.start, raw, left.symbol.name))
        elif isinstance(node, ast.ConditionalExpression) and node.syntax:
            # Inverting a condition exchanges both paths without evaluating an arm early.
            for cond in node.conditions:
                expr = cond.expr
                if expr.syntax:
                    raw = str(expr.syntax).strip()
                    if not isinstance(expr, (ast.NamedValueExpression, ast.UnaryExpression)):
                        substitute(expr.sourceRange.start, raw, '!('+raw+')', 'branch')
        elif isinstance(node, ast.RangeSelectExpression) and node.syntax:
            raw = str(node.syntax).strip()
            match = re.fullmatch(r'([a-zA-Z_]\w*)\[(\d+):(\d+)\]', raw)
            if match and node.value.type.isIntegral and node.value.type.hasFixedRange:
                name, left, right = match.groups()
                bounds = node.value.type.fixedRange
                low,high = sorted((bounds.left,bounds.right))
                for delta in (-1,1):
                    a,b = int(left)+delta, int(right)+delta
                    if low<=min(a,b) and max(a,b)<=high:
                        substitute(node.sourceRange.start, raw, f'{name}[{a}:{b}]', 'slice')
        elif isinstance(node,ast.UnbasedUnsizedIntegerLiteral) and node.syntax:
            raw = str(node.syntax).strip()
            if raw in ("'0","'1"):
                substitute(node.sourceRange.start,raw,"'1" if raw=="'0" else "'0",'fill')
    dut.visit(visit)
    for lanes in transfers.values():
        inputs = list(dict.fromkeys(name for _,name,_ in lanes))
        if 1 < len(inputs) <= 8:
            for loc, old, dest in lanes:
                for other in inputs:
                    if other != dest:
                        substitute(loc, old, other, 'register-source')
    return results


def site(row):
    return row['edit']['file'], row['edit']['line']


def ordered(pool, additions, links):
    """Visit each reachable edit location once before exhausting alternate edits there."""
    unique, visits, ranking = set(), Counter(), []
    for pos, row in enumerate([*pool, *additions]):
        where = site(row)
        key = where + (row['edit']['after'],)
        if key in unique:
            continue
        unique.add(key)
        uncertainty, depth, role = links.ranks.get(where,(2,0,0))
        priority = (uncertainty == 2, visits[where], uncertainty, depth, role, pos)
        ranking.append((priority, dict(kind=row['kind'],edit=row['edit'])))
        visits[where] += 1
    return [item for _,item in sorted(ranking, key=lambda r:r[0])]
