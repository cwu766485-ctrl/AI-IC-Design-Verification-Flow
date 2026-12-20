"""Evaluator-only join of two frozen predictions and differential simulation truth."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
from statistics import mean

from runtime.phase16 import digest, read
from tools.v12.transfer.experiment import METHOD, PROTOCOL, SEED, check_code

ARMS = ("r11", "p1_r13", "transfer")
METRICS = ("pool", "top5", "mrr", "first", "two", "physical_top5", "physical_mrr", "top200")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validated(run):
    run = run.resolve()
    check_code()
    inputs = read(run / "inputs.json")
    receipt = read(run / "predictions.json")
    require(inputs["method"] == METHOD and inputs["seed"] == SEED and inputs["protocol"] == digest(PROTOCOL)
            and receipt["inputs"] == digest(run / "inputs.json") and receipt["reverse_verified"]
            and receipt["network"] == "unshared", "receipt mismatch")
    require(inputs["public"] == digest(run / "public/public.json"), "public seal mismatch")
    names = read(run / "public/public.json")
    require(len(names) == 291 and all(n.isalnum() and len(n) == 24 for n in names), "invalid public set")
    for name, sha in names.items():
        root = run / "public" / name
        require(sha == digest(root / "challenge.json"), "packet changed")
        for path, ref in read(root / "challenge.json")["inputs"].items():
            require((root / path).resolve().is_relative_to(root) and digest(root / path) == ref, "input changed")
    for direction in ("forward", "reverse"):
        folder = run / direction / "results"
        require(digest(folder / "freeze.json") == receipt["predictions"], "prediction receipt mismatch")
        seal = read(folder / "freeze.json")
        require(seal["public"] == inputs["public"] and set(seal["results"]) == set(names), "scope mismatch")
        for name, sha in seal["results"].items():
            require(digest(folder / (name + ".json")) == sha, "prediction file changed")
    require(inputs["truth"] == digest(run / "oracle/truth.json"), "oracle changed")
    truth = read(run / "oracle/truth.json")
    require(set(names) == set(truth), "unpaired result")
    for name, row in truth.items():
        if row["set"] == "dynamic":
            continue
        root = run / "oracle" / name
        mutant = root / "mutant/design.sv"
        fixed = root / "corrected/design.sv"
        require(digest(mutant) == row["rtl"] == digest(run / "public" / name / "source/unit.sv")
                and digest(fixed) == row["corrected"], "simulation design changed")
        for arm, expected in (("mutant", "STUCK"), ("corrected", "EXIT")):
            require(digest(root / arm / "bench.sv") == row["stimulus"] and
                    (root / arm / "simulate.stdout").read_text().splitlines() == [expected], "invalid simulation")
        changed = [i for i, (x, y) in enumerate(zip(mutant.read_text().splitlines(), fixed.read_text().splitlines(),
                                                   strict=True), 1) if x != y]
        require(changed == [row["target"]], "not a single-line mutation")
    return truth, inputs, receipt


def delivery(row):
    replies = row["replies"]
    require(len(replies) == 3, "missing standard query")
    return sum(q["citation_failures"] for q in replies), sum(q["citation_checks"] for q in replies)


def static(row, target, proposed):
    def hit(span, path="unit.sv"):
        return span[0] == path and span[1] <= target <= span[2]

    spans = row["spans"]
    require(len(spans) == len(set(map(tuple, spans))), "repeated candidates")
    audit = row["audit"]
    physical = next((i for i, s in enumerate(spans, 1) if hit(s)), 0)
    end = min((g["bounds"][1] for g in audit.get("groups", []) if hit(g["span"])), default=0)
    if end:
        require(physical and physical <= end <= len(spans), "invalid semantic group")
    rank = (end or len(spans)) if proposed and physical else physical
    hits = [any(hit(c, "source/unit.sv") for c in q["citations"]) for q in row["replies"]]
    errors, checks = delivery(row)
    return dict(pool=bool(physical), count=len(spans), top5=0 < rank <= 5, mrr=1 / rank if rank else 0,
                physical=physical, physical_top5=0 < physical <= 5, physical_mrr=1 / physical if physical else 0,
                top200=0 < physical <= 200, group_end=end, tie_end_200=0 < end <= 200,
                first=hits[0], two=any(hits[:2]), third=hits[2], citation_errors=errors, checks=checks,
                fallback=audit.get("fallback"))


def paired(rows):
    families = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        variants = families[row["family"]][row["pair"]]
        require(row["variant"] not in variants, "duplicate pairing")
        variants[row["variant"]] = row
    require(len(families) == 8 and all(len(pairs) == 12 for pairs in families.values()), "incomplete families")
    require(all(set(pair) == {"plain", "renamed"} for pairs in families.values() for pair in pairs.values()),
            "unpaired variants")
    return families


def summarize(rows):
    families = paired(rows)
    table = []
    metrics = [*METRICS, "tie_end_200", "fallback"]
    for family, pairs in sorted(families.items()):
        for arm in ARMS:
            stats = {"family": family, "arm": arm}
            for m in metrics:
                if m in ("tie_end_200", "fallback") and arm != "transfer":
                    continue
                stats[m] = mean(mean(v[arm][m] for v in pair.values()) for pair in pairs.values())
            table.append(stats)
    main = {}
    for arm in ARMS:
        subset = [r for r in table if r["arm"] == arm]
        main[arm] = {m: mean(v[m] for v in subset) for m in metrics if m in subset[0]}
        main[arm]["citation_errors"] = sum(r[arm]["citation_errors"] for r in rows)
        main[arm]["checks"] = sum(r[arm]["checks"] for r in rows)
    diffs = {}
    for m in METRICS:
        delta = [f[m] - b[m] for f, b in zip(table[2::3], table[0::3], strict=True)]
        loo = [mean(delta[:i] + delta[i+1:]) for i in range(len(delta))]
        diffs[m] = dict(delta=mean(delta), improved=sum(d > 0 for d in delta), worse=sum(d < 0 for d in delta),
                        leave_one_family_out=[min(loo), max(loo)])
    pairs = [list(pair.values()) for family in families.values() for pair in family.values()]
    main["transfer"]["rename_consistency"] = mean(
        all(a["transfer"][m] == b["transfer"][m] for m in ("pool", "group_end", "two")) for a, b in pairs)
    for arm in ARMS:
        main[arm]["identical_ranking"] = mean(a[arm]["ordering"] == b[arm]["ordering"] for a, b in pairs)
        main[arm]["variants"] = {v: {m: mean(r[arm][m] for r in rows if r["variant"] == v) for m in METRICS}
                                 for v in ("plain", "renamed")}
    return main, table, diffs


def dynamic_summary(rows):
    counts = Counter(r["scenario"] for r in rows)
    require(len(counts) == 16 and set(counts.values()) == {6}, "incomplete dynamic scenarios")
    pos = [r for r in rows if r["truth"] == "VIOLATION"]
    neg = [r for r in rows if r["truth"] != "VIOLATION"]
    require(pos and neg, "missing witness controls")
    return {"positive": len(pos), "negative_or_uncertain": len(neg),
            "true_promotion": mean(r["promote"] for r in pos),
            "true_promoted": sum(r["promote"] for r in pos),
            "false_promotion": sum(r["promote"] for r in neg),
            "driver_delivered_two": sum(r["delivered"] for r in pos),
            "status_match": sum(r["truth"] == r["status"] for r in rows),
            "citation_errors": sum(r["errors"] for r in rows), "checks": sum(r["checks"] for r in rows),
            "outcomes": dict(Counter(r["status"] for r in rows))}


def write_table(path, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("x", newline="") as stream:
        writer = csv.DictWriter(stream, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def score(run):
    truth, inputs, receipt = validated(run)
    output = run / "evaluation"
    output.mkdir(mode=0o700)
    static_rows, dynamic_rows, stress_rows = [], [], []
    for name, ref in truth.items():
        pred = read(run / "forward/results" / (name + ".json"))
        if ref["set"] == "dynamic":
            row = pred["dynamic"]
            audit = row["audit"]
            errors, checks = delivery(row)
            citations = {(p.removeprefix("source/"), lo, hi) for q in row["replies"][:2] for p, lo, hi in q["citations"]}
            delivered = any((s["path"], s["start_line"], s["end_line"]) in citations for s in audit["spans"])
            dynamic_rows.append(dict(scenario=ref["scenario"], truth=ref["truth"], status=audit["status"],
                                     promote=audit["promote"], delivered=delivered, reason=audit["reason"],
                                     errors=errors, checks=checks))
            continue
        scores = {arm: {**static(pred[arm], ref["target"], arm == "transfer"), "ordering": pred[arm]["spans"]}
                  for arm in ARMS}
        if ref["set"] == "stress":
            for arm in ARMS:
                stress_rows.append(dict(branches=ref["pair"], arm=arm,
                                        **{k: v for k, v in scores[arm].items() if k != "ordering"}))
        else:
            static_rows.append({**{k: ref[k] for k in ("family", "pair", "variant")}, **scores})
    require(len(stress_rows) == 9, "missing stress arm")
    main, table, diffs = summarize(static_rows)
    dynamic = dynamic_summary(dynamic_rows)
    limits = read(PROTOCOL)
    def gates(section, data):
        targets = limits[section]["targets"]
        return {m: data[m] == 0 if v == 0 else data[m] >= v for m, v in targets.items()}
    checks = {"static": gates("static", main["transfer"]), "dynamic": gates("dynamic", dynamic)}
    report = {"scope": "supplemental_synthetic_only", "inputs": inputs, "predictions": receipt["predictions"],
              "simulator": sorted({r["version"] for r in truth.values()}),
              "static": main, "sensitivity_vs_r11": diffs, "dynamic": dynamic, "checks": checks,
              "synthetic_status": "PASS" if all(all(c.values()) for c in checks.values()) else "FAIL",
              "original_gates_replaced": False, "real_sessions": 0, "original_heldout_opened": 0}
    write_table(output / "families.csv", table)
    write_table(output / "stress.csv", stress_rows)
    write_table(output / "traces.csv", dynamic_rows)
    (output / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(score(parser.parse_args().run), indent=2))
