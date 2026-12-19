"""Index elaborated instances and generate scopes."""
from pyslang import ast


def hierarchy(node, graph, span):
    if isinstance(node, ast.InstanceSymbol):
        graph.constructs.append({"kind": "INSTANCE", "id": node.hierarchicalPath,
                                 "module": node.definition.name, "source": span(node)})
    elif isinstance(node, ast.GenerateBlockSymbol) and not node.isUninstantiated:
        graph.constructs.append({"kind": "GENERATE", "id": node.hierarchicalPath, "source": span(node)})
