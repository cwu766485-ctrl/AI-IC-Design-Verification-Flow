"""Recover RHS edges for the frozen policy without replacing V1.5 citations.

V1.5 stores one best proof per span. Its assignment references identify a
writer by (target, target), which is not a dataflow self-loop. Probe features
instead need actual reads and controls. Scope all edges to one elaborated DUT.
"""
from pyslang import ast

from runtime.hardware.signal_dependency import Builder, references
from runtime.localization.ranking_forensics import key
from tools.v14r2.isolation import read
from tools.v14r2.spectrum import require
from tools.v14r5.brief import bind
from tools.v14r5.packet import packet, sources


def graph_trace(folder, case, trace):
    """Build a read-only view for policy.options. Keep trace for source delivery."""
    require(packet(folder) == trace['inputs'] and read(folder/'case.json') == case,
            'input drift')
    driver, compilation, dut = bind(folder.resolve(), case)
    require(trace['root'] == dut.hierarchicalPath, 'unbound scope')
    prefix = dut.hierarchicalPath+'.'
    builder = Builder(driver.sourceManager, folder)
    graph = builder.build(dut)

    def index(node):
        if isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(node, ast.NetSymbol) and node.initializer is not None:
            expr = node.initializer
            target = [(node.hierarchicalPath, None)]
            builder.connect(references(expr), target, 'DATA', expr)

            def controls(child):
                if isinstance(child, ast.ConditionalExpression):
                    for guard in child.conditions:
                        builder.connect(references(guard.expr), target, 'CONTROL', expr)
            expr.visit(controls)
    dut.visit(index)
    indexed = set()
    allowed = set(sources(case))
    # Preserve unsampled intermediate nodes for path distances. Only sampled
    # signals absent from the source-bound V1.5 index must be ineligible.
    cited = {d[role] for d in trace['dependencies'] for role in ('signal','target')
             if d['span'][0] in allowed}
    excluded = set(trace['probes'][0]) - cited
    for edge in graph.edges:
        if edge['kind'] not in {'PORT','DATA','CONTROL'} or not edge.get('location'):
            continue
        src, dst = edge['source'], edge['target']
        if not (src.startswith(prefix) and dst.startswith(prefix)) or any(
                graph.nodes[n].get('kind') not in ('SIGNAL', 'PORT', 'MEMORY') for n in (src, dst)):
            continue
        span = key(edge['location'])
        src, dst = src[len(prefix):], dst[len(prefix):]
        if span[0] in allowed and src not in excluded and dst not in excluded:
            indexed.add((span, src, dst, int(edge['kind']=='CONTROL')))
    require(packet(folder) == trace['inputs'], 'input drift')
    return dict(trace, dependencies=[dict(span=list(span), signal=src, target=dst,
                                          priority=[0, 0, control])
                                     for span, src, dst, control in sorted(indexed)])
