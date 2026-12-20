"""Opt-in comparison of repeated write shapes in an elaborated observation cone."""
from collections import Counter, defaultdict

from pyslang import ast

from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.graph_store import fixed_interval
from runtime.hardware.rtl_ast import compile_rtl
from runtime.localization.ranking_forensics import key
from runtime.v12.pool import RecoveryBuilder


class ShapeBuilder(RecoveryBuilder):
    """Add expression shape without spelling, operand values or source offsets."""

    def assignment(self, node, guards, clocks, sequential):
        index = len(self.graph.constructs)
        super().assignment(node, guards, clocks, sequential)
        a = self.graph.constructs[index]
        if a['sequential'] or a['guards'] or len(a['target_accesses']) != 1:
            return
        # Only use uncomplicated expressions. A function call can hide arbitrary logic.
        shape = []

        def visit(expr):
            if isinstance(expr, ast.Expression):
                op = expr.op.name if isinstance(expr, (ast.BinaryExpression, ast.UnaryExpression)) else ''
                shape.append((expr.kind.name, op))

        node.right.visit(visit)
        if shape and not any(kind in {'Call', 'Invalid'} for kind, op in shape):
            a['shape'] = tuple(shape)


def elaborate(root, config):
    manifest = CompileManifest.from_vcs(root, **config)
    driver, comp, report = compile_rtl(root, manifest)
    if report['errors']:
        raise ValueError('RTL elaboration failed')
    return ShapeBuilder(driver.sourceManager, root).build(comp.getRoot())


def exceptions(graph, stream):
    """Only flag a unique different RHS in an otherwise uniform group.

    Every peer must be in the bounded cone. Overlapping writes, unknown indices,
    guards, memory addresses and nonuniform groups have no consensus.
    """
    groups = defaultdict(list)
    invalid = set()
    for a in graph.constructs:
        if a['kind'] != 'ASSIGNMENT':
            continue
        for signal, select in a['target_accesses']:
            interval = fixed_interval(select)
            if (interval is None or not a.get('shape') or not a.get('source')
                    or graph.nodes[signal]['kind'] not in ('PORT', 'SIGNAL')):
                invalid.add(signal)
                continue
            groups[signal].append((interval, a))

    result = {}
    for signal, writes in groups.items():
        if signal in invalid or len(writes) < 4:
            continue
        writes.sort(key=lambda item: item[0])
        if (len({hi-lo for (lo, hi), _ in writes}) != 1 or
                any(x[0][1] >= y[0][0] for x, y in zip(writes, writes[1:]))):
            continue
        reachable = []
        for _, a in writes:
            span = key(a['source'])
            proof = stream.get(span)
            if (proof and not proof['possible'] and proof['kind'] == 'DATA'
                    and proof['path'][-1][:2] == ('write', a['id'])):
                reachable.append((span, a['shape']))
        if len(reachable) < 4:
            continue
        counts = Counter(shape for span, shape in reachable)
        if len(counts) == 2 and min(counts.values()) == 1:
            for span, shape in reachable:
                if counts[shape] == 1:
                    result[span] = len(reachable) - 1
    return result


def prioritize(support, exceptions):
    """Reorder only. Never expand a span, split a tie by line or create evidence."""
    return {
        k: {**proof, 'priority': (int(k not in exceptions), *proof['priority']),
            'peer_count': exceptions.get(k, 0)}
        for k, proof in support.items()
    }
