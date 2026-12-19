"""Bounded backward slicing over elaborated dependencies and observed clock edges."""
from collections import defaultdict, deque
from runtime.hardware.graph_store import fixed_interval


def overlap(a, b):
    a, b = fixed_interval(a), fixed_interval(b)
    return a is None or b is None or (a[0] <= b[1] and b[0] <= a[1])


def truth(value):
    if value is None:
        return None
    if "1" in value:
        return True
    return False if set(value) <= {"0"} else None


def selected_name(name, select):
    if not select:
        return name
    interval = fixed_interval(select)
    if interval is None:
        return None
    if select["kind"] == "element":
        return f"{name}[{interval[0]}]"
    return f"{name}[{interval[1]}:{interval[0]}]"


class TemporalSlicer:
    def __init__(self, graph, wave=None, clocks=None, aliases=None):
        self.graph, self.wave, self.clocks = graph, wave, clocks
        self.aliases = aliases or {}
        self.incoming = defaultdict(list)
        self.assignments = defaultdict(list)
        for edge in graph.edges:
            self.incoming[edge["target"]].append(edge)
        for assignment in graph.constructs:
            if assignment["kind"] == "ASSIGNMENT" and "target_accesses" in assignment:
                for target, selection in assignment["target_accesses"]:
                    self.assignments[target].append((assignment, selection))

    def value(self, signal, selection, time, before):
        if self.wave is None or time is None:
            return None
        name = selected_name(self.aliases.get(signal, signal), selection)
        try:
            return self.wave.value(name, time, before=before) if name else None
        except KeyError:
            return None

    def evaluate(self, expr, time, *, before=True):
        if expr is None:
            return None
        if "signal" in expr:
            return self.value(expr["signal"], expr.get("select"), time, before)
        if "constant" in expr:
            return expr["constant"]
        values = [self.evaluate(arg, time, before=before) for arg in expr["args"]]
        operation = expr["op"]
        bools = [truth(v) for v in values]
        result = None
        if operation == "Resize":
            value = values[0]
            if value is None:
                return None
            pad = value[0] if expr["signed"] else "0"
            return value.rjust(expr["width"], pad)[-expr["width"]:]
        if operation == "CaseMatch":
            if values[0] is None:
                return None
            if values[0] in values[1:]:
                return "1"
            return None if None in values[1:] else "0"
        if operation == "LogicalNot":
            result = None if bools[0] is None else not bools[0]
        elif operation == "LogicalAnd":
            result = False if False in bools else True if all(x is True for x in bools) else None
        elif operation == "LogicalOr":
            result = True if True in bools else False if all(x is False for x in bools) else None
        elif all(v is not None for v in values):
            if operation.startswith("Case") or all(set(v) <= {"0", "1"} for v in values):
                result = values[0] == values[1]
                if operation in {"Inequality", "CaseInequality"}:
                    result = not result
        return None if result is None else "1" if result else "0"

    def assignment_active(self, assignment, time, before=True):
        outcomes = []
        for guard in assignment["guards"]:
            value = truth(self.evaluate(guard["expression"], time, before=before))
            polarity = guard["polarity"]
            outcomes.append(None if value is None or polarity is None else value == polarity)
        if False in outcomes:
            return False
        return None if None in outcomes else True

    def trigger(self, assignment, time, before):
        if not self.clocks or time is None:
            return None, None, "clock unavailable", True
        triggers, mapped_domains = [], set()
        for trigger in assignment["clocks"]:
            name = self.aliases.get(trigger["signal"], trigger["signal"])
            def same_clock(observed):
                if observed == name:
                    return True
                # A shared VCD ID is an explicit simulator alias, unlike
                # two unrelated clocks that merely share a period.
                left = self.wave.signals.get(observed)
                right = self.wave.signals.get(name)
                return left is not None and right is not None and left.code == right.code
            mapping = [domain for domain, config in self.clocks.domains.items()
                       if same_clock(config["signal"]) and config.get("edge", "posedge").lower() == trigger["edge"].lower()]
            if len(mapping) == 1:
                domain = mapping[0]
                mapped_domains.add(domain)
                edge = self.clocks.last_edge(domain, time, before=before)
                if any(t <= time for t in self.clocks.uncertain[domain]):
                    return None, domain, "uncertain clock transitions", True
                if edge is not None:
                    triggers.append((edge, domain, True))
            elif len(mapping) == 0 and trigger["edge"] in {"PosEdge", "NegEdge"}:
                # Asynchronous edge, e.g. reset. Resolve only when the signal
                # is observed and known throughout the capture.
                try:
                    changes = self.wave.transitions(name, end_fs=time)
                except KeyError:
                    return None, None, "unobserved asynchronous trigger", True
                old = self.wave.value(name, self.wave.start_fs, before=True)
                expected = ("0", "1") if trigger["edge"] == "PosEdge" else ("1", "0")
                for index, (edge, value) in enumerate(changes):
                    if (edge == time and before):
                        break
                    if (old, value) == expected:
                        triggers.append((edge, None, False))
                    elif (old is not None or index > 0) and (old not in {"0", "1"} or value not in {"0", "1"}):
                        return None, None, "uncertain asynchronous trigger", True
                    old = value
            else:
                return None, None, "unresolved trigger", True
        if len(mapped_domains) != 1 or not triggers:
            return None, None, "unresolved clock or multiple domains", True
        edge, domain, sample_before = max(triggers, key=lambda item: item[0])
        latest = [x for x in triggers if x[0] == edge]
        if len(latest) != 1:
            return None, None, "coincident asynchronous trigger", True
        if not sample_before:
            return edge, None, "asynchronous update; delta order unknown", False
        return edge, domain, None, True

    def slice(self, signal, time_fs=None, *, selection=None, max_depth=12, max_nodes=1000, max_edges=5000):
        if signal not in self.graph.nodes:
            import re
            match = re.fullmatch(r"(.+)\[(-?\d+)(?::(-?\d+))?\]", signal)
            if match and match[1] in self.graph.nodes and selection is None:
                signal = match[1]
                selection = {"kind": "Simple", "left": match[2], "right": match[3] or match[2]}
        if signal not in self.graph.nodes or min(max_depth, max_nodes, max_edges) < 1:
            raise ValueError("invalid slice seed or bounds")
        nodes, arcs, locations = {}, [], {}
        pending = deque([(signal, selection, time_fs, False, None, 0)])
        scheduled = set()
        truncated = False

        def identity(name, sel, time, before, domain):
            import json
            return (name, json.dumps(sel, sort_keys=True), time, before, domain)

        def put(name, sel, time, before, domain, depth):
            key = identity(name, sel, time, before, domain)
            if key not in scheduled:
                if len(scheduled) >= max_nodes:
                    return None
                scheduled.add(key)
                pending.append((name, sel, time, before, domain, depth))
            return key

        scheduled.add(identity(signal, selection, time_fs, False, None))
        while pending:
            name, sel, time, before, domain, depth = pending.popleft()
            key = identity(name, sel, time, before, domain)
            nodes[key] = {"signal": name, "select": sel, "time_fs": time, "before": before, "domain": domain,
                          "cycle": self.clocks.cycle(domain, time, before=before) if self.clocks and domain and time is not None else None,
                          "value": self.value(name, sel, time, before), "depth": depth}
            if depth >= max_depth:
                truncated = True
                continue

            def add(src, source_select, source_time, source_before, source_domain, kind, location, reason, uncertain=False):
                nonlocal truncated
                if len(arcs) >= max_edges:
                    truncated = True
                    return
                source_key = put(src, source_select, source_time, source_before, source_domain, depth+1)
                if source_key is None:
                    truncated = True
                    return
                arcs.append({"source": source_key, "target": key, "kind": kind,
                             "location": location, "reason": reason, "uncertain": uncertain})
                if location:
                    loc_key = (location["path"], location["start_line"], location["end_line"])
                    row = locations.setdefault(loc_key, {**location, "depth": depth, "reasons": [],
                                                         "signals": [], "kinds": [], "temporal": False, "uncertain": False})
                    row["depth"] = min(row["depth"], depth)
                    row["temporal"] |= source_time is not None and not uncertain and kind in {"SEQUENTIAL", "HOLD", "CONSTANT_WRITE"}
                    if kind not in row["kinds"]:
                        row["kinds"].append(kind)
                    row["uncertain"] |= uncertain
                    if reason not in row["reasons"]:
                        row["reasons"].append(reason)
                    for item in (src, name):
                        if item not in row["signals"]:
                            row["signals"].append(item)

            assignments = [(a, s) for a, s in self.assignments[name] if overlap(s, sel)]
            sequential = [(a, s) for a, s in assignments if a["sequential"]]
            handled = {a["id"] for a, _ in sequential}
            active_states = []
            for assignment, target_sel in sequential:
                edge, source_domain, uncertainty, sample_before = self.trigger(assignment, time, before)
                # Crossing an independently clocked register is conservative:
                # the previous observed source edge is known, CDC ordering is not.
                if domain and source_domain and domain != source_domain:
                    uncertainty = "cross-clock dependency; CDC ordering unknown"
                active = self.assignment_active(assignment, edge, sample_before) if edge is not None else None
                active_states.append((active, edge, source_domain, assignment, target_sel))
                for guard in assignment["guards"]:
                    for source, select in guard["reads"]:
                        add(source, select, edge, sample_before, source_domain, "CONTROL", assignment["source"],
                            "sampled update condition", active is None or uncertainty is not None)
                if active is not False:
                    for source, select in assignment["reads"]:
                        kind = "MEMORY" if self.graph.nodes.get(source, {}).get("kind") == "MEMORY" else "SEQUENTIAL"
                        add(source, select, edge if kind != "MEMORY" else None, True, source_domain, kind,
                            assignment["source"], uncertainty or ("possible write" if active is None else "active write"),
                            uncertainty is not None or active is None or kind == "MEMORY")
                    if not assignment["reads"] and assignment["source"]:
                        add("<constant-or-unresolved>", None, edge, True, source_domain, "CONSTANT_WRITE", assignment["source"],
                            "constant or unresolved write", active is None or uncertainty is not None)
            # Hold is proven only when every candidate write for this range is inactive.
            def covers(state):
                active, _, _, _, written = state
                if active is not True:
                    return False
                if written is None:
                    return True
                wanted, actual = fixed_interval(sel), fixed_interval(written)
                return wanted is not None and actual is not None and actual[0] <= wanted[0] <= wanted[1] <= actual[1]
            if active_states and not any(covers(state) for state in active_states):
                proven = all(s[0] is False for s in active_states)
                for active, edge, source_domain, assignment, _ in active_states:
                    add(name, sel, edge, True, source_domain, "HOLD", assignment["source"],
                        "all write conditions inactive" if proven else "possible hold",
                        not proven)
            for edge in self.incoming[name]:
                if edge.get("assignment") in handled or not overlap(edge.get("target_select"), sel):
                    continue
                kind = edge["kind"]
                uncertain = kind in {"UNKNOWN", "MEMORY", "SEQUENTIAL"}
                # Legacy graph edges lack assignment metadata. Preserve unknown timing.
                if kind == "DATA" and sequential:
                    continue
                add(edge["source"], edge.get("source_select"), None if uncertain else time, before, domain,
                    kind, edge.get("location"), "unresolved timing or driver" if uncertain else "static dependency", uncertain)
        return {"seed": {"signal": signal, "time_fs": time_fs, "select": selection},
                "nodes": list(nodes.values()), "edges": arcs, "locations": list(locations.values()),
                "truncated": truncated, "waveform_sha256": self.wave.sha256 if self.wave else None}
