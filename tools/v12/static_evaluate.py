"""Independent evaluation after freeze. G20 formal six-task scoring is deferred to Phase 23."""
import argparse
import csv
import json
from pathlib import Path

from runtime.localization.ranking_forensics import key, intersects
from runtime.phase16 import digest, read
from runtime.phase16f import rank_metrics, packet_metrics
from runtime.v12.pool import lines
from tools.v12.offline import PROTOCOL, verify_freeze


def evaluate(directory, annotations, designs, destination):
    seal = verify_freeze(directory, "generate")
    if digest(annotations) != PROTOCOL["annotations_sha256"] or digest(designs) != PROTOCOL["designs_sha256"]:
        raise ValueError("evaluation inputs differ from preregistration")
    labels = read(annotations)
    destination.mkdir(mode=0o700)
    summary, deltas, static_rows = {}, [], []
    for name in seal["tasks"]:
        raw = read(directory / (name + ".json"))
        base, pool, delta = raw["base"], raw["pool"], raw["delta"]
        p0, p1 = set(map(key, base)), set(map(key, pool))
        if len(p0) != len(base) or len(p1) != len(pool) or pool[:len(base)] != base:
            raise ValueError("P0 original identity or sequence changed")
        row = {"task": name, "p0": len(base), "p1": len(pool), "p0_lines": len(lines(base)), "p1_lines": len(lines(pool)),
               "retention": len(p0 & p1) / len(p0), "count_cap": delta["count_cap"], "line_cap": delta["line_cap"],
               "budget_rejected": delta["rejected"].get("budget", 0), "invalid_source": delta["rejected"].get("invalid_source", 0),
               "added_port": sum(any(p["edge"]["family"] == "port" for p in item["proofs"]) for item in delta["admitted"]),
               "added_control": sum(any(p["edge"]["family"] == "control" for p in item["proofs"]) for item in delta["admitted"]),
               "added_latched": sum(any(p["edge"]["family"] == "latched" for p in item["proofs"]) for item in delta["admitted"]),
               "added_address": sum(any(p["edge"]["family"] == "address" for p in item["proofs"]) for item in delta["admitted"]),
               "seconds": raw["seconds"], "peak_rss_kib": raw["peak_rss_kib"]}
        row.update({"without_" + family: len(rows) for family, rows in raw["ablations"].items()})
        deltas.append(row)
        summary[name] = {"pool_caps_pass": row["p1"] <= row["count_cap"] and row["p1_lines"] <= row["line_cap"] and not row["invalid_source"],
                         "waveform": raw["waveform"], "modes": {}}
        off = raw["rankings"]["off"]
        for mode, ranks in raw["rankings"].items():
            if set(map(key, ranks)) != p1 or len(ranks) != len(pool) or [r["rank"] for r in ranks] != list(range(1, len(ranks)+1)):
                raise ValueError("static ranking changed pool identity or rank sequence")
            groups = {tuple(r["span"]): r["bounds"] for r in raw["static"][mode]["groups"]}
            queries = raw["deliveries"][mode]["queries"]
            errors = sum(q["citation_failures"] for q in queries)
            data = {"status": raw["static"][mode]["status"], "ranking_unchanged": ranks == off, "support_groups": len(groups), "citation_errors": errors}
            if not raw["waveform"]:
                metrics = rank_metrics(ranks, labels[name], raw["total_lines"])
                first = metrics["first_rank"]
                bounds = groups.get(key(ranks[first-1])) if first else None
                # An unsupported zero-score row cannot satisfy the semantic-group gate.
                eligible = [(i, groups[key(r)]) for i, r in enumerate(ranks, 1) if key(r) in groups and any(intersects(r, l) for l in labels[name])]
                semantic = eligible[0] if eligible else (None, None)
                packet = packet_metrics(raw["deliveries"][mode], labels[name], raw["total_lines"])
                data.update(first_rank=first, first_group=bounds, first_semantic_rank=semantic[0], first_semantic_group=semantic[1],
                            top200_recall=rank_metrics(ranks[:200], labels[name], raw["total_lines"])["relevant_rtl_recall"],
                            full_recall=metrics["relevant_rtl_recall"], top200_hit=bool(first and first<=200),
                            first_query_hit=packet["initial_hit"], two_query_hit=packet["hit_within_two"],
                            first_relevant_query=packet["first_relevant_query"], first_two_bytes=packet["total_serialized_bytes"],
                            diagnostic_query_hit=any(intersects({**ref, "path": ref["path"].removeprefix("source/")}, label) for ref in raw["diagnostic"]["citations"] for label in labels[name]) if mode == "bidirectional" else None,
                            semantic_gate=bool(semantic[1] and semantic[1][1] <= 200), delivery_gate=packet["hit_within_two"],
                            challenge_top20=bool(semantic[1] and semantic[1][1]<=20))
                if first and first <= 200 and not packet["hit_within_two"]:
                    data["delivery_gap"] = "inspect clipping, deduplication, byte budget and selector from sealed delivery"
            summary[name]["modes"][mode] = data
            static_rows.append({"task": name, "mode": mode, **data})
    no_wave = [v["modes"]["bidirectional"] for v in summary.values() if not v["waveform"]]
    gate = {"semantic_top200": bool(no_wave) and all(r["semantic_gate"] for r in no_wave),
            "exact_delivery_first_two": bool(no_wave) and all(r["delivery_gate"] for r in no_wave),
            "waveform_order_unchanged": all(v["modes"]["bidirectional"]["ranking_unchanged"] for v in summary.values() if v["waveform"]),
            "exact_citations": all(m["citation_errors"] == 0 for v in summary.values() for m in v["modes"].values())}
    result = {"gate21": gate, "tasks": summary, "formal_gate20": "DEFERRED_PHASE23"}
    (destination / "summary.json").write_text(json.dumps(result, indent=2))
    for filename, rows in (("pool-delta.csv", deltas), ("static-ranking.csv", static_rows)):
        fields = list(dict.fromkeys(k for row in rows for k in row))
        with (destination / filename).open("x", newline="") as stream:
            writer = csv.DictWriter(stream, fields)
            writer.writeheader()
            writer.writerows(rows)
    (destination / "freeze.json").write_text(json.dumps({"generation": digest(directory / "freeze.json"), "sha256": {p.name: digest(p) for p in destination.iterdir()}}, indent=2))
    print(json.dumps(gate))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("frozen", "annotations", "designs", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    evaluate(args.frozen, args.annotations, args.designs, args.output)


if __name__ == "__main__":
    main()
