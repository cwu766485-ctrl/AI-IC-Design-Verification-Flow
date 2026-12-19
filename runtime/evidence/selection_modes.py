"""Fixed-budget evidence priorities over the same exact citation candidates."""

from collections import Counter
from math import isfinite
from runtime.evidence.context_budget import cost, item_id, select

MODES = {f"E{i}" for i in range(6)} | {"E4-trace"}


def covered_lines(item):
    citation = item["content"]["citation"]
    return {(citation["path"], line) for line in range(citation["start_line"], citation["end_line"] + 1)}


def _compact_rtl(item):
    """E5 sends the original reference and trace, leaving scoring metadata local."""
    content = item["content"]
    return {
        "kind": "RTL",
        "id": item["id"],
        "mandatory": False,
        "content": {k: content[k] for k in ("rank", "citation", "traces") if k in content},
    }


def _compact_selection(available, budget, already, prior_ranges):
    """Fit whole, nonoverlapping ranked spans before other optional context.

    The first 200 candidates are supplied by HardwareDebug as for E1. This
    selector cannot fetch new spans, clip them or change the citation format.
    """
    unique = {}
    for item in available:
        if not isfinite(item["utility"]) or item["utility"] < 0:
            raise ValueError("invalid evidence utility")
        previous = unique.get(item["id"])
        if previous and (previous["content"] != item["content"] or previous["kind"] != item["kind"]):
            raise ValueError("evidence ID collision")
        if previous is None or (item["mandatory"], item["utility"]) > (
            previous["mandatory"],
            previous["utility"],
        ):
            unique[item["id"]] = item
    required = [item for item in unique.values() if item["mandatory"]]
    result = select(required, budget)
    result["items"].sort(key=lambda i: (i["kind"] != "FAILURE", i["id"]))
    covered = {(path, ln) for path, lo, hi in prior_ranges for ln in range(lo, hi + 1)}
    for item in required:
        if item["kind"] == "RTL":
            covered.update(covered_lines(item))
    optional = [item for item in unique.values() if not item["mandatory"]]
    rtl = [_compact_rtl(item) for item in optional if item["kind"] == "RTL"]
    rtl = [item for item in rtl if item_id("RTL", item["content"]) not in already]
    rtl.sort(key=lambda i: (i["content"]["rank"], i["id"]))
    other = [item for item in optional if item["kind"] != "RTL"]
    other.sort(key=lambda i: (-i["utility"] / cost(i), i["id"]))

    # Account for the actual omitted count, commas, and the byte count's own
    # decimal digits. No fixed safety reserve or out-of-band reference table.
    count = len(rtl) + len(other)

    def size(omitted, extra):
        header = {**result, "items": [], "omitted": omitted, "estimated_tokens": 0}
        while True:
            n = cost(header) + extra
            if n == header["estimated_tokens"]:
                return n
            header["estimated_tokens"] = n

    payload = cost(result["items"]) - 2
    for item in rtl + other:
        lines = covered_lines(item) if item["kind"] == "RTL" else set()
        if lines & covered:
            continue
        trial = payload + int(bool(result["items"])) + cost(item)
        if size(count - 1, trial) <= budget:
            result["items"].append(item)
            covered.update(lines)
            count -= 1
            payload = trial
    result.update(omitted=count, estimated_tokens=size(count, payload))
    if cost(result) != result["estimated_tokens"] or result["estimated_tokens"] > budget:
        raise ValueError("mandatory evidence exceeds context budget")
    return result


def select_mode(candidates, budget, already, mode, *, ranking=(), groups=None, prior_ranges=()):
    if mode not in MODES - {"E0"}:
        raise ValueError("unknown evidence mode")
    available = [
        i for i in candidates if i["id"] not in already and item_id(i["kind"], i["content"]) not in already
    ]
    mandatory = [i for i in available if i["mandatory"]]
    rtl = [i for i in available if i["kind"] == "RTL" and not i["mandatory"]]
    if not rtl:
        return select(candidates, budget, already=already)
    if mode == "E5":
        return _compact_selection(available, budget, already, prior_ranges)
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
                        {str(x["process"] if x["process"] is not None else x["assignment"]) for x in owners}
                    )
                )
        return (citation["path"],)

    selected_ids = set()
    selected_ranges = {(path, line) for path, start, end in prior_ranges for line in range(start, end + 1)}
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
