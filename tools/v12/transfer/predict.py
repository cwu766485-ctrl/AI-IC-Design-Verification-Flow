"""Public-only inference and real E5 query replay. No evaluator or fixture imports."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from runtime.hardware_debug import HardwareDebug
from runtime.localization.obligation_trace import promote
from runtime.localization.ranking_forensics import key
from runtime.phase16 import digest, read
from runtime.v12.pool import collect, extend, lines
from tools.v12.offline import compiled_lines, write
from tools.v12.phase23 import apply_static, packet
from tools.v12.transfer.localize import localize, recover
from tools.v12.transfer.witness import verify
from tools.v12.witness import observe_contracts


def deliver(debug, ranking, shared, audit):
    """Only count citations in serialized E5 responses, with a fresh delivery state."""
    spans = list(map(key, ranking))
    if len(set(spans)) != len(spans) or [r["rank"] for r in ranking] != list(range(1, len(spans) + 1)):
        raise ValueError("invalid ranked pool")
    delivery = packet(debug, ranking, shared)
    queries = delivery["queries"]
    return {
        "spans": spans, "audit": audit,
        "replies": [{**q, "citations": [key(c) for c in q["citations"]]} for q in queries],
    }


def one(root):
    config = read(root / "config.json")
    debug = HardwareDebug(root, config)
    base = debug.ranking
    shared = [item for item in debug.candidates if item["kind"] != "RTL"]
    if debug.wave is not None:
        result = verify(debug, config.get("role_map"))
        ordered, selected = promote(base, result["events"])
        evidence = result["evidence"]
        for ref in [s["id"] for s in evidence.get("samples", [])]:
            debug.store.resolve(ref)
        for k in ("evidence_id", "driver_id"):
            if k in evidence:
                debug.store.resolve(evidence[k])
        if bool(selected) != result["promote"]:
            raise ValueError("promotion differs from witness")
        return {"dynamic": deliver(debug, ordered, shared, result)}
    graph = recover(debug)
    proposed, audit = localize(debug, base, graph)
    if (not set(map(key, base)) <= set(map(key, proposed)) or
            len(proposed) * 5 > len(base) * 6 or len(lines(proposed)) * 5 > len(lines(base)) * 6):
        raise ValueError("candidate preservation or growth limit failed")
    # Counterfactual with no public checker binding. It must preserve R11 exactly.
    failure = debug.failure
    debug.failure = {**failure, "source": None}
    fallback, unbound = localize(debug, base, graph)
    debug.failure = failure
    audit["fallback"] = fallback == base and unbound["status"] == "UNBOUND"
    if audit.get("evidence_id"):
        debug.store.resolve(audit["evidence_id"])
    # Reuse the sealed P1 construction and R13 policy, on synthetic inputs only.
    extra, _ = collect(graph, debug.slices, base)
    pool, _ = extend(base, extra, files=compiled_lines(debug))
    contracts, events, _ = observe_contracts(debug, pool)
    old, old_audit = apply_static(debug, promote(pool, events)[0], contracts, "bidirectional")
    return {"r11": deliver(debug, base, shared, {}),
            "p1_r13": deliver(debug, old, shared, old_audit),
            "transfer": deliver(debug, proposed, shared, audit)}


def run(packets, output, jobs=2, reverse=False):
    manifest = read(packets / "public.json")
    names = sorted(manifest, reverse=reverse)
    if not names or any(Path(n).name != n or not n.isalnum() or
                        digest(packets / n / "challenge.json") != manifest[n] for n in names):
        raise ValueError("public packet seal mismatch")
    output.mkdir(mode=0o700)
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for n, row in zip(names, pool.map(one, [packets / n for n in names]), strict=True):
            write(output / (n + ".json"), row)
    write(output / "freeze.json", {"public": digest(packets / "public.json"),
                                    "results": {n: digest(output / (n + ".json")) for n in sorted(names)}})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packets", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--reverse", action="store_true")
    run(**vars(parser.parse_args()))
