"""Single-domain, global read-drain check using a trusted public role map.

Each event is a synchronous pulse. An ID names at most one live read. A
confirmed cancellation ends its epoch only under an explicit exception.
An output-driver citation localizes the observed interface, not a root cause.
"""
from runtime.localization.ranking_forensics import key
from tools.v12.contracts import CONDITION, EXCEPTION, enabled, parse, sentences

_FLAGS = ("accept", "retire", "cancel", "complete")
_IDS = ("accept_id", "retire_id", "cancel_id")
_ROLES = ("reset", *_FLAGS, *_IDS)


def _reject(reason, status="INSUFFICIENT"):
    return {"status": status, "reason": reason, "promote": False, "events": [],
            "spans": [], "evidence": {}}


def _contract(debug, interface):
    path = "design_spec.md"
    if path not in debug.challenge["inputs"] or not isinstance(interface, str):
        return None
    text = debug.store.public_path(path).read_text(errors="strict")
    # The finite-language parser cannot resolve cross-sentence qualifications
    # or an arbitrary "when" predicate. Require a self-contained rule.
    parts = list(sentences(text))
    if len(parts) != 1 or CONDITION.search(EXCEPTION.sub("", parts[0][1])):
        return None
    clauses = [r for r in parse(text, path) if r["family"] == "drain"]
    # A role map for an unrelated interface cannot resolve a global ambiguity.
    if len(clauses) != 1 or clauses[0]["scope"]["interface"] != interface.lower():
        return None
    record = clauses[0]
    if enabled(record):
        return record
    # Resolve this one exception dynamically against confirmed cancel pulses.
    if record["exceptions"] == ["cancellation_confirmed"] and enabled({**record, "exceptions": []}):
        return record
    return None


def _bindings(debug, bindings):
    domain, roles = bindings.get("domain"), bindings.get("signals")
    if (not isinstance(domain, str) or set(debug.clocks.domains) != {domain}
            or bindings.get("reset_active") not in ("0", "1")
            or not isinstance(roles, dict) or set(roles) != set(_ROLES)
            or not all(isinstance(v, str) for v in roles.values())):
        return None
    top = debug.config["compile"]["top"]
    # The configured clock may be either an RTL name or a VCD name.
    # ClockMapper has already normalized it into the VCD namespace.
    actual = debug.clocks.domains[domain]["signal"]
    candidates = {name for name, alias in debug.aliases.items() if alias == actual}
    if actual in debug.graph.nodes and actual not in debug.aliases:
        candidates.add(actual)
    if len(candidates) != 1:
        return None
    signals = {**roles, "clock": candidates.pop()}
    if len(set(signals.values())) != len(signals):
        return None
    names = {role: debug.aliases.get(name, name) for role, name in signals.items()}
    if (len(set(names.values())) != len(names) or len({v.rpartition(".")[0] for v in names.values()}) != 1
            or names["clock"] != actual):
        return None
    id_widths = set()
    for role, name in signals.items():
        node = debug.graph.nodes.get(name, {})
        trace = debug.wave.signals.get(names[role])
        if (name.rpartition(".")[0] != top or node.get("kind") != "PORT"
                or trace is None or node.get("width") != trace.width):
            return None
        if any(src != name and alias == names[role] for src, alias in debug.aliases.items()):
            return None
        if role in _IDS:
            id_widths.add(trace.width)
        elif trace.width != 1:
            return None
        if role in ("clock", "reset") and node["direction"] != "In":
            return None
    if len(id_widths) != 1 or debug.graph.nodes[roles["complete"]]["direction"] != "Out":
        return None
    return names


def _driver(debug, signal):
    # Do not guess which branch or procedural write was active.
    constructs = debug.graph.constructs
    writes = [a for a in constructs if a["kind"] == "ASSIGNMENT" and signal in a["targets"]]
    if len(writes) != 1 or any(
            e["target"] == signal and e["kind"] in {"PORT", "UNKNOWN"}
            for e in debug.graph.edges):
        return None
    row = writes[0]
    if (row["process"] is None or constructs[row["process"]]["kind"] != "CONTINUOUS_ASSIGN"
            or row["guards"] or row["targets"] != [signal] or not row["source"]
            or "source/" + row["source"]["path"] not in debug.challenge["inputs"]):
        return None
    return row["source"]


