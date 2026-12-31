"""Joint transaction repairs derived from coupled RTL state and transfer paths."""
from collections import defaultdict
from pathlib import Path

from pyslang import ast

from tools.v110.capture import _assignment, _const, _local, _names, _net, _sequence, _shape, _source_order
from tools.v14r5.brief import bind
from tools.v18.routing import _same
from tools.v19.source import LIMIT, Source
from tools.v111.transaction import MAX_SAMPLES, Transaction, arm, bit_gate, conjuncts, test_text, value

MAX_GROUPS = 64
MAX_FIELDS = 6


def _signature(tx, write):
    return tuple(test.key(tx.src) for test in write.path)


def _state_paths(tx, write):
    for item in (leaf for test in write.path for leaf in conjuncts(test)):
        state = arm(item)
        if state and state[0] in tx.writes and tx.writes[state[0]][0].sequential:
            yield state


def _moves(tx):
    """Find direct FSM jumps and jumps through a single combinational next register."""
    for target, writes in tx.writes.items():
        if not writes[0].sequential or target in tx.inputs:
            continue
        nonconstant = [w for w in writes if _const(w.expr) is None]
        for write in writes:
            destination = _const(write.expr)
            if destination is not None:
                for state, origin in _state_paths(tx, write):
                    if state == target and origin != destination:
                        yield state, origin, destination, write
        if len(nonconstant) != 1:
            continue
        transfer, = nonconstant
        driver = _net(transfer.expr)
        reset = tx.reset[0] if tx.reset else None
        if any({n.symbol for n in _names(t.expr)} - {reset} for t in transfer.path):
            continue
        for write in tx.writes.get(driver, ()):
            destination = _const(write.expr)
            if write.sequential or destination is None:
                continue
            for state, origin in _state_paths(tx, write):
                if state == target and origin != destination:
                    yield state, origin, destination, write


def _accepted(tx, transition, stop, phase):
    state, origin, destination, write = transition
    samples = []
    for i in range(1, stop):
        before, after = tx.read(i - 1, state), tx.read(i, state)
        if before is None or after is None:
            return
        if tx.reset and tx.read(i - phase, tx.reset[0]) == tx.reset[1]:
            continue
        predicted = True
        for test in write.path:
            actual = value(test.expr, lambda s: tx.read(i - phase if s in tx.inputs else i - 1, s))
            if actual is None:
                return
            active = actual in test.labels if test.labels else bool(actual)
            if active != test.positive:
                predicted = False
                break
        changed = before == origin and after == destination
        if predicted != changed:
            return
        if changed:
            samples.append(i)
    if len(samples) >= 2:
        return samples


def _shadow(tx, sites, pins, transition):
    stop = min(len(tx.trace['values']), MAX_SAMPLES)
    targets = tuple(dict.fromkeys(site.target for site in sites))
    if stop < 8 or any(target not in tx.fields for target in targets):
        return False
    for phase in (0, 1):
        edges = _accepted(tx, transition, stop, phase)
        if not edges or not all(
                [tx.eval(t, i, phase) for i in range(1, stop)] == tx.fields[t][1][1:stop]
                for t in targets):
            continue
        initially_reset = tx.reset and tx.read(0, tx.reset[0]) == tx.reset[1]
        shadow = {s: [0 if initially_reset else None] for s in pins}
        edges = set(edges)
        for i in range(1, stop):
            resetting = tx.reset and tx.read(i - phase, tx.reset[0]) == tx.reset[1]
            for pin, history in shadow.items():
                if resetting:
                    history.append(0)
                elif i in edges:
                    history.append(tx.read(i - phase, pin))
                else:
                    history.append(history[-1])
        changes = {site: {n.symbol: shadow[n.symbol] for n in _names(site.expr) if n.symbol in shadow}
                   for site in sites}

        def witness(overrides):
            return sum(tx.eval(target, i, phase, expected=True, held=overrides) != tx.fields[target][2][i]
                       for target in targets for i in range(1, stop) if tx.fields[target][2][i] is not None)

        if witness(changes) == 0 and all(
            witness({site: {s: vals for s, vals in entries.items() if s != pin}
                     for site, entries in changes.items()}) >= 2 for pin in pins
        ):
            return True
    return False


