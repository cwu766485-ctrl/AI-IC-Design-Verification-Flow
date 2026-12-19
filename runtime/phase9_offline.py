"""Reproducible E0 profiling and independent E1 ranking baselines."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from runtime.localization.suspicious_rtl import evaluate_ranking
from runtime.profiling import replay
from runtime.campaign_evaluator import benchmark


def e0(normalized, roots_parent):
    """Reuse the original 78 provider-reported session receipts."""
    raw = replay(normalized, roots_parent)
    groups = defaultdict(list)
    for row in raw["rows"]:
        groups[row["challenge_id"]].append(row)
    total = sum(row["provider_usage"]["input_tokens"] for row in raw["rows"])
    stats = {}
    for task, rows in sorted(groups.items()):
        inp = sum(row["provider_usage"]["input_tokens"] for row in rows)
        cached = sum(row["provider_usage"]["cached_input_tokens"] for row in rows)
        counts = Counter()
        for row in rows:
            counts.update(row["totals_observed"])
            pair = Path(roots_parent) / row["cohort"] / f"{task}-r{row['repeat']}"
            stream = pair / f"private-{row['arm'].lower()}/events.jsonl"
            for line in stream.read_text().splitlines():
                event = json.loads(line)
                item = event.get("item", {})
                if event.get("type") != "item.completed" or item.get("type") != "command_execution":
                    continue
                if item.get("exit_code") not in (0, None):
                    counts["nonzero_exit_commands"] += 1
                command = item.get("command", "")
                if re.search(r"bundle/runtime|SKILL\.md", command):
                    counts["runtime_referencing_commands"] += 1
                    output = item.get("aggregated_output")
                    if isinstance(output, str):
                        counts["runtime_referencing_output_bytes"] += len(output.encode())
        stats[task] = {"sessions": len(rows), "input_tokens": inp, "input_share": inp/total,
                       "cached_input": cached, "uncached_input": inp-cached, "cache_ratio": cached/inp,
                       "output_tokens": sum(row["provider_usage"]["output_tokens"] for row in rows),
                       "tool_output_bytes": counts["output_bytes"],
                       "new_literal_read_bytes": counts["new_read_bytes"],
                       "repeat_literal_read_bytes": counts["repeat_read_bytes"],
                       "nonzero_exit_commands": counts["nonzero_exit_commands"],
                       "turns_started": sum(row["model_turns_started"] for row in rows),
                       "turns_with_usage": sum(row["usage_turns_reported"] for row in rows),
                       "tool_calls_observed": sum(len(row["tools"]) for row in rows),
                       "invalid_calls": "UNKNOWN",
                       "runtime_referencing_commands": counts["runtime_referencing_commands"],
                       "runtime_referencing_output_bytes": counts["runtime_referencing_output_bytes"],
                       "model_calls": "UNKNOWN"}
    return {"sessions": raw["sessions"], "status_counts": raw["statuses"], "tasks": stats}


def keyword_ranking(packet, config, failure):
    """Lexical baseline: public failure terms and identifiers only."""
    words = re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", failure["message"].lower())
    ignored = {"the", "with", "from", "expected", "actual", "time", "error", "fatal", "info", "warning"}
    terms = set(words) - ignored
    rows = []
    for name in config["compile"]["rtl_files"]:
        lines = (packet / "source" / name).read_text(errors="replace").splitlines()
        for i, line in enumerate(lines, 1):
            tokens = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", line.lower()))
            score = len(tokens & terms)
            if score:
                rows.append({"path": name, "start_line": i, "end_line": i, "score": score})
    return sorted(rows, key=lambda row: (-row["score"], row["path"], row["start_line"]))


def waveform_baseline(static, wave, clocks, aliases, failure_time_fs):
    """Static cone + observed activity, without temporal driver tracking."""
    result = []
    has_wave = bool(wave and clocks and failure_time_fs is not None)
    recent = {}
    if has_wave:
        edges = sorted(t for values in clocks.edges.values() for t in values if t <= failure_time_fs)
        start = edges[-min(len(edges), 10)] if edges else failure_time_fs
    for row in static:
        activity = 0
        if has_wave:
            for signal in row["signals"]:
                if signal in recent:
                    continue
                try:
                    recent[signal] = bool(wave.transitions(aliases.get(signal, signal), start, failure_time_fs))
                except KeyError:
                    recent[signal] = None
            observed = [recent[signal] for signal in row["signals"] if recent[signal] is not None]
            activity = sum(observed)/len(observed) if observed else 0
        result.append({**row, "score": .75*row["features"]["D"]+.25*activity,
                       "observed_activity": activity})
    return sorted(result, key=lambda row: (-row["score"], row["path"], row["start_line"], row["end_line"]))


def e1(catalog, annotations, frozen_ranks, output):
    """Add independent lexical and static+waveform baselines to frozen E1 ranks."""
    from runtime.evidence.evidence_store import EvidenceStore
    from runtime.evidence.log_compactor import FAILURES
    from runtime.waveform import read_vcd
    from runtime.waveform.clock_mapper import ClockMapper
    from decimal import Decimal

    tasks = [row for row in catalog if row["split"] == "development"]
    if len(tasks) != 6:
        raise ValueError("expected six development tasks")
    output.mkdir(mode=0o700)
    ranked = []
    for task in tasks:
        identifier = task["challenge_id"]
        packet = Path(task["source_trial"]) / "packet"
        config = benchmark.read(task["hardware_config"])
        store = EvidenceStore.from_log(packet, "failure.log", uvm_time_unit=config.get("uvm_time_unit"))
        failure = next(e for e in store.events if e["event_type"] in FAILURES)
        time = int(Decimal(str(failure["time_ns"]))*1000000) if failure["time_ns"] is not None else None
        existing = benchmark.read(Path(frozen_ranks) / f"{identifier}-ranks.json")
        wave = clocks = None
        if config.get("waveform"):
            w = config["waveform"]
            wave = read_vcd(packet / w["path"], signals=w.get("signals"))
            clocks = ClockMapper(wave, w["domains"])
        ranks = {"keyword": keyword_ranking(packet, config, failure), "static_dependency": existing["static"],
                 "static_waveform": waveform_baseline(existing["static"], wave, clocks, config.get("aliases", {}), time),
                 "temporal": existing["structure"], "full": existing["full"]}
        (output / f"{identifier}-ranks.json").write_text(json.dumps(ranks))
        total = sum(len((packet / "source" / name).read_text(errors="replace").splitlines()) for name in config["compile"]["rtl_files"])
        ranked.append((identifier, ranks, total))
    # Only access trusted diff ranges after ranks are stored.
    labels = benchmark.read(annotations)
    result = [{"task": identifier, **{method: evaluate_ranking(ranking, labels[identifier], total)
                                     for method, ranking in ranks.items()}}
              for identifier, ranks, total in ranked]
    benchmark.write(output / "summary.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    baseline = sub.add_parser("e0")
    baseline.add_argument("--normalized", type=Path, required=True)
    baseline.add_argument("--roots-parent", type=Path, required=True)
    baseline.add_argument("--output", type=Path, required=True)
    ranking = sub.add_parser("e1")
    ranking.add_argument("--catalog", type=Path, required=True)
    ranking.add_argument("--annotations", type=Path, required=True)
    ranking.add_argument("--ranks", type=Path, required=True)
    ranking.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "e0":
        benchmark.write(args.output, e0(benchmark.read(args.normalized), args.roots_parent))
    else:
        e1(benchmark.read(args.catalog), args.annotations, args.ranks, args.output)


if __name__ == "__main__":
    main()
