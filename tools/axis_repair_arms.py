"""Run matched rule, LLM and mixed candidate arms on the development AXI case."""

import argparse
import hashlib
import json
import subprocess
import sys
from itertools import zip_longest
from pathlib import Path

from runtime.model_adapter import discover_codex
from tools.axis_repair_holdout import RELEASE_BENCH, assess
from tools.axis_repair_pilot import apply_candidate, evaluate, plan_and_propose, public_context
from tools.axis_v19_source import RTL, generate_rules
from tools.rtl_repair_replay import pinned_case
from tools import wb2axip_replay


CAP = 3


def rule_proposals(candidates, rtl=RTL):
    for edits in candidates:
        if any(edit.get("file") != rtl for edit in edits):
            raise ValueError("rule proposal targets a file outside the pinned manifest")
        yield "v19", [{"line": e["line"], "old": e["before"].strip(),
                       "new": e["after"].strip()} for e in edits]


def llm_proposals(receipt):
    for entry in receipt["candidates"]:
        yield "llm", entry.get("edits")


def mix(rules, llm):
    for pair in zip_longest(rules, llm):
        yield from (candidate for candidate in pair if candidate is not None)


def select_arm(case, source, output, proposals, simulator, filename=RTL):
    output.mkdir()
    seen = set()
    attempts = []
    duplicates = []
    passing = []
    for origin, edits in proposals:
        if len(attempts) == CAP:
            break
        record = {"origin": origin, "edits": edits}
        if edits is None:
            attempts.append({**record, "status": "REJECTED"})
            continue
        try:
            candidate = apply_candidate(source, edits)
        except ValueError as error:
            attempts.append({**record, "status": "REJECTED", "reason": str(error)})
            continue
        digest = hashlib.sha256(candidate.encode()).hexdigest()
        if digest in seen:
            duplicates.append({"origin": origin, "sha256": digest})
            continue
        seen.add(digest)
        slot = len(attempts) + 1
        workspace = output / f"candidate-{slot}"
        workspace.mkdir()
        rtl = workspace / filename
        rtl.write_text(candidate)
        result = evaluate(case, workspace, rtl, simulator)
        attempts.append({**record, "sha256": digest, "public": result})
        if result["oracle_pass"]:
            passing.append((len(edits), slot, digest, rtl))
    selected = None
    if passing:
        _, slot, digest, rtl = min(passing)
        (output / f"frozen_{filename}").write_bytes(rtl.read_bytes())
        selected = {"sha256": digest, "origin": attempts[slot - 1]["origin"], "slot": slot}
    return {"attempts": attempts, "duplicates": duplicates, "selected": selected}


def run(artifact, output, dependencies, simulator, llm_receipt, full_v19, benchmark):
    output.mkdir()
    if benchmark == wb2axip_replay.CASE:
        case = wb2axip_replay.prepare(artifact, output / "public-case")
        reference, buggy = wb2axip_replay.RTL, wb2axip_replay.BUGGY
        holdout = wb2axip_replay.HOLDOUT
        rule_settings = {"packet_writer": wb2axip_replay.write_packet,
                         "reference": reference, "buggy": buggy}
    else:
        case = pinned_case(artifact)
        reference, buggy = RTL, "axis_adapter_bug_s3.v"
        holdout = RELEASE_BENCH
        rule_settings = {}
    source = (case / buggy).read_text()
    rules = list(rule_proposals(generate_rules(case, output, dependencies, full_search=full_v19,
                                               **rule_settings), reference))
    if llm_receipt is None:
        baseline = output / "public-buggy"
        baseline.mkdir()
        evidence = evaluate(case, baseline, case / buggy, simulator)
        context = model_context(benchmark, source, evidence)
        candidates, stages = plan_and_propose(discover_codex(), context, 1)
        receipt = {"case": benchmark, "model_stages": stages,
                   "candidates": [entry if isinstance(entry, dict) else {} for entry in candidates]}
        (output / "llm-proposals.json").write_text(json.dumps(receipt, indent=2) + "\n")
    else:
        receipt = json.loads(llm_receipt.read_text())
    if receipt.get("case") != benchmark:
        raise ValueError("LLM receipt is for a different case")
    llm = list(llm_proposals(receipt))
    arms = {key: select_arm(case, source, output / key, proposals, simulator, reference)
            for key, proposals in (("A", rules), ("B", llm), ("C", mix(rules, llm)))}
    report = {"case": benchmark, "simulator": simulator, "candidate_slot_cap": CAP,
              "cohort": "seen-development", "llm_model_stages": receipt["model_stages"],
              "arms": arms}
    (output / "public-selection.json").write_text(json.dumps(report, indent=2) + "\n")

    qualification = {
        "reference": assess(case / reference, output / "holdout-reference", simulator, holdout),
        "buggy": assess(case / buggy, output / "holdout-buggy", simulator, holdout),
    }
    if [x["status"] for x in qualification.values()] != ["PASS", "FAIL"]:
        raise ValueError("development holdout controls failed qualification")
    for key, result in arms.items():
        if result["selected"] is None:
            result["holdout"] = {"status": "NO_CANDIDATE"}
            continue
        path = output / key / f"frozen_{reference}"
        if hashlib.sha256(path.read_bytes()).hexdigest() != result["selected"]["sha256"]:
            raise ValueError(f"arm {key} frozen candidate changed")
        result["holdout"] = assess(path, output / key / "holdout", simulator, holdout)
    report["holdout_qualification"] = qualification
    report["holdout_bench_sha256"] = hashlib.sha256(holdout.read_bytes()).hexdigest()
    (output / "comparison.json").write_text(json.dumps(report, indent=2) + "\n")


def model_context(benchmark, source, evidence):
    if "first_mismatch_row" not in evidence or evidence["oracle_pass"]:
        raise ValueError("public baseline did not reproduce a behavioral mismatch")
    if benchmark == wb2axip_replay.CASE:
        numbered = "\n".join(f"{i}: {line}" for i, line in enumerate(source.splitlines(), 1))
        return (
            "Public WB2AXIP AXI4-Stream master case. On backpressure the master must keep "
            "TVALID, TDATA, TSTRB, and TLAST stable until a handshake or reset. "
            "The author CSV contains a stalled transfer before reset. Its initialization row "
            "is used as a reset prelude; remaining sample indexes are zero-based.\n"
            f"Public baseline evidence: {json.dumps(evidence)}\nNumbered buggy RTL:\n{numbered}"
        )
    return public_context(source, evidence, [])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--v19-dependencies", type=Path, required=True)
    parser.add_argument("--simulator", choices=["iverilog", "vcs"], default="iverilog")
    parser.add_argument("--case", choices=["axis-adapter-s3", wb2axip_replay.CASE], default="axis-adapter-s3")
    parser.add_argument("--llm-receipt", type=Path, help="Replay the same recorded model proposals offline")
    parser.add_argument("--full-v19", action="store_true",
                        help="Also run the full upstream V1.9 search outside the matched arms")
    args = parser.parse_args()
    try:
        run(args.artifact.resolve(), args.out.resolve(), args.v19_dependencies.resolve(),
            args.simulator, args.llm_receipt, args.full_v19, args.case)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"AXI comparison blocked: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
