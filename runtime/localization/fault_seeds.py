"""Public-evidence seed selection, independent of task IDs and repair annotations."""

import re
from collections import defaultdict, deque

from runtime.hardware.graph_store import fixed_interval


def resolve_signal(graph, aliases, name):
    """Resolve exact hierarchy or unique suffix, preserving a fixed bit selection."""
    suffix = ""
    if name not in graph.nodes:
        match = re.fullmatch(r"(.+)(\[-?\d+(?::-?\d+)?\])", name)
        if match:
            name, suffix = match.groups()
    if name in graph.nodes:
        return name + suffix
    matches = [key for key, value in aliases.items() if name == value]
    if not matches:
        matches = [key for key in graph.nodes if key.endswith("." + name)]
    return matches[0] + suffix if len(matches) == 1 else None


ROLES = {
    "completion": ("done", "complete", "retire", "response", "resp", "ack", "error"),
    "progress": (
        "state",
        "phase",
        "busy",
        "pending",
        "wait",
        "outstanding",
        "count",
        "drain",
        "abort",
        "timeout",
    ),
    "handshake": ("valid", "ready", "request", "req", "grant", "accept", "push", "pop"),
    "data": ("data", "result", "payload", "addr", "address", "pointer", "ptr", "write", "read"),
    "control": (
        "enable",
        "reset",
        "rst",
        "mode",
        "select",
        "sel",
        "flush",
        "start",
        "launch",
        "stall",
        "hold",
        "full",
        "empty",
    ),
}


def role(name):
    words = re.split(r"[_\W]+", name.rsplit(".", 1)[-1].lower())
    return next(
        (group for group, terms in ROLES.items() if any(word in terms for word in words)), "other"
    )


def get_scope(name):
    return name.rsplit(".", 1)[0]


def producer_scopes(graph, seeds):
    """Follow a bounded cone from symptom ports to child owners, respecting bit selection."""
    scopes = set()
    for seed in seeds:
        base = seed if seed in graph.nodes else re.sub(r"\[-?\d+(?::-?\d+)?\]$", "", seed)
        if base not in graph.nodes:
            continue
        for edge in graph.ancestors(seed, 5):
            source = edge["source"]
            if edge["kind"] == "PORT" and graph.nodes.get(source, {}).get("direction") == "Out":
                scopes.add(get_scope(source))
    return scopes


