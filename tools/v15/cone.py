"""Restrict the original bounded driver walk to proved failing output intervals."""
from pyslang import ast

from runtime.hardware.signal_dependency import references
from tools.v13.drivers import drivers
from tools.v13.portfolio import ShapeBuilder


def files_for_bits(folder, binding, bits):
    driver, comp, dut = binding
    builder = ShapeBuilder(driver.sourceManager, folder)
    graph = builder.build(dut)

    def index(node):
        if isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated:
            return ast.VisitAction.Skip
        if not isinstance(node, ast.NetSymbol) or node.initializer is None:
            return
        expr = node.initializer
        targets = [(node.hierarchicalPath, None)]
        ident = len(graph.constructs)
        graph.constructs.append(dict(kind='ASSIGNMENT', id=ident, source=builder.span(expr),
                                     guards=[], target_accesses=targets))
        builder.connect(references(expr), targets, 'DATA', expr, assignment=ident)

    dut.visit(index)
    # Use a virtual observation port instead of mutating any RTL. Span across
    # gaps conservatively. The extra hop does not grant an extra RTL level.
    endpoint = '<observed>'
    files = set()
    for port, indices in bits.items():
        signal = dut.hierarchicalPath+'.'+port
        node = graph.nodes.get(signal, {})
        if node.get('direction') != 'Out':
            return set(), 'undeclared'
        if node.get('source'):
            files.add(node['source']['path'])
        graph.edge(signal, endpoint, 'PORT', source_select={
            'kind': 'Simple', 'left': str(max(indices)), 'right': str(min(indices))})
    spans, work = drivers(graph, [endpoint], depth=21, nodes=1200, edges=6000)
    if work['truncated'] or not spans:
        return set(), 'incomplete'
    files.update(name for name, _, _ in spans)
    # Include instantiation lines even in pure pass-through wrappers.
    for proof in spans.values():
        for kind, idx, *_ in proof['path']:
            if kind == 'port' and (loc := graph.edges[idx].get('location')):
                files.add(loc['path'])
    return files, 'connected'
