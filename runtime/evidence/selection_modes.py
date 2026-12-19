"""Fixed-budget evidence priorities over the same exact citation candidates."""

from collections import Counter
from runtime.evidence.context_budget import cost, item_id, select

MODES = {f"E{i}" for i in range(5)} | {"E4-trace"}


def covered_lines(item):
    citation = item["content"]["citation"]
    return {(citation["path"], line) for line in range(citation["start_line"], citation["end_line"] + 1)}


def select_mode(candidates, budget, already, mode, *, ranking=(), groups=None, prior_ranges=()):
    if mode not in MODES - {"E0"}:
        raise ValueError("unknown evidence mode")
    available = [
        i
        for i in candidates
        if i["id"] not in already and item_id(i["kind"], i["content"]) not in already
    ]
    mandatory = [i for i in available if i["mandatory"]]
    rtl = [i for i in available if i["kind"] == "RTL" and not i["mandatory"]]
    if not rtl:
        return select(candidates, budget, already=already)
    by_rank = {row["rank"]: row for row in ranking}
    groups = groups or {}

    def group(item):
        row = by_rank.get(item["content"]["rank"])
        citation = item["content"]["citation"]
        if row:
            owners = groups.get((row["path"], row["start_line"], row["end_line"]), [])
            if owners:
                return tuple(
                    sorted(
                        {
                            str(x["process"] if x["process"] is not None else x["assignment"])
                            for x in owners
                        }
                    )
                )
        return (citation["path"],)

    selected_ids = set()
    selected_ranges = {
        (path, line) for path, start, end in prior_ranges for line in range(start, end + 1)
    }
    counts = Counter()
    sizes = {i["id"]: cost({**i, "mandatory": True}) + 1 for i in rtl}
    lines = {i["id"]: covered_lines(i) for i in rtl}
    group_keys = {i["id"]: group(i) for i in rtl}
    # Fixed exact budget; allow room for the mandatory envelope and remaining
    # public context. E1 is strict rank priority, E4 adapts to actual protocol evidence.
    fraction = (
        1.0
        if mode == "E1"
        else (
            0.75
            if mode == "E2"
            else 0.65 if mode == "E3" else 0.60 if any(i["kind"] == "WAVE" for i in available) else 0.80
        )
    )
    capacity = min(budget - cost(mandatory) - 256, int(budget * fraction))
    used = 0
    while rtl and capacity > used:

        def priority(item):
            rank = item["content"]["rank"]
            base = 1 / (1 + rank / 10)
            row = by_rank.get(rank, {})
            if mode == "E1":
                return -rank
            novelty = len(lines[item["id"]] - selected_ranges) / max(1, len(lines[item["id"]]))
            causal = row.get("features", {})
            confirmed = row.get("ranking_features", {}).get("direct", 0)
            value = (
                base
                if mode == "E2"
                else 0.75 * base + 0.15 * causal.get("confidence", 0) + 0.10 * confirmed
            )
            if mode == "E4-trace":
                trace = row.get("ranking_features", {}).get("trace_score", 0)
                value = 0.75 * base + 0.25 * trace
                return value * novelty / (1 + 0.15 * counts[group_keys[item["id"]]])
            return value * novelty / (1 + counts[group_keys[item["id"]]])

        fitting = [
            item
            for item in rtl
            if used + sizes[item["id"]] <= capacity
            and (mode == "E1" or lines[item["id"]] - selected_ranges)
        ]
        if not fitting:
            break
        item = min(fitting, key=lambda i: (-priority(i), i["content"]["rank"], i["id"]))
        rtl.remove(item)
        selected_ids.add(item["id"])
        used += sizes[item["id"]]
        selected_ranges.update(lines[item["id"]])
        counts[group_keys[item["id"]]] += 1
    projected = [{**i, "mandatory": True} if i["id"] in selected_ids else i for i in candidates]
    result = select(projected, budget, already=already)
    # Keep returned RTL ordered by original rank for the reader, without changing envelope cost.
    result["items"].sort(
        key=lambda i: (
            (
                0
                if i["kind"] == "FAILURE"
                else 1 if i["kind"] == "SPEC" and i["mandatory"] else 2 if i["kind"] == "RTL" else 3
            ),
            i["content"].get("rank", 0),
            i["id"],
        )
    )
    return result
