"""Bind structured obligations to existing hardware observations, never legacy text triggers."""
from runtime.localization.obligation_trace import Observation, enum_constants, project, roles
from runtime.localization.ranking_forensics import key
from tools.v12.contracts import enabled, parse


def observe_contracts(debug, pool, *, original_projection=False):
    path = "design_spec.md"
    if path not in debug.challenge["inputs"]:
        return [], [], {"status": "NO_PUBLIC_SPEC"}
    contracts = parse(debug.store.public_path(path).read_text(errors="replace"), path)
    refs = {}
    # Explicit named scopes need a verified public binding; these records
    # cannot be interpreted as a whole-design obligation.
    for record in contracts:
        if enabled(record) and not record["scope"]["explicit"]:
            source = record["source"]
            refs[record["family"]] = debug.store.add_span(path, source["start_line"], source["end_line"])
    if not refs or not debug.wave or debug.time_fs is None:
        return contracts, [], {"status": "NO_BOUND_DYNAMIC_OBSERVATION", "families": sorted(refs)}
    groups = roles(debug)
    if original_projection:
        wave, status, count = debug.wave, "ORIGINAL", len(debug.wave.signals)
    else:
        wave, status, count = project(debug, set(refs), groups)
    constants = enum_constants(debug) if "residency" in refs else {}
    observation = Observation(debug, wave, groups, refs, constants)
    observation.pool = set(map(key, pool))
    for family in sorted(refs):
        getattr(observation, family)()
    events = observation.events
    for record in contracts:
        supported = [e for e in events if e["family"] == record["family"] and e["evidence_id"] == refs.get(record["family"])]
        if enabled(record) and supported:
            record.update(binding_status="BOUND", witness_status="SUPPORTED", promote=True)
    return contracts, events, {"status": status, "signal_requests": count, "families": sorted(refs)}
