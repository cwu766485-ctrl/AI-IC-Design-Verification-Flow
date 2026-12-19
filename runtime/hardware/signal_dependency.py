"""Build conservative static data, control, temporal and port dependencies."""
from pathlib import Path
from pyslang import ast

from runtime.hardware.graph_store import DependencyGraph
from runtime.hardware.hierarchy import hierarchy
from runtime.hardware.rtl_ast import source_span
from runtime.hardware.symbol_index import index_symbol


def selection(expr):
    if isinstance(expr, ast.ElementSelectExpression):
        const = expr.selector.constant
        result = {"kind": "element", "index": str(const) if const is not None else None}
        if const is None:
            result["index_expression"] = guard_expression(expr.selector)
        return result
    if isinstance(expr, ast.RangeSelectExpression):
        return {"kind": str(expr.selectionKind).split(".")[-1],
                "left": str(expr.left.constant) if expr.left.constant is not None else None,
                "right": str(expr.right.constant) if expr.right.constant is not None else None}
    return None


def references(expression, *, destinations=False):
    """Return symbol identities and access selections. Dynamic indexes are reads."""
    result = []
    if isinstance(expression, tuple):
        selector, patterns, _ = expression
        return references(selector) + [ref for pattern in patterns for ref in references(pattern)]
    if expression is None:
        return result

    def visit(node):
        if isinstance(node, (ast.ElementSelectExpression, ast.RangeSelectExpression)):
            symbol = node.getSymbolReference()
            if symbol is not None:
                result.append((symbol.hierarchicalPath, selection(node)))
                if not destinations:
                    for index in ([node.selector] if isinstance(node, ast.ElementSelectExpression) else [node.left, node.right]):
                        index.visit(visit)
                    # Multi-dimensional selects retain the outer selection and
                    # include inner dynamic index dependencies.
                    value = node.value
                    while isinstance(value, (ast.ElementSelectExpression, ast.RangeSelectExpression)):
                        indices = [value.selector] if isinstance(value, ast.ElementSelectExpression) else [value.left, value.right]
                        for index in indices:
                            index.visit(visit)
                        value = value.value
                return ast.VisitAction.Skip
        if isinstance(node, (ast.NamedValueExpression, ast.HierarchicalValueExpression)):
            result.append((node.symbol.hierarchicalPath, None))

    expression.visit(visit)
    return result


def guard_expression(expr):
    """Represent a conservative subset of elaborated four-state guards."""
    if expr is None:
        return None
    if isinstance(expr, tuple):
        selector, patterns, normal = expr
        if not normal:
            return None
        return {"op": "CaseMatch", "args": [guard_expression(selector),
                                             *[guard_expression(pattern) for pattern in patterns]]}
    constant = expr.constant
    if constant is not None and expr.type.isIntegral and not constant.hasUnknown():
        try:
            value = int(constant.convertToInt().value)
            return {"constant": format(value & ((1 << expr.type.bitWidth) - 1), f"0{expr.type.bitWidth}b")}
        except (AttributeError, ValueError, TypeError, OverflowError):
            pass
    if isinstance(expr, ast.ConversionExpression):
        operand = expr.operand
        if (expr.type.isIntegral and operand.type.isIntegral and
                expr.type.isSigned == operand.type.isSigned):
            return {"op": "Resize", "args": [guard_expression(operand)],
                    "width": expr.type.bitWidth, "signed": expr.type.isSigned}
        return None
    if isinstance(expr, (ast.NamedValueExpression, ast.HierarchicalValueExpression,
                         ast.ElementSelectExpression, ast.RangeSelectExpression)):
        refs = references(expr, destinations=True)
        if len(refs) == 1:
            name, select = refs[0]
            return {"signal": name, "select": select}
    if isinstance(expr, ast.UnaryExpression) and expr.op.name == "LogicalNot":
        return {"op": "LogicalNot", "args": [guard_expression(expr.operand)]}
    if isinstance(expr, ast.BinaryExpression) and expr.op.name in {"LogicalAnd", "LogicalOr", "Equality",
                                                                      "Inequality", "CaseEquality", "CaseInequality"}:
        if expr.op.name not in {"LogicalAnd", "LogicalOr"} and expr.left.type.bitWidth != expr.right.type.bitWidth:
            return None
        return {"op": expr.op.name, "args": [guard_expression(expr.left), guard_expression(expr.right)]}
    return None


