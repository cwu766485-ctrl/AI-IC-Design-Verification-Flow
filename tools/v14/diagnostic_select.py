"""Isolated policy planner. Only reads anonymous development signature tables."""
from collections import Counter
import json
import random
import sys


def separation(signatures):
    """Probability of a *known* differing ordered pair, sampled with replacement."""
    if not signatures:
        return 0.0
    counts = Counter(x for x in signatures if x != "UNKNOWN")
    return (sum(counts.values()) ** 2 - sum(n * n for n in counts.values())) / len(signatures) ** 2


def retain(predictions, observed):
    """Unknown never removes a hypothesis. Empty denotes outside this dictionary."""
    return [i for i, value in enumerate(predictions)
            if observed == "UNKNOWN" or value in ("UNKNOWN", observed)]


def plan(packet):
    if not packet.get("contract") or not packet.get("actions"):
        return {"status": "UNKNOWN", "request": "short trace, checker or direct driver"}
    actions = packet["actions"]
    population = range(len(actions[0]["predictions"]))
    if not population or len(actions) < 2:
        return {"status": "UNKNOWN", "request": "legal actions or behavioral hypotheses"}
    rng = random.Random(packet["seed"])
    random_ids = rng.sample(range(len(actions)), 2)
    result = {}
    for policy in packet["policies"]:
        visits = 0

        def select(active, previous=None):
            nonlocal visits
            if policy in ("random", "common"):
                visits += 1
                return (random_ids if policy == "random" else packet["common"])[int(previous is not None)]

            def key(index):
                nonlocal visits
                visits += 1
                row = actions[index]
                values = [row["predictions"][i] for i in active]
                if policy == "detect":
                    utility = sum(x not in ("UNKNOWN", "PASS") for x in values)
                elif policy == "distinguish":
                    utility = separation(values)
                else:
                    raise ValueError("unsupported policy")
                return -utility, row["cost"], index

            return min((i for i in range(len(actions)) if i != previous), key=key)

        first = select(population)
        forecasts = actions[first]["predictions"]
        branches = {sig: select(retain(forecasts, sig), first)
                    for sig in sorted(set(forecasts) | {"UNKNOWN"})}
        result[policy] = {"first": first, "next": branches, "candidate_evaluations": visits}
    return {"status": "PLANNED", "policies": result}


if __name__ == "__main__":
    print(json.dumps(plan(json.load(sys.stdin)), sort_keys=True))
