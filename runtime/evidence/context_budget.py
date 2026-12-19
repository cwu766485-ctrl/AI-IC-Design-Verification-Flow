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
    # Exact compact JSON lengths are additive for list elements. Cache item
    # bytes and marginal redundancy once, instead of serializing the complete
    # selected list and recomputing pairwise overlap for every trial item.
    sizes = {identifier:cost(item) for identifier,item in available.items()}
    feature_sets = {identifier:set(item.get("features",[])) for identifier,item in available.items()}
    marginal = {identifier:item["utility"] for identifier,item in available.items()}
    selected_bytes=0

    def envelope_size(count, payload_bytes, omitted):
        result={"items":[],"estimated_tokens":0,"budget":budget,
                "estimator":"UTF8 bytes, conservative local estimate","omitted":omitted}
        previous=-1
        while previous!=result["estimated_tokens"]:
            previous=result["estimated_tokens"]
            result["estimated_tokens"]=cost(result)+payload_bytes+max(0,count-1)
        return result["estimated_tokens"]

    def fits(identifier):
        return envelope_size(len(selected)+1,selected_bytes+sizes[identifier],len(available))<=budget

    def choose(identifier):
        nonlocal selected_bytes
        selected.append(available.pop(identifier))
        selected_bytes+=sizes[identifier]
        chosen=feature_sets[identifier]
        for other in available:
            features=feature_sets[other]
            if chosen or features:
                marginal[other]-=redundancy*len(chosen & features)/len(chosen | features)

    for identifier in sorted(available):
        if available[identifier]["mandatory"]:
            if not fits(identifier):
                raise ValueError("mandatory evidence exceeds context budget")
            choose(identifier)
    while available:
        priorities=[(marginal[identifier]/max(1,sizes[identifier]),identifier) for identifier in available
                    if marginal[identifier]>0 and fits(identifier)]
        if not priorities:
            break
        _,identifier=min(priorities,key=lambda pair:(-pair[0],pair[1]))
        choose(identifier)
    result={"items":selected,"estimated_tokens":envelope_size(len(selected),selected_bytes,len(available)),
            "budget":budget,"estimator":"UTF8 bytes, conservative local estimate","omitted":len(available)}
    if cost(result)!=result["estimated_tokens"] or result["estimated_tokens"]>budget:
        raise ValueError("evidence envelope exceeds context budget")
    return result
