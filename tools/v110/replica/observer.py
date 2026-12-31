"""Retain only hierarchical probes that are members of a module instance."""
from pyslang import ast
from tools.v14r6 import observe


def reachable(dut,proofs):
    pins,probes=observe.sample_plan(dut,proofs)
    known=set()
    def scan(node):
        if isinstance(node,ast.InstanceSymbol):
            known.update(n.hierarchicalPath for n in node.body
                         if isinstance(n,(ast.NetSymbol,ast.VariableSymbol)))
    dut.visit(scan)
    return pins,{k:v for k,v in probes.items() if dut.hierarchicalPath+'.'+k in known}


def record(folder):
    return observe.record(folder,planner=reachable)