class Builder:
    def __init__(self, manager, root):
        self.graph = DependencyGraph()
        self.manager = manager
        self.root = Path(root).resolve()
        self.process = None

    def span(self, node):
        return source_span(self.manager, self.root, node)

    def connect(self, sources, targets, kind, node, **details):
        for source, ss in sources:
            for target, ts in targets:
                for name in (source, target):
                    self.graph.nodes.setdefault(name, {"id": name, "kind": "UNKNOWN"})
                self.graph.edge(source, target, kind, source_select=ss, target_select=ts,
                                location=self.span(node), **details)

    def unknown(self, targets, node, reason):
        for target, ts in targets:
            name = target + "::<unknown>"
            self.graph.nodes.setdefault(name, {"id": name, "kind": "UNKNOWN"})
            self.connect([(name, None)], [(target, ts)], "UNKNOWN", node, reason=reason)

    def assignment(self, node, guards, clocks, sequential):
        targets = references(node.left, destinations=True)
        sources = references(node.right)
        timed = sequential or node.isNonBlocking
        assignment_id = len(self.graph.constructs)
        self.graph.constructs.append({"kind": "ASSIGNMENT", "id": assignment_id, "source": self.span(node),
                                      "targets": [name for name, _ in targets], "sequential": timed,
                                      "process": self.process,
                                      "target_accesses": targets, "reads": sources, "clocks": clocks,
                                      "guards": [{"expression": guard_expression(guard), "polarity": polarity,
                                                  "reads": references(guard),
                                                  "source": self.span(guard[0] if isinstance(guard, tuple) else guard) if guard is not None else None} for guard, polarity in guards],
                                      "nonblocking": node.isNonBlocking})
        if (not timed and len(targets) == 1 and targets[0][1] is None
                and isinstance(node.right, ast.ConcatenationExpression)
                and node.left.type.hasFixedRange and node.left.type.bitWidth == node.right.type.bitWidth):
            # Concatenation positions give exact target bit ranges. This
            # retains per-engine vector identity across a top-level bus.
            bounds = node.left.type.fixedRange
            offset = bounds.left
            step = -1 if bounds.isDescending else 1
            for operand in node.right.operands:
                width = operand.type.bitWidth
                end = offset + step * (width - 1)
                select = {"kind": "Simple", "left": str(offset), "right": str(end)}
                self.connect(references(operand), [(targets[0][0], select)], "DATA", node, assignment=assignment_id)
                offset = end + step
        else:
            self.connect(sources, targets, "DATA", node, assignment=assignment_id)
        if not sources and targets and not timed:
            if node.right.constant is not None:
                for target, select in targets:
                    name = f"{target}::<constant:{assignment_id}>"
                    self.graph.nodes[name] = {"id": name, "kind": "CONSTANT"}
                    self.connect([(name,None)], [(target,select)], "DATA", node, assignment=assignment_id)
            else:
                self.unknown(targets,node,"unresolved RHS without symbol references")
        if timed:
            self.connect(sources, targets, "SEQUENTIAL", node, clocks=clocks, assignment=assignment_id)
            for name, _ in targets:
                self.graph.nodes.setdefault(name, {"id": name, "kind": "UNKNOWN"}).update(register=True)
            if guards:
                self.connect(targets, targets, "SEQUENTIAL", node, clocks=clocks, conditional_hold="possible", assignment=assignment_id)
        for guard, polarity in guards:
            refs = references(guard)
            self.connect(refs, targets, "CONTROL", node, polarity=polarity, assignment=assignment_id)
            if timed:
                for ref in refs:
                    # Reset identification is explicitly heuristic.
                    kind = "RESET" if any(x in ref[0].lower().split(".")[-1] for x in ("rst", "reset")) else "ENABLE"
                    self.connect([ref], targets, kind, node, polarity=polarity, inferred=True, assignment=assignment_id)
        for src in sources:
            if self.graph.nodes.get(src[0], {}).get("kind") == "MEMORY":
                self.connect([src], targets, "MEMORY", node)
        for dst in targets:
            if self.graph.nodes.get(dst[0], {}).get("kind") == "MEMORY":
                self.connect(sources, [dst], "MEMORY", node)
        index_refs = [ref for ref in references(node.left) if ref not in targets]
        self.connect(index_refs, targets, "CONTROL", node, reason="write index")
        calls = []
        def rhs_visit(expr):
            if isinstance(expr, ast.CallExpression):
                calls.append(expr)
            elif isinstance(expr, ast.ConditionalExpression):
                for condition in expr.conditions:
                    self.connect(references(condition.expr), targets, "CONTROL", node, polarity=None)
        node.right.visit(rhs_visit)
        if calls or not targets:
            self.unknown(targets or [("<unresolved assignment>", None)], node, "call or unresolved lvalue")

    def statement(self, statement, guards=(), clocks=(), sequential=False):
        if statement is None:
            return

        def visit(node):
            if isinstance(node, ast.TimedStatement):
                events = []
                node.timing.visit(lambda n: events.append(n) if isinstance(n, ast.SignalEventControl) else None)
                triggers = [{"signal": ref[0], "edge": str(event.edge).split(".")[-1]}
                            for event in events for ref in references(event.expr)]
                self.statement(node.stmt, guards, triggers or clocks,
                               sequential or any(t["edge"] in {"PosEdge", "NegEdge"} for t in triggers))
                return ast.VisitAction.Skip
            if isinstance(node, ast.ConditionalStatement):
                self.graph.constructs.append({"kind": "CONDITIONAL", "source": self.span(node)})
                conditions = tuple((condition.expr, True) for condition in node.conditions)
                self.statement(node.ifTrue, (*guards, *conditions), clocks, sequential)
                # The negation of a multi-condition conjunction is not a
                # conjunction of the negations. Keep its control conservative.
                false_guard = tuple((expr, False if len(conditions)==1 else None) for expr, _ in conditions)
                self.statement(node.ifFalse, (*guards, *false_guard), clocks, sequential)
                return ast.VisitAction.Skip
            if isinstance(node, ast.CaseStatement):
                self.graph.constructs.append({"kind": "CASE", "source": self.span(node),
                                              "signals": [name for name, _ in references(node.expr)]})
                normal = node.condition.name == "Normal"
                preceding = []
                for item in node.items:
                    match = (node.expr, item.expressions, normal)
                    self.statement(item.stmt, (*guards, *((case, False) for case in preceding),
                                               (match, True)), clocks, sequential)
                    preceding.append(match)
                self.statement(node.defaultCase, (*guards, *((case, False) for case in preceding)), clocks, sequential)
                return ast.VisitAction.Skip
            if isinstance(node, (ast.ForLoopStatement, ast.WhileLoopStatement,
                                 ast.DoWhileLoopStatement, ast.RepeatLoopStatement,
                                 ast.ForeachLoopStatement)):
                condition = next((getattr(node, field) for field in ("stopExpr", "cond", "count", "arrayRef")
                                  if getattr(node, field, None) is not None), None)
                if isinstance(node, ast.ForLoopStatement):
                    for initializer in node.initializers:
                        self.statement(initializer, guards, clocks, sequential)
                self.statement(node.body, (*guards, (condition, None)), clocks, sequential)
                if isinstance(node, ast.ForLoopStatement):
                    for step in node.steps:
                        self.statement(step, guards, clocks, sequential)
                return ast.VisitAction.Skip
            if isinstance(node, ast.CallExpression):
                refs = references(node)
                self.unknown(refs or [("<unresolved call>", None)], node, "standalone call side effects")
                return ast.VisitAction.Skip
            if isinstance(node, ast.AssignmentExpression):
                self.assignment(node, guards, clocks, sequential)
                return ast.VisitAction.Skip
        statement.visit(visit)

    def ports(self, instance):
        for connection in instance.portConnections:
            port = connection.port
            expression = connection.expression
            target = [(port.hierarchicalPath, None)]
            direction = str(port.direction).split(".")[-1]
            if expression is None:
                self.unknown(target, port, "unconnected or interface port")
            elif direction == "In":
                self.connect(references(expression), target, "PORT", expression)
            elif direction == "Out":
                dest = expression.left if isinstance(expression, ast.AssignmentExpression) else expression
                self.connect(target, references(dest, destinations=True), "PORT", dest)
            else:
                refs = references(expression)
                self.connect(refs, target, "PORT", port)
                self.connect(target, refs, "PORT", port)
            if expression is not None and direction == "In" and not references(expression) and expression.constant is None:
                self.unknown(target, port, "nonconstant port expression without resolved references")
            internal = getattr(port, "internalSymbol", None)
            if internal is not None and internal.hierarchicalPath != port.hierarchicalPath:
                internal_ref = [(internal.hierarchicalPath, None)]
                if direction != "Out":
                    self.connect(target, internal_ref, "PORT", port)
                if direction != "In":
                    self.connect(internal_ref, target, "PORT", port)

    def build(self, root):
        def index(node):
            if isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated:
                return ast.VisitAction.Skip
            hierarchy(node, self.graph, self.span)
            index_symbol(node, self.graph, self.span)
        root.visit(index)

        def visit(node):
            if isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated:
                return ast.VisitAction.Skip
            if isinstance(node, ast.InstanceSymbol):
                self.ports(node)
            elif isinstance(node, ast.ContinuousAssignSymbol):
                self.process = len(self.graph.constructs)
                self.graph.constructs.append({"kind": "CONTINUOUS_ASSIGN", "source": self.span(node)})
                self.statement(node.assignment)
                self.process = None
                return ast.VisitAction.Skip
            elif isinstance(node, ast.ProceduralBlockSymbol):
                kind = str(node.procedureKind).split(".")[-1]
                self.process = len(self.graph.constructs)
                self.graph.constructs.append({"kind": kind, "source": self.span(node)})
                self.statement(node.body, sequential=kind == "AlwaysFF")
                self.process = None
                return ast.VisitAction.Skip
        root.visit(visit)
        for construct in self.graph.constructs:
            if construct["kind"] == "CASE":
                for name in construct["signals"]:
                    row = self.graph.nodes.get(name, {})
                    if row.get("register"):
                        row["fsm_candidate"] = True
        return self.graph


def build(compilation, manager, root):
    return Builder(manager, root).build(compilation.getRoot())