def _clocked_capture(tx, gate, pins, names, token):
    clock, high = tx.clock
    sensitivity = f'{"posedge" if high else "negedge"} {clock.name}'
    decls = []
    for pin, name in zip(pins, names, strict=True):
        shape = _shape(tx.src, pin)
        if not shape:
            return
        decls.append(f'{"reg" if pin.type.isFourState else "bit"}{shape}{name};')
    clear = ''
    if tx.reset:
        pin, level = tx.reset
        if tx.async_reset:
            sensitivity += f' or {"posedge" if level else "negedge"} {pin.name}'
        active = pin.name if level else f'!{pin.name}'
        zeroes = ' '.join(f"{name} <= '0;" for name in names)
        clear = f'if ({active}) begin {zeroes} end else '
    loads = ' '.join(f'{name} <= {pin.name};' for pin, name in zip(pins, names, strict=True))
    return f'{" ".join(decls)} always @({sensitivity}) {clear}if ({gate}) begin {loads} end {token.rawText}'


def _captures(tx, moves, emit):
    src = tx.src
    invalid = {tx.clock[0]} | ({tx.reset[0]} if tx.reset else set())
    for transition in moves:
        state, _, destination, move = transition
        checks = [test_text(src, t) for t in move.path]
        if not checks or not all(checks):
            continue
        qualifiers = {n.symbol for test in move.path for n in _names(test.expr)} - {state}
        labels = {n.symbol for test in move.path if test.label_node is not None
                  for n in _names(test.label_node)}
        if not all(_local(tx.dut.body, label) for label in labels):
            continue
        if not (qualifiers & (tx.flags - invalid)):
            continue
        gate = ' && '.join(f'({test})' for test in checks)
        # Exclude the fan-in of acceptance and of consumer control. It may not become payload.
        controls = set(qualifiers)
        work = list(qualifiers)
        while work and len(controls) <= 64:
            for write in tx.writes.get(work.pop(), ()):
                if not write.sequential:
                    for node in _names(write.expr):
                        if node.symbol not in controls:
                            controls.add(node.symbol)
                            work.append(node.symbol)
        if len(controls) > 64:
            continue
        groups = defaultdict(list)
        for target in tx.fields:
            for write in tx.writes[target]:
                if (state, destination) in _state_paths(tx, write):
                    groups[_signature(tx, write)].append(write)
        for sites in list(groups.values())[:MAX_GROUPS]:
            if len(sites) > MAX_FIELDS:
                continue
            blocked = controls | invalid | {
                n.symbol for site in sites for test in site.path for n in _names(test.expr)
            }
            refs = [n for site in sites for n in _names(site.expr)
                    if n.symbol in tx.flags - blocked and src.text(n) == n.symbol.name]
            pins = tuple(dict.fromkeys(n.symbol for n in refs))
            if not 2 <= len(pins) <= MAX_FIELDS or not _shadow(tx, sites, pins, transition):
                continue
            names = tuple(
                f'aicflow_joint_{i}' for i in range(128)
                if all(f'aicflow_joint_{i}'.encode() not in data for data in src.files.values())
            )[:len(pins)]
            if len(names) != len(pins):
                continue
            needed = {*pins, *invalid, state, *qualifiers, *labels}
            proc = next((
                p for p in tx.clocked if p.parentScope == ast.Scope(tx.dut.body)
                and p.syntax and not p.syntax.attributes and src.text(p.syntax.keyword)
                and all(s.isDeclaredBefore(p) is True for s in needed)
            ), None)
            if proc is None:
                continue
            token = proc.syntax.keyword
            replacement = _clocked_capture(tx, gate, pins, names, token)
            if replacement:
                mapping = dict(zip(pins, names, strict=True))
                emit('joint-accept-capture', [(token, replacement),
                     *((n, mapping[n.symbol]) for n in refs)], [
                     'One existing FSM transition marks acceptance for all captured fields.',
                     'The fields are consumed in the destination state and each explains repeated mismatches.',
                ])


def _qualifier(tx, write, state, origin):
    if (state, origin) not in _state_paths(tx, write):
        return
    tail = write.path[-1]
    if tail.labels or not tail.positive or tail.owner.ifFalse is not None:
        return
    leaves = [bit_gate(t.expr, tx.flags) for t in conjuncts(tail) if arm(t) != (state, origin)]
    if not leaves or not all(leaves):
        return
    terms = frozenset().union(*leaves)
    if terms and tx.src.text(tail.expr):
        return tail, terms


def _gate_text(terms):
    ordered = sorted(terms, key=lambda pair: _source_order(pair[0]))
    return ' && '.join(symbol.name if p else f'!{symbol.name}' for symbol, p in ordered)


