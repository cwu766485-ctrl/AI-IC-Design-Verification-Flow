"""Reconcile the retained, private simulator logs with the public diagnostic receipts."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import re


def _check(ok, what):
    if not ok:
        raise ValueError("diagnostic audit: " + what)


def _load(path):
    return json.loads(path.read_text())


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _observe(path):
    _check((path / "design.vvp").is_file(), "missing compiled simulation")
    lines = (path / "simulate.stdout").read_text().splitlines()
    _check(lines and re.fullmatch("PASS|UNKNOWN|FAIL [0-9]+ (ready|data|valid)", lines[0]), "output")
    _check(len(lines) == 1 or (len(lines) == 2 and "$finish called at" in lines[-1]), "completion")
    return lines[0]


def _prefix(path, observed, budget):
    entry = _load(path / "evidence.json")
    _check(entry["observation"] == entry["replay"] == observed == _observe(path), "prefix replay")
    samples = int(observed.split()[1]) + 1
    _check(len(entry["prefix"]) == samples, "prefix length")
    replay = (path / "bench.sv").read_text().splitlines()
    full = (path.parent / "bench.sv").read_text().splitlines()
    _check(replay[:-2] == full[:len(replay)-2], "non-prefix stimulus")
    _check(sum("#4;" in s for s in replay) == samples, "prefix sample count")
    _check(_digest(path / "design.sv") == _digest(path.parent / "design.sv"), "replay DUT")
    refs = entry["citations"]
    _check(len(refs) <= budget["citations_per_trigger"] and
           [r["role"] for r in refs] == ["stimulus", "guard"], "citation budget")
    for ref in refs:
        _check(ref["file"] == "bench.sv" and 0 < ref["line"] <= len(replay), "source range")
        text = replay[ref["line"] - 1]
        _check(ref["text"] == text and ref["sha256"] == sha256(text.encode()).hexdigest(), "citation")
    _check("#4;" in refs[0]["text"] and observed in refs[1]["text"], "citation relevance")
    return len(refs)


def verify(out: Path):
    """Fail closed on drift. This is specific to R1's complete, deterministic two-query run."""
    root = Path(out)
    receipt = _load(root / "simulation.json")
    config = _load(root / "protocol.json")
    src = Path(__file__).resolve().parent
    contract = src.parents[1] / "configs/v1.4/contracts/diagnose.json"
    _check(_load(contract) == config and receipt["contract_sha256"] == _digest(contract), "contract")
    _check(receipt["selector_sha256"] == _digest(src / "diagnostic_select.py"), "selector changed")
    _check(_observe(root / "x-control") == receipt["x_control"] == "UNKNOWN", "X control")
    python = _load(root / "demo-python.json")
    _check(_load(root / "demo-sv.json") == dict(python, sv="27 runs matched Python"), "KIT alignment")
    private = _load(root / "private-results.json")
    with (root / "public/diagnostic.csv").open(newline="") as stream:
        public = list(csv.DictReader(stream))
    expected = {(p, policy, version) for p in config["protocols"] for policy in config["policies"]
                for version in range(9)}
    _check(len(private) == len(public) == len(expected), "incomplete matrix")
    citations = queries = replays = cycles = clean_failures = exclusions = 0
    for protocol, spec in config["protocols"].items():
        folder = root / protocol
        search = receipt["search"][protocol]
        _check(_digest(folder / "signatures.json") == search["table_sha256"] and
               _digest(folder / "policy.json") == search["plan_sha256"], "frozen plan")
        actions = _load(folder / "signatures.json")["actions"]
        _check(len(actions) == len(spec["actions"]) ** spec["slots"] == search["actions"], "space")
        _check(all(len(row["predictions"]) == len(spec["hypotheses"]) for row in actions), "dictionary")
        policies = _load(folder / "policy.json")["policies"]
        for row, released in zip(private, public):
            if row["protocol"] != protocol:
                continue
            version, policy = row["case"], row["policy"]
            key = (protocol, policy, version)
            _check(key in expected, "duplicate query group")
            expected.remove(key)
            group = "clean" if version == 0 else "development" if version <= 5 else "outside"
            _check(row["group"] == group and not row["verified"], "group or verification")
            _check(set(released) == set(row), "CSV schema")
            for k, v in row.items():
                if k == "case":
                    v = f'{group[0]}{(version-1) % 5 + 1 if version else 1:02d}'
                _check(released[k] == ("" if v is None else str(v)), "CSV value")
            plan = policies[policy]
            case_dir = folder / policy / str(version)
            events = _load(case_dir / "observations.json")
            _check(len(events) == config["query_limit"], "query budget")
            index = plan["first"]
            compatible = set(range(len(spec["hypotheses"])))
            first_correct = None
            query_cycles = replay_cycles = repeats = 0
            for turn, event in enumerate(events, 1):
                path = case_dir / f"q{turn}"
                observed = _observe(path)
                queries += 1
                _check(event["index"] == index and observed == event["accepted"] ==
                       row["first" if turn == 1 else "second"], "policy transition")
                _check(observed != "UNKNOWN", "incomplete simulation; inspect private errors")
                max_samples = sum("#4;" in s for s in (path / "bench.sv").read_text().splitlines())
                _check(max_samples == actions[index]["cost"][0], "sample budget")
                length = max_samples
                if observed.startswith("FAIL "):
                    citations += _prefix(path / "replay", observed, config["budget"])
                    length = int(observed.split()[1]) + 1
                    repeats += 1
                    replay_cycles += 1 + length
                query_cycles += 1 + length
                forecasts = actions[index]["predictions"]
                compatible &= {i for i, value in enumerate(forecasts) if value in (observed, "UNKNOWN")}
                _check(sorted(compatible) == event["compatible"], "unresolved set")
                if (group == "development" and compatible == {version-1}
                        and observed.startswith("FAIL ") and first_correct is None):
                    first_correct = turn
                index = plan["next"].get(observed, plan["next"]["UNKNOWN"])
            replays += repeats
            cycles += query_cycles + replay_cycles
            bad_exclusion = int(group == "development" and version-1 not in compatible)
            exclusions += bad_exclusion
            clean_failures += int(group == "clean" and repeats > 0)
            _check(row["detected"] == int(repeats > 0) and row["compatible"] == len(compatible)
                   and row["first_correct_query"] == first_correct and row["outside_exit"] == int(not compatible)
                   and (row["false_exclusion"] or 0) == bad_exclusion, "diagnostic metrics")
            _check(row["query_runs"] == 2 and row["query_cycles"] == query_cycles and
                   row["replay_runs"] == repeats and row["replay_cycles"] == replay_cycles and
                   row["total_runs"] == 2 + repeats and row["total_cycles"] == query_cycles + replay_cycles,
                   "per-case accounting")
        for policy, groups in receipt["protocols"][protocol].items():
            for group, summary in groups.items():
                subset = [r for r in private if (r["protocol"], r["policy"], r["group"]) ==
                          (protocol, policy, group)]
                _check(summary["cases"] == len(subset) and
                       summary["correct_after_two"] == sum(r["first_correct_query"] is not None for r in subset)
                       and summary["detected"] == sum(r["detected"] for r in subset), "aggregate results")
    totals = receipt["experiment"]
    _check(not expected and queries == totals["query_runs"] and replays == totals["replay_runs"]
           and cycles == totals["total_cycles"] and exclusions == totals["false_exclusions"], "totals")
    return dict(status="PASS", functional_runs=queries, prefix_runs=replays, sampled_cycles=cycles,
                citations=citations, citation_errors=0, budget_errors=0, clean_false_positives=clean_failures,
                development_false_exclusions=exclusions, matrix_cases=len(public), x_control="UNKNOWN",
                diagnostic_csv_sha256=_digest(root / "public/diagnostic.csv"),
                simulation_sha256=_digest(root / "simulation.json"))
