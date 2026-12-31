"""Prove the settled next-state vector for one positive-edge NBA process."""

from dataclasses import dataclass
from itertools import product
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from pyslang import LiteralBase, SVInt, analysis, ast

from tools.v14r2.isolation import read
from tools.v14r5.brief import bind
from tools.v14r5.packet import packet
from tools.v161.repair import apply_answer
from tools.v111.equivalence import (
    MAX_CASES,
    MAX_NODES,
    VALUES,
    _Unsupported,
    _cases,
    _drivers,
    _edit_sites,
    _lhs,
    _read_set,
    _type,
    _value,
)


@dataclass
class _Process:
    compilation: ast.Compilation
    scope: ast.InstanceBodySymbol
    frame: tuple
    symbols: tuple
    specs: tuple
    state_start: int
    body: tuple

    def next_state(self, values):
        context = ast.EvalContext(self.scope)
        context.pushEmptyFrame()
        for symbol, value in zip(self.symbols, values, strict=True):
            context.createLocal(symbol, value)
        # Every RHS reads the pre-edge locals. Only the pending NBA values
        # change while walking the process in its lexical execution order.
        pending = dict(zip(self.symbols[self.state_start:], values[self.state_start:], strict=True))
        schedule = []
        _execute(self.body, context, pending, schedule)
        return tuple(_bits(value) for value in pending.values()), schedule


def _bits(constant):
    value = constant.value
    if not isinstance(value, SVInt):
        raise _Unsupported('EVALUATION_FAILED')
    return value.toString(LiteralBase.Binary, False)


def _execute(instruction, context, pending, schedule):
    op, *args = instruction
    if op == 'seq':
        for child in args:
            _execute(child, context, pending, schedule)
    elif op == 'if':
        expr, yes, no = args
        value = expr.eval(context).value
        if not isinstance(value, SVInt):
            raise _Unsupported('EVALUATION_FAILED')
        chosen = yes if bool(value.reductionOr()) else no
        _execute(chosen, context, pending, schedule)
    else:
        symbol, expr, spec = args
        value = expr.eval(context)
        if not isinstance(value.value, SVInt):
            raise _Unsupported('EVALUATION_FAILED')
        pending[symbol] = value.convertToInt(*spec)
        # An intermediate write may trigger an external edge-sensitive observer.
        schedule.append((symbol.name, _bits(pending[symbol])))


def _instructions(stmt, scope, state):
    count = 0

    def walk(node):
        nonlocal count
        count += 1
        if count > MAX_NODES:
            raise _Unsupported('PROCESS_BUDGET')
        if node is None or isinstance(node, ast.EmptyStatement):
            return ('seq',)
        if isinstance(node, ast.BlockStatement):
            if node.blockKind.name == 'Sequential' and node.blockSymbol is None:
                return walk(node.body)
        if isinstance(node, ast.StatementList):
            return ('seq', *(walk(child) for child in node.list))
        if isinstance(node, ast.ConditionalStatement):
            if (node.check.name == 'None_' and len(node.conditions) == 1
                    and node.conditions[0].pattern is None):
                expr = node.conditions[0].expr
                _read_set(expr, scope)
                return 'if', expr, walk(node.ifTrue), walk(node.ifFalse)
        if isinstance(node, ast.ExpressionStatement) and isinstance(
                node.expr, ast.AssignmentExpression) and node.expr.isNonBlocking:
            symbol = _lhs(node.expr, scope)
            if symbol in state:
                _read_set(node.expr.right, scope)
                return 'write', symbol, node.expr.right, _type(symbol.type)
        raise _Unsupported('UNSUPPORTED_STATEMENT')

    return walk(stmt)


def _interface(scope, procedure, compilation):
    inputs, ports = [], []
    for port in scope.portList:
        if (not isinstance(port, ast.PortSymbol) or port.direction.name not in ('In', 'Out')
                or port.initializer is not None or port.internalExpr is not None):
            raise _Unsupported('UNSUPPORTED_INTERFACE')
        symbol = port.internalSymbol
        if (not isinstance(symbol, VALUES) or symbol.parentScope != scope
                or isinstance(symbol, ast.NetSymbol) and (
                    symbol.isImplicit or symbol.netType.name != 'wire' or symbol.delay is not None)
                or port.direction.name == 'Out' and not isinstance(symbol, ast.VariableSymbol)):
            raise _Unsupported('UNSUPPORTED_INTERFACE')
        if port.direction.name == 'In':
            inputs.append(symbol)
        ports.append((port.name, port.direction.name, symbol.name, _type(port.type)))
    if len(set(inputs)) != len(inputs):
        raise _Unsupported('UNSUPPORTED_INTERFACE')

    state = []
    for symbol in scope:
        if isinstance(symbol, ast.PortSymbol) or symbol == procedure:
            continue
        if isinstance(symbol, VALUES) and symbol.initializer is None:
            if symbol in inputs:
                continue
            if (isinstance(symbol, ast.VariableSymbol) and symbol.lifetime.name == 'Static'
                    and not symbol.flags):
                state.append(symbol)
                continue
        raise _Unsupported('UNSUPPORTED_DECLARATION')
    if not state:
        raise _Unsupported('NO_STATE')
    manager = analysis.AnalysisManager()
    manager.analyze(compilation)
    _drivers(manager, (*inputs, *state))
    if any(row.containingSymbol != procedure for symbol in state for row in manager.getDrivers(symbol)):
        raise _Unsupported('OTHER_DRIVER')
    return tuple(inputs), tuple(state), tuple(ports)


