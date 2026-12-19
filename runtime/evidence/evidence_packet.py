"""Compose a bounded public evidence packet from deterministic analysis."""
from runtime.evidence.context_budget import item_id, select, LEVEL_BUDGETS, cost
from runtime.evidence.log_compactor import FAILURES


def candidate(kind, payload, utility, *, identifier=None, mandatory=False, features=()):
    return {"id": identifier or item_id(kind, payload), "kind": kind, "content": payload,
            "utility": utility, "mandatory": mandatory, "features": list(features)}


def build_candidates(store, ranking, protocol_events, *, spec_path="design_spec.md"):
    failures = [event for event in store.events if event["event_type"] in FAILURES]
    if not failures:
        raise ValueError("public failure log has no classified failure")
    # One mandatory first failure per distinct checker/signature, represented
    # by the precise ID and a short observed excerpt. Repeated events remain
    # available to the trusted query service.
    from runtime.evidence.failure_signature import signature
    groups = {}
    for event in failures:
        groups.setdefault(signature(event), event)
    first = failures[0]
    result = []
    for event in groups.values():
        result.append(candidate("FAILURE", {"event_id": event["event_id"], "type": event["event_type"],
                                            "tag": event["tag"], "message": event["message"][:150],
                                            "time_ns": event["time_ns"]},
                                1 if event is first else .85, identifier=event["event_id"], mandatory=True))
    if (store.root / spec_path).is_file():
        lines = store.public_path(spec_path).read_text(errors="replace").splitlines()
        if lines:
            # First nonempty specification block is mandatory; all remaining
            # chunks are indexed for retrieval with precise source IDs.
            for start in range(0, len(lines), 8):
                end = min(start + 8, len(lines))
                identifier = store.add_span(spec_path, start+1, end)
                snippet = store.resolve(identifier)
                if start == 0 and len(snippet["excerpt"]) > 320:
                    snippet = {**snippet, "excerpt": snippet["excerpt"][:320], "display_truncated": True}
                result.append(candidate("SPEC", snippet, .8, identifier=identifier, mandatory=start == 0,
                                        features=[spec_path]))
    # Compact grouped log context, including the last transaction before
    # failure. A group is anchored to an actual event rather than invented text.
    from runtime.evidence.log_compactor import compact
    by_id = {event["event_id"]: event for event in store.events}
    grouped = compact(store)["groups"]
    def proximity(group):
        last = by_id[group["last_id"]]
        first_event = group["first"]
        return (last["start_line"] > first["start_line"],
                min(abs(last["start_line"]-first["start_line"]),abs(first_event["start_line"]-first["start_line"])),
                last["start_line"])
    # Preserve the full indexed log and failure groups; bound optional context
    # by proximity to the observable failure.
    optional = [group for group in grouped if by_id[group["last_id"]]["event_type"] not in FAILURES]
    for group in sorted(optional,key=proximity)[:32]:
        event = by_id[group["last_id"]]
        if event["event_type"] in FAILURES:
            continue
        payload = {"event_id": event["event_id"], "tag": event["tag"],
                   "type": event["event_type"], "message": event["message"][:300],
                   "time_ns": event["time_ns"], "occurrences": group["occurrences"],
                   "first_event_id": group["first"]["event_id"]}
        result.append(candidate("LOG_CONTEXT", payload, .9 if event["start_line"] < first["start_line"] else .5,
                                identifier=event["event_id"], features=[str(event["tag"])]))
    result.extend(rtl_candidates(store,ranking))
    for event in protocol_events:
        if "VIOLATION" in event["type"]:
            result.append(candidate("WAVE", event, .95, features=event["signals"]))
    return result



def rtl_candidates(store,ranking):
    result = []
    indexed = set()
    for row in ranking:
        path = "source/" + row["path"]
        try:
            # Limit long AST constructs to line chunks. Remaining text stays
            # accessible on demand through exact source spans.
            start = row["start_line"]
            end = min(row["end_line"], start + 15)
            identifier = store.add_span(path, start, end)
            span = store.resolve(identifier)
        except (ValueError, OSError):
            continue
        if identifier in indexed:
            continue
        indexed.add(identifier)
        payload = {"citation": span, "rank": row["rank"], "score": row["score"], "reasons": row["reasons"][:4]}
        traces = row.get("ranking_features", {}).get("traces", {})
        if traces:
            payload["traces"] = {kind: {field: trace[field] for field in
                ("signal","basis","event_id","evidence_id","mask_evidence_id","binding_evidence_id","trace_time_fs","uncertain")
                if field in trace} for kind, trace in traces.items()}
        result.append(candidate("RTL", payload, row["score"] * (1 + 1/(1+row["rank"]/8)), identifier=identifier,
                                features=[*row["signals"][:8], path]))
    return result

def packet(candidates, level, *, already=(), budget=None, ranked_head=False, evidence_mode="E0", ranking=(), groups=None, prior_ranges=()):
    if level not in LEVEL_BUDGETS:
        raise ValueError("invalid evidence level")
    limit=LEVEL_BUDGETS[level] if budget is None else budget
    if evidence_mode != "E0":
        from runtime.evidence.selection_modes import select_mode
        return select_mode(candidates,limit,already,evidence_mode,ranking=ranking,groups=groups,prior_ranges=prior_ranges)
    if ranked_head and level in {"L1","L2"}:
        # Reserve a bounded first-pass share for up to five high-ranked RTL
        # excerpts. Fill the remaining budget using the existing redundancy-
        # aware selector, and release unused capacity when RTL is unavailable.
        mandatory=[item for item in candidates if item['mandatory'] and item['id'] not in already
                   and item_id(item['kind'],item['content']) not in already]
        rtl=sorted((item for item in candidates if item['kind']=='RTL' and item['id'] not in already
                    and item_id(item['kind'],item['content']) not in already),key=lambda item:item['content']['rank'])
        used=cost(mandatory)+256
        promoted=set()
        for item in rtl[:5]:
            amount=cost(item)+1
            if used+amount<=limit and sum(cost(row)+1 for row in rtl[:5] if row['id'] in promoted)+amount<=limit*.6:
                promoted.add(item['id']);used+=amount
        candidates=[{**item,'mandatory':True} if item['id'] in promoted else item for item in candidates]
    return select(candidates,limit,already=already)