def select_seeds(
    graph,
    failure,
    events,
    aliases,
    legacy,
    *,
    wave=None,
    time_fs=None,
    protocol_events=(),
    divergences=(),
    fsm_events=(),
    limit=24
):
    text = (failure["message"] + " " + (failure.get("tag") or "")).lower()
    before = [event for event in events if event["start_line"] <= failure["start_line"]]
    # The latest matching transaction carries public command/engine context.
    opcode = re.search(r"\bop\s*[= ]\s*(0x[0-9a-f]+)", text)
    recent = before[-32:]
    matching = [
        e
        for e in reversed(before)
        if "launch" in (e.get("tag") or "").lower() and (not opcode or opcode[1] in e["message"].lower())
    ]
    if matching:
        recent = [*recent, matching[0]]
    transaction = " ".join(e["message"] for e in recent).lower()
    tokens = set(re.findall(r"[a-z_][a-z0-9_]*", text))
    transaction_tokens = set(re.findall(r"[a-z_][a-z0-9_]*", transaction))
    timeout = bool(
        re.search(r"timeout|timed out|did not finish|deadlock|early.done|in flight|completion", text)
    )
    mismatch = bool(re.search(r"mismatch|expected|observed|data", text))
    reset = bool(re.search(r"reset|startup|initializ", text))
    priorities = (
        ("completion", "progress", "handshake", "control", "data")
        if timeout
        else (
            ("control", "handshake", "progress", "data", "completion")
            if reset
            else ("data", "handshake", "control", "progress", "completion") if mismatch else tuple(ROLES)
        )
    )
    rows = {}

    def add(name, when, strength, reason, group):
        name = resolve_signal(graph, aliases, name)
        if name is None:
            return
        key = (name, when)
        if key not in rows or strength > rows[key]["strength"]:
            rows[key] = {
                "signal": name,
                "time_fs": when,
                "strength": strength,
                "reason": reason,
                "group": group,
            }

    for name in failure.get("related_signals", []):
        add(name, time_fs, 1.0, "explicit failure signal", "assertion")
    # Qualified signal names appearing in assertion or diagnostic messages.
    for name in re.findall(r"[\w$]+(?:\.[\w$]+)+(?:\[\d+\])?", failure["message"]):
        add(name, time_fs, 1.0, "hierarchical failure reference", "assertion")
    for index, name in enumerate(legacy[:6]):
        add(name, time_fs, 0.85 - 0.035 * index, "public failure symptom and producer", "symptom")
    owners = producer_scopes(graph, legacy[:4])
    # Public RTL-instance transition log can identify active control scopes.
    instances = {row["id"] for row in graph.constructs if row["kind"] == "INSTANCE"}
    transitions = set()
    for event in recent:
        instance = re.search(r"\binstance=([\w.\[\]$]+)", event["message"])
        if instance:
            suffix = instance[1].split(".", 1)[-1]
            matches = [name for name in instances if name.endswith("." + suffix)]
            if len(matches) == 1:
                transitions.add(matches[0])
    eligible_events = [
        event
        for event in protocol_events
        if "VIOLATION" in event["type"] and (time_fs is None or event["time_fs"] <= time_fs)
    ]
    for event in eligible_events[:3]:
        for name in event["signals"][:5]:
            add(name, event["time_fs"], 0.98, "observed protocol violation", "protocol")
    # A recent unfinished handshake is context, not proof of a protocol fault.
    stalled = [
        event
        for event in protocol_events
        if event["type"] == "STALL" and (time_fs is None or event["time_fs"] <= time_fs)
    ]
    if stalled and timeout:
        for name in stalled[-1]["signals"][:3]:
            add(name, stalled[-1]["time_fs"], 0.72, "observed backpressure before failure", "protocol")
    relevant_fsm = [
        event
        for event in fsm_events
        if not owners or any(event["signal"].startswith(scope + ".") for scope in owners | transitions)
    ]
    for event in relevant_fsm[:4]:
        add(event["signal"], event["time_fs"], 0.78, "last observed FSM transition", "fsm")
    for event in divergences[:4]:
        add(
            event["signal"],
            event.get("time_fs", time_fs),
            0.99,
            "first aligned waveform divergence",
            "divergence",
        )
    # Select across roles so one wide interface cannot occupy all seed slots.
    buckets = defaultdict(list)
    for name, node in graph.nodes.items():
        if node.get("kind") not in {"SIGNAL", "PORT", "MEMORY"}:
            continue
        leaf = name.rsplit(".", 1)[-1].lower()
        group = role(name)
        words = set(re.split(r"[_\W]+", leaf))
        owner = any(name.startswith(scope + ".") for scope in owners)
        active_scope = any(name.startswith(scope + ".") for scope in transitions)
        lexical = 2 if leaf in tokens else len(words & tokens)
        transaction_match = bool(
            words
            & transaction_tokens - {"op", "eng", "code", "error", "module", "instance", "from", "to"}
        )
        output = node.get("direction") == "Out"
        if group == "other" or not (owner or active_scope or lexical or output):
            continue
        strength = (
            0.25 + 0.08 * (len(priorities) - priorities.index(group)) if group in priorities else 0.25
        )
        strength += (
            0.18 * owner
            + 0.14 * active_scope
            + 0.12 * bool(lexical)
            + 0.05 * transaction_match
            + 0.06 * output
        )
        strength += 0.05 * bool(node.get("register"))
        if wave and time_fs is not None:
            actual = aliases.get(name, name)
            try:
                val = wave.value(actual, time_fs)
                if val is not None and set(val) <= {"0", "1"}:
                    strength += 0.04
            except KeyError:
                pass
        buckets[group].append((-min(0.84, strength), name))
    base = sorted(
        rows.values(), key=lambda row: (-row["strength"], row["signal"], row["time_fs"] or -1)
    )[:limit]
    chosen = {(r["signal"], r["time_fs"]) for r in base}
    # Round-robin role and owner scope diversity with a deterministic lexical tie-break.
    for group in buckets:
        buckets[group].sort()
    scope_counts = defaultdict(int)
    while len(base) < limit:
        changed = False
        for group in priorities:
            choices = [
                (score + 0.04 * scope_counts[get_scope(name)], score, name)
                for score, name in buckets[group]
                if (name, time_fs) not in chosen
            ]
            if not choices:
                continue
            _, score, name = min(choices)
            base.append(
                {
                    "signal": name,
                    "time_fs": time_fs,
                    "strength": -score,
                    "reason": "transaction/role/producer scope evidence",
                    "group": group,
                }
            )
            chosen.add((name, time_fs))
            scope_counts[get_scope(name)] += 1
            changed = True
            if len(base) >= limit:
                break
        if not changed:
            break
    return base


def waveform_projection(graph, aliases, seeds, *, limit=96):
    """Bound extra public VCD projection to seeds and their nearby controls."""
    candidates = {}

    def consider(name, priority):
        actual = aliases.get(name)
        if actual is None:
            match = re.fullmatch(r"(.+)(\[-?\d+(?::-?\d+)?\])", name)
            actual = aliases.get(match[1], match[1]) + match[2] if match else name
        candidates[actual] = max(priority, candidates.get(actual, 0.0))

    for record in seeds:
        signal = record["signal"]
        consider(signal, 3 + record["strength"])
        for edge in graph.ancestors(signal, 2):
            name = edge["source"]
            node = graph.nodes.get(name, {})
            if node.get("kind") not in {"SIGNAL", "PORT"}:
                continue
            priority = (
                2 if edge["kind"] in {"CONTROL", "RESET", "ENABLE"} or node.get("fsm_candidate") else 1
            )
            consider(name, priority + record["strength"])
            for clock in edge.get("clocks", []):
                consider(clock["signal"], 2 + record["strength"])
    return [name for name, _ in sorted(candidates.items(), key=lambda pair: (-pair[1], pair[0]))[:limit]]


def observed_fsm_transitions(graph, wave, aliases, time_fs):
    """Latest known state transition per projected FSM, without inferring intent."""
    if not wave or time_fs is None:
        return []
    result = []
    for name, node in graph.nodes.items():
        if not node.get("fsm_candidate"):
            continue
        actual = aliases.get(name, name)
        try:
            changes = wave.transitions(actual, end_fs=time_fs)
        except KeyError:
            continue
        for (previous_time, previous), (time, value) in reversed(list(zip(changes, changes[1:]))):
            if set(previous + value) <= {"0", "1"} and previous != value:
                result.append(
                    {
                        "signal": name,
                        "wave_signal": actual,
                        "time_fs": time,
                        "previous_time_fs": previous_time,
                        "before": previous,
                        "after": value,
                        "type": "FSM_TRANSITION",
                    }
                )
                break
    return sorted(result, key=lambda item: (-item["time_fs"], item["signal"]))
