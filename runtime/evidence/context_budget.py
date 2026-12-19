"""Bounded evidence selection with deterministic utility and overlap penalty."""
import hashlib
import json
from math import isfinite

LEVEL_BUDGETS = {"L0": 2000, "L1": 8000, "L2": 16000}


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def cost(value):
    """Conservative local UTF-8 byte upper estimate, separate from model usage."""
    return len(encoded(value).encode("utf-8"))


def item_id(kind, content):
    return kind + "_" + hashlib.sha256(encoded(content).encode()).hexdigest()


def select(candidates, budget, *, already=(), redundancy=.2):
    if type(budget) is not int or budget < 1 or not isfinite(redundancy) or redundancy < 0:
        raise ValueError("invalid context budget")
    selected = []
    seen = set(already)
    available = {}
    for item in candidates:
        if not isfinite(item["utility"]) or item["utility"] < 0:
            raise ValueError("invalid evidence utility")
        delivery = item_id(item["kind"], item["content"])
        if delivery not in seen and item["id"] not in seen:
            existing = available.get(item["id"])
            if existing and existing["content"] != item["content"]:
                raise ValueError("evidence ID collision")
            if not existing or item["mandatory"] or item["utility"] > existing["utility"]:
                available[item["id"]] = item
    # Budget includes the entire serialized evidence list and the overhead of
    # all IDs, explanations and metadata represented in it.
    def envelope(items, omitted):
        result = {"items": items, "estimated_tokens": 0, "budget": budget,
                  "estimator": "UTF8 bytes, conservative local estimate", "omitted": omitted}
        previous = -1
        while previous != result["estimated_tokens"]:
            previous = result["estimated_tokens"]
            result["estimated_tokens"] = cost(result)
        return result

    def fits(item):
        return envelope([*selected, item], len(available))["estimated_tokens"] <= budget
    for item in sorted(available.values(), key=lambda x: x["id"]):
        if item["mandatory"]:
            if not fits(item):
                raise ValueError("mandatory evidence exceeds context budget")
            selected.append(item)
            del available[item["id"]]

    def similarity(a, b):
        x, y = set(a.get("features", [])), set(b.get("features", []))
        return len(x & y) / len(x | y) if x or y else 0

    while available:
        priorities = []
        for item in available.values():
            marginal = item["utility"] - redundancy * sum(similarity(item, other) for other in selected)
            if marginal > 0 and fits(item):
                priorities.append((marginal / max(1, cost(item)), item["id"]))
        if not priorities:
            break
        _, identifier = min(priorities, key=lambda pair: (-pair[0], pair[1]))
        selected.append(available.pop(identifier))
    result = envelope(selected, len(available))
    if result["estimated_tokens"] > budget:
        raise ValueError("evidence envelope exceeds context budget")
    return result
