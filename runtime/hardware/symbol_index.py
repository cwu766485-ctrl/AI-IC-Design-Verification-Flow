"""Index elaborated signals, parameters and ports by hierarchical identity."""
from pyslang import ast


def index_symbol(node, graph, span):
    if not isinstance(node, (ast.VariableSymbol, ast.NetSymbol, ast.PortSymbol, ast.ParameterSymbol)):
        return
    name = node.hierarchicalPath
    if not name:
        return
    kind = "SIGNAL"
    if isinstance(node, ast.ParameterSymbol):
        kind = "PARAMETER"
    elif isinstance(node, ast.PortSymbol):
        kind = "PORT"
    elif node.type.isUnpackedArray:
        kind = "MEMORY"
    row = graph.nodes.setdefault(name, {"id": name, "kind": kind, "source": span(node),
                                       "type": str(node.type), "width": node.type.bitWidth})
    if kind == "PORT":
        row.update(kind=kind, direction=str(node.direction).split(".")[-1])
    if kind == "PARAMETER":
        row["value"] = str(node.value)
