"""Diagnose minimum-edit ties on identical one-line guards. Never select a patch."""
from hashlib import sha256
import operator
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from pyslang import ast
from tools.v14r5.brief import bind
from tools.v14r2.isolation import read
from tools.v161.repair import apply_answer
from tools.v19.source import Source
from tools.v110.state import occurrences, ref

RELATIONS = {'LessThan': operator.lt, 'LessThanEqual': operator.le,
             'GreaterThan': operator.gt, 'GreaterThanEqual': operator.ge}
LINE = re.compile(r'((?:else\s+)?if\s*\(\s*)([a-zA-Z_]\w*)\s*(<=|>=|<|>)\s*'
                  r'([0-9+() \t-]+)(\)\s*begin)')


def _small_bound(text):
    # No literals requiring size extensions, negative results or overflow.
    term = r'(?:\(\s*)?([0-9]{1,9})(?:\s*\))?'
    match = re.fullmatch(r'\s*\(*\s*' + term + r'(?:\s*([+-])\s*' + term + r')?\s*\)*\s*', text)
    if not match or text.count('(') != text.count(')'):
        return
    value = int(match[1])
    if match[2]:
        value += int(match[3]) * (1 if match[2] == '+' else -1)
    return value if 0 <= value < 2**31 else None


def _predicate(public, result):
    if len(result['edits']) != 1:
        return
    edit, = result['edits']
    match = LINE.fullmatch(edit['after'].strip())
    if not match:
        return
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)/'input'
        shutil.copytree(public, folder)
        tree = apply_answer(folder, dict(root_cause='Audit a sealed guard', edits=[edit]))
        if tree != result['tree']:
            raise ValueError('sealed guard drift')
        case = read(folder/'case.json')
        driver, comp, dut = bind(folder, case)
        source = Source(folder, case, driver)
        matches = []
        for stmt in occurrences(dut.body, ast.ConditionalStatement):
            if len(stmt.conditions) != 1:
                continue
            g = stmt.conditions[0].expr
            if not isinstance(g, ast.BinaryExpression) or g.op.name not in RELATIONS:
                continue
            span = source.span(g)
            if not span or span[0].name != edit['file'] or span[1] != edit['line']:
                continue
            symbol = ref(g.left)
            bound = _small_bound(match[4])
            if (symbol is None or symbol.name != match[2] or not symbol.type.isSimpleBitVector
                    or not 0 < symbol.type.bitWidth <= 12 or symbol.type.isSigned
                    or g.left.type.isSigned or g.right.type.isSigned
                    or g.left.type.bitWidth != g.right.type.bitWidth
                    or g.left.type.bitWidth < max(32, symbol.type.bitWidth)
                    or bound is None or bound < 0):
                continue
            context = (edit['file'], edit['line'], match[1], match[5], symbol.hierarchicalPath,
                       symbol.type.bitWidth, symbol.type.isFourState)
            values = bytes(RELATIONS[g.op.name](i, bound) for i in range(1 << symbol.type.bitWidth))
            matches.append((context, values))
        if len(matches) == 1:
            return matches[0]


def compare_guards(public, candidates):
    """Compare all known unsigned inputs, only in the public elaboration."""
    if len(candidates) < 2:
        return dict(status='NOT_TIED')
    items = [_predicate(public, row) for row in candidates]
    if any(item is None for item in items) or len({item[0] for item in items}) != 1:
        return dict(status='UNSUPPORTED')
    tables = [item[1] for item in items]
    return dict(status='SAME_TABLE' if len(set(tables)) == 1 else 'DISTINCT',
                bits=items[0][0][-2], known_inputs=len(tables[0]),
                digests=[sha256(table).hexdigest() for table in tables])
