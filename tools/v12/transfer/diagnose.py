"""Count first losses without fitting, changing budgets or issuing more queries."""
import argparse
from collections import Counter
import json
import re
from pathlib import Path

from runtime.phase16 import digest, read
from runtime.waveform import read_vcd
from tools.v12.transfer.experiment import PACKAGE, ROOT
from tools.v12.transfer.score import require, validated


def check_traces(run, truth):
    """Compare the independent RTL pending bitmap after the final rising edge.

    It is a check of this fixture's observable state only. No bitmap result
    enters ranking, the event verifier, or any registered success criterion.
    """
    counts = Counter()
    for name, row in truth.items():
        if row["set"] != "dynamic":
            continue
        original, packet = run / "oracle" / name, run / "public" / name
        raw = (original / "trace.vcd").read_bytes()
        normalized = re.sub(rb"\A\$date\s+.*?\$end", b"$date synthetic $end", raw, count=1, flags=re.S)
        require(normalized == (packet / "trace.vcd").read_bytes()
                and digest(original / "design.sv") == digest(packet / "source/unit.sv")
                and (original / "simulate.stdout").read_text().splitlines()[-1] == "OBSERVED",
                "dynamic simulator receipt differs")
        counts["raw_waveforms_verified"] += 1
        if row["truth"] not in {"VIOLATION", "NO_VIOLATION"}:
            continue
        wave = read_vcd(original / "trace.vcd")
        last_edge = max(t for t, bit in wave.transitions("tb.dut.clk") if bit == "1")
        bitmap = wave.value("tb.dut.live", last_edge)
        require(bitmap and not set(bitmap) - {"0", "1"}, "unknown scoreboard state")
        counts["bitmap_checked"] += 1
        counts["bitmap_matches"] += bool(int(bitmap, 2)) == (row["truth"] == "VIOLATION")
    return counts


def explain(run):
    truth, inputs, receipt = validated(run)
    root = run / "diagnostic"
    seal = read(root / "freeze.json")
    require(seal["public"] == inputs["public"] and seal["frontier"] == digest(root / "frontier.json")
            and seal["implementation"] == digest(ROOT / PACKAGE / "frontier.py"), "index mismatch")
    graph = read(root / "frontier.json")
    counts = {v: Counter() for v in ("plain", "renamed")}
    for name, label in truth.items():
        if label["set"] != "challenge":
            continue
        pred = read(run / "forward/results" / (name + ".json"))
        base, main = pred["r11"]["spans"], pred["transfer"]["spans"]
        audit, index = pred["transfer"]["audit"], graph[name]
        support = set(map(tuple, index["support"]))
        require({tuple(g["span"]) for g in audit["groups"]} == support.intersection(map(tuple, main)),
                "frontier inconsistent with frozen evidence")
        counts_for_variant = counts[label["variant"]]
        counts_for_variant["total"] += 1
        counts_for_variant["wait_in_original_seeds"] += bool(index["wait_seed"])
        counts_for_variant["extra_candidates"] += len(main) - len(base)
        counts_for_variant["both_anchors"] += bool(audit.get("request") and audit.get("observed"))
        counts_for_variant["truncated"] += any(audit.get(d, {}).get("truncated", False) for d in ("backward", "forward"))
        target = label["target"]
        def covers(spans):
            return any(path == "unit.sv" and lo <= target <= hi for path, lo, hi in spans)
        counts_for_variant["base_hits"] += covers(base)
        counts_for_variant["frontier_or_base_hits"] += covers(base) or covers(support)
        if covers(main):
            counts_for_variant["final_hits"] += 1
        else:
            cause = "lost_to_growth_cap" if covers(support) else "absent_from_index"
            counts_for_variant[cause] += 1
            counts_for_variant["misses_at_count_cap"] += len(main) == len(base) * 6 // 5
    return {"diagnostic_only": True, "prediction_sha256": receipt["predictions"],
            "index_sha256": seal["frontier"], "variants": counts, "dynamic": check_traces(run, truth)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    report = explain(args.run)
    with (args.run / "diagnostic/summary.json").open("x") as stream:
        json.dump(report, stream, indent=2, sort_keys=True)
        stream.write("\n")
    print(json.dumps(report, indent=2))