def _footprint(driver, proc_body, path):
    manager = driver.sourceManager
    data = path.read_bytes()
    # A directive in the replaceable body could alter compilation elsewhere.
    # This proof only binds one physical, preprocessing-free RTL source.
    if b'`' in data:
        raise _Unsupported('PREPROCESSOR_CONTEXT')
    span = proc_body.sourceRange
    start, end = span.start, span.end
    buffers = [buf for buf in manager.getAllBuffers() if manager.getFullPath(buf) == path]
    if (len(buffers) != 1 or start.buffer != buffers[0] or start.buffer != end.buffer
            or not manager.isFileLoc(start) or not manager.isFileLoc(end)
            or not 0 <= start.offset < end.offset <= len(data)):
        raise _Unsupported('UNBOUND_PROCESS')
    return data[:start.offset], data[end.offset:]


def _process(folder, case):
    driver, compilation, dut = bind(folder, case)
    scope = dut.body
    definitions = compilation.getDefinitions()
    if (scope.parameters or len(definitions) != 2 or any(
            not isinstance(definition, ast.DefinitionSymbol) or definition.definitionKind.name != 'Module'
            or definition.instanceCount != 1 for definition in definitions)):
        raise _Unsupported('UNSUPPORTED_MODULE')
    procedures = [symbol for symbol in scope if isinstance(symbol, ast.ProceduralBlockSymbol)]
    if len(procedures) != 1 or procedures[0].procedureKind.name != 'Always':
        raise _Unsupported('UNSUPPORTED_PROCESS')
    procedure, = procedures
    inputs, state, ports = _interface(scope, procedure, compilation)
    outer = procedure.body
    if not isinstance(outer, ast.TimedStatement) or not isinstance(outer.timing, ast.SignalEventControl):
        raise _Unsupported('UNSUPPORTED_EVENT')
    timing = outer.timing
    if timing.edge.name != 'PosEdge' or timing.iffCondition is not None:
        raise _Unsupported('UNSUPPORTED_EVENT')
    clock = _value(timing.expr, scope)
    if clock not in inputs or _type(clock.type)[0] != 1:
        raise _Unsupported('UNSUPPORTED_EVENT')

    symbols = inputs + state
    specs = tuple(_type(symbol.type) for symbol in symbols)
    frame = (
        _footprint(driver, outer.stmt, (folder / case['files'][0]).resolve()),
        dut.hierarchicalPath, ports, clock.name,
        tuple((symbol.name, spec) for symbol, spec in zip(symbols, specs, strict=True)),
        len(inputs),
    )
    body = _instructions(outer.stmt, scope, set(state))
    return _Process(compilation, scope, frame, symbols, specs, len(inputs), body)


def certify_transition(folder: Path, candidates: list[dict]) -> dict:
    """Prove identical settled state and ordered NBA writes across the whole input domain."""
    evidence = dict(version=2, candidates=len(candidates))
    if not 2 <= len(candidates) <= 24:
        return dict(status='UNKNOWN', reason='INVALID_CANDIDATES', **evidence)
    try:
        seal = packet(folder)
        with TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / 'public'
            shutil.copytree(folder, snapshot)
            if packet(snapshot) != seal:
                raise _Unsupported('PACKET_DRIFT')
            case = read(snapshot / 'case.json')
            if len(case['files']) != 1 or case.get('headers'):
                raise _Unsupported('UNSUPPORTED_MODULE')
            sizes = {len(_edit_sites([row], case)) for row in candidates}
            if len(sizes) != 1:
                raise _Unsupported('INVALID_CANDIDATES')
            original = _process(snapshot, case)
            bits = sum(width * (1 + four_state) for width, _, four_state in original.specs)
            if bits > MAX_CASES.bit_length() - 1:
                raise _Unsupported('DOMAIN_BUDGET')
            processes = []
            for index, row in enumerate(candidates):
                target = Path(tmp) / f'candidate-{index}'
                shutil.copytree(snapshot, target)
                tree = apply_answer(target, dict(root_cause='Next-state equivalence proof', edits=row['edits']))
                if tree != row['tree']:
                    raise _Unsupported('TREE_MISMATCH')
                candidate = _process(target, case)
                if candidate.frame != original.frame:
                    raise _Unsupported('FRAME_MISMATCH')
                processes.append(candidate)

            equivalent = schedule_equal = True
            valuations = product(*map(_cases, original.specs))
            for steps, values in enumerate(valuations, 1):
                expected, events = processes[0].next_state(values)
                for proc in processes[1:]:
                    result, writes = proc.next_state(values)
                    equivalent &= result == expected
                    schedule_equal &= events == writes
                if not equivalent:
                    break
        if packet(folder) != seal:
            raise _Unsupported('PACKET_DRIFT')
        proof = dict(method='COMPLETE_FOUR_STATE_NEXT_STATE', evaluations=steps,
                     equivalent=equivalent, ordered_writes_equal=schedule_equal)
        if equivalent and not schedule_equal:
            return dict(status='UNKNOWN', reason='NBA_SCHEDULE_MISMATCH',
                        sites=1, proofs=[proof], **evidence)
        return dict(status='PROVED' if equivalent else 'DISTINCT', reason='COMPARED_NEXT_STATE',
                    sites=1, proofs=[proof], **evidence)
    except _Unsupported as exc:
        return dict(status='UNKNOWN', reason=str(exc), **evidence)
    except (ValueError, AttributeError, TypeError, IndexError, KeyError, OverflowError,
            OSError, RuntimeError):
        return dict(status='UNKNOWN', reason='BINDING_FAILED', **evidence)