def _controls(tx, moves, emit):
    for state, origin, _, move in moves:
        if state not in tx.fields or not move.sequential:
            continue
        state_gate = _qualifier(tx, move, state, origin)
        if not state_gate:
            continue
        peers = []
        for target in tx.fields:
            if target == state:
                continue
            for write in tx.writes[target]:
                gate = _qualifier(tx, write, state, origin)
                if gate and _const(write.expr) is None:
                    peers.append((write, gate))
        if not peers or len(peers) >= MAX_FIELDS:
            continue
        action = [(move, state_gate), *peers]
        gates = {test.owner: terms for _, (test, terms) in action}
        # The shared event is formed from existing peer predicates in this state arm.
        combined = frozenset().union(*gates.values())
        if len(combined) != 2 or len({symbol for symbol, _ in combined}) != len(combined):
            continue
        changed = [(write, test) for write, (test, terms) in action if terms != combined]
        if not any(w == move for w, _ in changed) or len({t.owner for _, t in changed}) < 2:
            continue
        # Editing one branch may affect all actions dominated by that branch.
        # Require those actions to be represented in the same proposed transaction.
        touched = {test.owner for _, test in changed}
        real = [_assignment(stmt) for owner in touched for stmt in _sequence(owner.ifTrue)]
        if any(write is None or not write.isNonBlocking for write in real):
            continue
        registered = {w.expr for w, _ in changed}
        if {write.right for write in real} != registered:
            continue
        targets = tuple(dict.fromkeys(w.target for w, _ in changed))
        substitutions = {owner: combined - gates[owner] for owner in touched}
        if len(targets) >= 2 and tx.fit(targets, gates=substitutions):
            edit_tests = dict.fromkeys(test for _, test in changed)
            edits = [(test.expr, f'({tx.src.text(test.expr)}) && ({_gate_text(substitutions[test.owner])})')
                     for test in edit_tests]
            emit('joint-state-transfer-enable', edits, [
                'The transition and payload writes depart from the same source state.',
                'A shared event formed by their RTL predicates explains the state and payload traces.',
            ])


def _pipeline(tx, emit):
    banks = defaultdict(list)
    for dest, writes in tx.writes.items():
        updates = [w for w in writes if _const(w.expr) is None]
        if len(updates) != 1:
            continue
        write, = updates
        source = _net(write.expr)
        if (write.sequential and source is not None and source != dest
                and (source in tx.inputs or source in tx.writes)
                and _same(source.type, dest.type)):
            banks[write.process, _signature(tx, write)].append((source, dest))
    for bank in list(banks.values())[:MAX_GROUPS]:
        if not 2 <= len(bank) <= MAX_FIELDS:
            continue
        for pairs in (bank, [(dest, source) for source, dest in bank]):
            upstream, downstream = zip(*pairs)
            if len(set(upstream)) != len(bank) or set(upstream) & set(downstream):
                continue
            mapping = dict(pairs)
            consumers = defaultdict(list)
            for target in tx.fields:
                if target in upstream or target in downstream:
                    continue
                for write in tx.writes[target]:
                    used = {n.symbol for n in _names(write.expr)}
                    if used & mapping.keys() and not any(a in used and b in used for a,b in pairs):
                        consumers[_signature(tx, write)].append(write)
            for sites in list(consumers.values())[:MAX_GROUPS]:
                refs = [(w, n) for w in sites for n in _names(w.expr) if n.symbol in mapping]
                if len({n.symbol for _, n in refs}) < 2:
                    continue
                if not all(tx.src.text(n) == n.symbol.name and mapping[n.symbol].isDeclaredBefore(w.process)
                           for w, n in refs):
                    continue
                targets = tuple(dict.fromkeys(w.target for w in sites))
                swaps = {w: mapping for w in sites}
                if tx.fit(targets, swaps=swaps, stage=downstream):
                    emit('joint-pipeline-stage', [(n, mapping[n.symbol].name) for _, n in refs], [
                        'Affected lanes share a register stage and a transfer path.',
                        'Reconnecting the affected consumer lanes fits their observed fields.',
                    ])


def proposals(folder: Path, case: dict, trace: dict) -> list[dict]:
    """Offer bounded source-bound proposals for the caller to verify in RTL simulation."""
    if not trace.get('values') or trace['values'] == case['expected'] or not trace.get('probes'):
        return []
    if len(trace['values']) != len(case['expected']) or any(k not in trace for k in ('width', 'pins')):
        return []
    driver, compilation, dut = bind(folder.resolve(), case)
    src = Source(folder, case, driver)
    tx = Transaction(src, dut, case, trace)
    if not tx.fields:
        return []

    reasons = {}

    def emit(kind, replacements, why):
        if len(src.proposals) >= LIMIT or len(replacements) < 2:
            return
        before = len(src.proposals)
        src.emit(kind, replacements)
        if len(src.proposals) > before:
            reasons[next(reversed(src.proposals))] = why

    moves = list(_moves(tx))[:MAX_GROUPS]
    _captures(tx, moves, emit)
    _controls(tx, moves, emit)
    _pipeline(tx, emit)
    return [dict(row, reasons=reasons[key]) for key, row in src.proposals.items()]
