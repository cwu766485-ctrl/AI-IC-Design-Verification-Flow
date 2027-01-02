"""Offline V2.x receipt verification and chart data generation."""

import argparse
import csv
import json
from pathlib import Path
from statistics import median

from runtime.fifo_plan import sha256

ARMS = "ABCD"


def load(path):
    return json.loads(path.read_text())


def bounds(values):
    return {"median": median(values), "min": min(values), "max": max(values)}


def reproduce(root):
    v28, v29 = root / "v28", root / "v29"
    protocol = v28 / "pilot-protocol.json"
    spec = load(protocol)
    protocol_hash = sha256(protocol.read_bytes())
    if sha256((v28 / "pilot-independent-development.sv").read_bytes()) != spec["independent_bench_hash"]:
        raise ValueError("independent bench differs from protocol")
    frozen_hash = sha256((v28 / "pilot-frozen.sv").read_bytes())
    results = {}
    for arm in ARMS:
        receipt, score = load(v28 / f"arm-{arm}.json"), load(v28 / f"score-{arm}.json")
        if score["protocol_sha256"] != protocol_hash or receipt["protocol_sha256"] != protocol_hash:
            raise ValueError("protocol mismatch")
        if score["candidate_sha256"] != receipt["selected_sha256"] or score["candidate_sha256"] != frozen_hash:
            raise ValueError("sealed pilot candidate mismatch")
        if score["bench_sha256"] != spec["independent_bench_hash"]:
            raise ValueError("score bench mismatch")
        simulations = sum(receipt.get(key, 0) for key in (
            "initial_checks", "extra_checks", "gateway_checks", "selection_checks"))
        model_stages = receipt["model_stages"]
        tokens = sum(stage[key] for stage in model_stages for key in ("input_tokens", "output_tokens"))
        if (tokens != receipt["token_usage"] or tokens > spec["budgets"]["tokens"]
                or simulations > spec["budgets"]["simulations"]
                or receipt["wall_seconds"] > spec["budgets"]["wall_seconds"]):
            raise ValueError("pilot budget mismatch")
        pass_public = receipt["status"] == "PUBLIC_PASS"
        valid = score["status"] in {"PASS", "FUNCTIONAL_FAIL"}
        success = score["status"] == "PASS"
        results[arm] = {
            "pilot_n": 1, "formal_blind_n": 0, "module": "FIFO",
            "repair_pass": int(success), "first_candidate_pass": int(success) if receipt["selected_slot"] == 1 else None,
            "public_pass": int(pass_public), "false_acceptance_rate": int(not success) if valid and pass_public else None,
            "checker_retention_rate": int(bool(success and receipt["candidates"][0].get("semantic_pass")))
            if arm == "D" and success else None,
            "tokens": tokens, "tokens_per_success": tokens if success else None, "model_calls": len(model_stages),
            "validation_attempts": simulations,
            "candidate_rounds": sum(row["model"] == "gpt-6.2-sol" for row in model_stages),
            "independent_compile_seconds": score["compile"]["wall_seconds"],
            "independent_simulation_seconds": score["simulation"]["wall_seconds"],
            "wall_seconds": receipt["wall_seconds"], "independent_status": score["status"],
        }
    paired = {}
    for left, right in (("B", "A"), ("C", "B"), ("D", "C"), ("D", "A")):
        a, b = results[left]["repair_pass"], results[right]["repair_pass"]
        paired[f"{left}/{right}"] = {"win": int(a > b), "loss": int(a < b), "tie": int(a == b),
                                     "both_pass": int(a and b), "both_fail": int(not a and not b)}
    simulated = [load(v29 / f"icarus-{n}.json") for n in range(1, 4)]
    if not all(row["comparable"] for row in simulated):
        raise ValueError("paired cost study failed")
    costs = {}
    for arm in ("isolated", "compact"):
        runs = [row["arms"][arm].values() for row in simulated]
        costs[arm] = {metric: bounds([sum(item[metric] for item in run) for run in runs])
                      for metric in ("cycles", "compile_seconds", "simulation_seconds", "wall_seconds", "output_bytes")}
        for metric in ("compile_peak_rss_kib", "simulation_peak_rss_kib"):
            costs[arm][metric] = bounds([max(item[metric] for item in run) for run in runs])
    cache = load(v29 / "cache-pairs.json")
    for cold, warm in zip(cache[::2], cache[1::2]):
        if cold["observations_sha256"] != warm["observations_sha256"] or warm["simulation_launches"] != 0:
            raise ValueError("cache evidence differs from uncached result")
    qualification = load(v28 / "cirfix-qualification.json")
    history = load(root / "v23" / "r2" / "repeat" / "comparison.json")
    inherited = {arm["arm"]: arm for arm in history["arms"]}
    rule = int(inherited["C"]["selected_sha256"] != inherited["B"]["selected_sha256"])
    projects = load(root / "fifo-roadmap" / "project-qualification.json")["projects"]
    return {
        "cohort": "one seen FIFO development case; no formal blind cases", "arms": results, "paired": paired,
        "qualification": {"attempted": len(qualification),
                          "qualified": sum(row["qualification_status"] == "PASS" for row in qualification),
                          "blind_cases": 0, "blind_projects": 0},
        "cost": costs, "cache": {mode: bounds([row["wall_seconds"] for row in cache if row["mode"] == mode])
                                  for mode in ("cold", "warm")},
        "rule_increment_unique_hashes_in_R2_repeat": rule,
        "transfer": {name: {tool: row["status"] for tool, row in source["qualification"].items()}
                     for name, source in projects.items()},
    }


def charts(data, out):
    rows = []
    fields = {"repair_pass": "pilot_success_rate", "tokens": "tokens", "tokens_per_success": "tokens_per_success",
              "candidate_rounds": "repair_rounds", "false_acceptance_rate": "false_acceptance_rate"}
    for arm, row in data["arms"].items():
        rows.extend((series, arm, row[field]) for field, series in fields.items())
        rows.append(("module_fifo_pass", arm, row["repair_pass"]))
    rows.append(("v19_unique_hash_increment", "R2 repeat C vs B", data["rule_increment_unique_hashes_in_R2_repeat"]))
    for arm, row in data["cost"].items():
        for field in ("cycles", "simulation_seconds", "wall_seconds"):
            rows.append((field, arm, row[field]["median"]))
    for name, row in data["transfer"].items():
        rows.append(("interface_qualification", name, int(all(status == "PASS" for status in row.values()))))
    with (out / "charts.csv").open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("series", "group", "value"))
        writer.writerows(rows)
    return rows


def plot(rows, out):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot

    groups = {}
    for series, group, value in rows:
        if value is not None:
            groups.setdefault(series, []).append((group, value))
    for series, pairs in groups.items():
        figure, axis = pyplot.subplots(figsize=(7.2, 3.8), layout="constrained")
        axis.bar([label for label, _ in pairs], [value for _, value in pairs], color="#385c83")
        axis.set_title(series.replace("_", " ").title())
        axis.set_ylabel("Seconds" if series.endswith("_seconds") else "Observed value")
        figure.savefig(out / f"{series}.png", dpi=160)
        pyplot.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--plot", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    data = reproduce(args.results)
    (args.out / "summary.json").write_text(json.dumps(data, indent=2) + "\n")
    rows = charts(data, args.out)
    if args.plot:
        plot(rows, args.out)


if __name__ == "__main__":
    main()