def _samples(debug, names, domain, reset_active, allow_cancel):
    """Track only the last synchronized reset epoch through the failure cutoff."""
    cutoff, wave = debug.time_fs, debug.wave
    if any(t <= cutoff for t in debug.clocks.uncertain[domain]):
        return _reject("UNKNOWN_CLOCK")
    pending = {}
    invalid, violation, checked = "NO_OBSERVED_RESET", None, 0
    history = []
    for t in debug.clocks.edges[domain]:
        if t > cutoff:
            break
        reset = wave.value(names["reset"], t, before=True)
        if reset == reset_active:
            pending.clear()
            invalid, violation, checked = None, None, 0
            history = [(t, ("reset",))]
            continue
        if reset not in ("0", "1"):
            invalid = "UNKNOWN_RESET"
        if invalid:
            continue
        values = {role: wave.value(names[role], t, before=True) for role in _FLAGS}
        if any(v not in ("0", "1") for v in values.values()):
            invalid = "UNKNOWN_EVENT"
            continue
        ids = {role: wave.value(names[role + "_id"], t, before=True)
               for role in ("accept", "retire", "cancel") if values[role] == "1"}
        if any(not s or set(s) - {"0", "1"} for s in ids.values()):
            invalid = "UNKNOWN_ID"
            continue
        history.append((t, ("reset", *_FLAGS, *(role + "_id" for role in ids))))
        if len(set(ids.values())) != len(ids) or ("accept" in ids and ids["accept"] in pending):
            invalid = "AMBIGUOUS_ID_REUSE"
            continue
        if "cancel" in ids and not allow_cancel:
            invalid = "UNSPECIFIED_CANCELLATION"
            continue
        if any(ids[r] not in pending for r in ("retire", "cancel") if r in ids):
            invalid = "UNMATCHED_TERMINAL"
            continue
        for role in ("retire", "cancel"):
            if role in ids:
                del pending[ids[role]]
        if values["complete"] == "1":
            if "accept" in ids:
                invalid = "AMBIGUOUS_COMPLETION_BOUNDARY"
                continue
            checked += 1
            if pending and violation is None:
                violation = (t, dict(pending), len(history))
        elif "accept" in ids:
            pending[ids["accept"]] = t
    if invalid or not checked:
        return _reject(invalid or "NO_COMPLETION")
    if violation is None:
        return _reject("NO_OUTSTANDING_READ_AT_COMPLETION", "NO_VIOLATION")
    time, live, count = violation
    citations = []
    for edge, roles in history[:count]:
        for role in ("clock", *roles):
            name, before = names[role], role != "clock"
            span = wave.citation(name, edge, before=before)
            if not span:
                return _reject("UNCITABLE_SAMPLE")
            identifier = debug.store.register_reference({
                "path": debug.config["waveform"]["path"], "sha256": wave.sha256,
                "start_line": span[0], "end_line": span[1]})
            citations.append({"role": role, "signal": name, "time_fs": edge, "before": before,
                              "value": wave.value(name, edge, before=before), "id": identifier})
    return {"status": "VIOLATION", "reason": "OUTSTANDING_READ_AT_COMPLETION",
            "evidence": {"reset_fs": history[0][0], "trace_time_fs": time,
                         "pending_since_fs": live, "samples": citations}}


def verify(debug, bindings):
    """Return exact support suitable for the existing stable promotion API.

    Bindings come from the trusted public interface configuration. No binding
    is guessed from a signal spelling or from a failure's expected result.
    """
    if not isinstance(bindings, dict):
        return _reject("INVALID_ROLE_MAP", "UNBOUND")
    contract = _contract(debug, bindings.get("interface"))
    if not contract:
        return _reject("NO_UNAMBIGUOUS_DRAIN_CONTRACT", "UNBOUND")
    if debug.wave is None or debug.time_fs is None:
        return _reject("NO_OBSERVATION")
    names = _bindings(debug, bindings)
    if not names:
        return _reject("INVALID_ROLE_MAP", "UNBOUND")
    result = _samples(debug, names, bindings["domain"], bindings["reset_active"],
                      bool(contract["exceptions"]))
    if result["status"] != "VIOLATION":
        return result
    signal = bindings["signals"]["complete"]
    source = _driver(debug, signal)
    spec = contract["source"]
    proof = result["evidence"]
    proof["evidence_id"] = debug.store.add_span(spec["document_id"], spec["start_line"], spec["end_line"])
    result.update(events=[], promote=False, spans=[])
    if not source or key(source) not in {key(r) for r in debug.ranking}:
        result["reason"] = "NO_UNIQUE_CITABLE_DRIVER_IN_POOL"
        return result
    proof["driver_id"] = debug.store.add_span("source/" + source["path"], source["start_line"], source["end_line"])
    event = {**source, "family": "drain", "signal": signal, "priority": 0,
             "basis": "public obligation", "event_id": debug.failure["event_id"],
             "evidence_id": proof["evidence_id"], "trace_time_fs": proof["trace_time_fs"]}
    return {**result, "promote": True, "events": [event], "spans": [source]}
