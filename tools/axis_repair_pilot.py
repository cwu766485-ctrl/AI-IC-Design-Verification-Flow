"""Run the two-model repair pilot on one pinned public AXI Stream benchmark."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

from runtime.model_adapter import discover_codex
from runtime.orchestration import EXECUTOR, PLANNER, public_stage
from tools.axis_repair_holdout import assess
from tools.rtl_repair_replay import compare_trace, pinned_case, simulate


MAX_ROUNDS = 2
MAX_CANDIDATES_PER_ROUND = 3
EDIT_TEXT = re.compile(r"[A-Za-z0-9_\s\[\](){}.,;:'=+*%&|^~!<>?\-/]+")
RTL_INTRINSIC = re.compile(r"\$(?:signed|unsigned|clog2|bits)\b")
UNSAFE_WORD = re.compile(r"\b(initial|final|always\w*|interface|module|endmodule|"
                         r"force|release|bind|fork|task|function|primitive)\b")


def apply_candidate(source, edits):
    if not isinstance(edits, list) or not 1 <= len(edits) <= 4:
        raise ValueError("a candidate must contain 1–4 edits")
    lines = source.splitlines(keepends=True)
    changed = set()
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"line", "old", "new"}:
            raise ValueError("edit fields must be line, old, new")
        index, old, new = edit["line"], edit["old"], edit["new"]
        if type(index) is not int or not 1 <= index <= len(lines) or index in changed:
            raise ValueError("invalid or repeated line number")
        if not isinstance(old, str) or old != lines[index - 1].strip():
            raise ValueError("edit anchor differs from the buggy RTL")
        if (not isinstance(new, str) or new == old
                or not EDIT_TEXT.fullmatch(RTL_INTRINSIC.sub("", new))
                or len(new) > 400 or "\n" in new or "\r" in new or UNSAFE_WORD.search(new)
                or any(marker in new for marker in ("//", "/*", "*/"))):
            raise ValueError("replacement must be a bounded RTL line")
        line = lines[index - 1]
        lines[index - 1] = line[:len(line) - len(line.lstrip())] + new.strip() + "\n"
        changed.add(index)
    return "".join(lines)


def parse_candidates(answer):
    answer = answer.strip()
    if answer.startswith("```json\n") and answer.endswith("\n```"):
        answer = answer[8:-4]
    result = json.loads(answer)
    if not isinstance(result, dict) or not isinstance(result.get("candidates"), list):
        raise ValueError("executor response must contain a candidates array")
    return result["candidates"][:MAX_CANDIDATES_PER_ROUND]


def plan_and_propose(cli, context, round_number, *, files=None):
    print(f"Round {round_number}: Astra planning", file=sys.stderr, flush=True)
    plan, planning = public_stage(
        cli, PLANNER, "Use only the supplied public data. Identify up to three plausible "
        "RTL repair hypotheses and the observations that distinguish them. "
        "Return a concise technical handoff.\n\n" + context,
    )
    print(f"Round {round_number}: Sol candidate generation", file=sys.stderr, flush=True)
    edit_scope = (
        f"Each edit also has file (one of {json.dumps(files)}). "
        "Use at most four edits per file and at most eight edits per candidate. " if files else
        "Use at most four edits per candidate. "
    )
    proposals, execution = public_stage(
        cli, EXECUTOR, "Use only the supplied public data and planner handoff. "
        "Return a JSON object with a candidates array, up to three entries. Each entry "
        "has an edits array of single-line replacements. Each edit has "
        "line (1-based), old (original full line, trimmed), new (replacement, trimmed). "
        + edit_scope +
        "Each new line must be nonempty and at most 400 characters, with no comments, "
        "simulation system calls, compiler directives, or quoted strings. Synthesizable "
        "intrinsics $signed, $unsigned, $clog2, and $bits are allowed. An originally blank line "
        "can anchor one new wire declaration. Keep the interface and test semantics.\n\n"
        + context + "\n\nPlanner handoff:\n" + plan,
    )
    return parse_candidates(proposals), [planning, execution]


def public_context(source, baseline_evidence, prior):
    numbered = "\n".join(f"{i}: {line}" for i, line in enumerate(source.splitlines(), 1))
    return (
        "Public AXI4-Stream down-conversion case. The test drives one 64-bit "
        "terminal beat with input TKEEP 00011111 into an 8-bit output. "
        "The downstream is ready. It expects the frame to end on the last "
        "valid byte, and the interface to become ready for the next frame.\n"
        f"Public baseline evidence: {json.dumps(baseline_evidence)}\n"
        f"Prior public candidate outcomes: {json.dumps(prior)}\n"
        f"Numbered buggy RTL:\n{numbered}"
    )


def evaluate(case, work, rtl, simulator):
    try:
        simulate(rtl, case / "tb.v", work, simulator)
        return compare_trace(case / "tb.csv", work / "output.txt")
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"oracle_pass": False, "status": "compile, simulation, or trace error"}


def restore_candidate(source, receipt):
    digest = receipt["selected_sha256"]
    seed = next((entry for entry in receipt["candidates"]
                 if digest and entry.get("sha256") == digest), None)
    if not seed:
        raise ValueError("selection receipt has no frozen candidate")
    rtl = apply_candidate(source, seed["edits"])
    if hashlib.sha256(rtl.encode()).hexdigest() != digest:
        raise ValueError("recorded candidate digest mismatch")
    return seed, rtl


def replay(case, output, simulator, receipt_path):
    receipt = json.loads(receipt_path.read_text())
    source = (case / "axis_adapter_bug_s3.v").read_text()
    selected, rtl = restore_candidate(source, receipt)
    output.mkdir()
    candidate = output / "frozen_axis_adapter.v"
    candidate.write_text(rtl)
    public = evaluate(case, output, candidate, simulator)
    probe = assess(candidate, output / "probe", simulator) if "probe" in selected else None
    replayed = {"sha256": selected["sha256"], "simulator": simulator,
                "public": public, "probe": probe}
    (output / "replay.json").write_text(json.dumps(replayed, indent=2) + "\n")
    (output / "selection.json").write_bytes(receipt_path.read_bytes())
    return 0 if public["oracle_pass"] and (probe is None or probe["status"] == "PASS") else 1


def run(case, output, simulator, rounds, seed_selection=None, feedback="structured"):
    source = (case / "axis_adapter_bug_s3.v").read_text()
    output.mkdir()
    baseline = output / "baseline"
    baseline.mkdir()
    baseline_evidence = evaluate(case, baseline, case / "axis_adapter_bug_s3.v", simulator)
    if baseline_evidence != {"oracle_pass": False, "first_mismatch_row": 8,
                             "signal": "input_axis_tready"}:
        raise ValueError("public baseline did not reproduce the pinned behavioral failure")

    cli = discover_codex()
    prior = []
    stages = []
    seen = set()
    if seed_selection:
        seed_receipt = json.loads((seed_selection / "selection.json").read_text())
        seed, seed_rtl = restore_candidate(source, seed_receipt)
        digest = seed["sha256"]
        work = output / "seed"
        work.mkdir()
        path = work / "axis_adapter.v"
        path.write_text(seed_rtl)
        prior.append({"round": 0, "sha256": digest, "edits": seed["edits"],
                      "public": evaluate(case, work, path, simulator),
                      "probe": assess(path, work / "probe", simulator)})
        seen.add(digest)
        write_receipt(output, prior, stages, simulator, None, feedback)

    for round_number in range(1, rounds + 1):
        visible = [
            {**entry, "probe": {"status": entry["probe"]["status"]}}
            if feedback == "coarse" and "probe" in entry else entry
            for entry in prior
        ]
        context = public_context(source, baseline_evidence, visible)
        if seed_selection:
            context += (
                "\n\nPublic probe contract: exercise 32-to-8 and 64-to-8 narrowing, with "
                "contiguous terminal TKEEP lengths from one byte through the full word. "
                "Downstream periodically stalls. Check the entire sequence of output "
                "handshakes, byte data, terminal TLAST/TUSER, and output stability during stalls. "
                "The known reference passes this public probe. A passing patch must "
                "satisfy the original public case and this probe."
            )
        proposals, receipts = plan_and_propose(cli, context, round_number)
        stages.extend(receipts)
        passing = []
        for index, candidate in enumerate(proposals, 1):
            try:
                if not isinstance(candidate, dict):
                    raise ValueError("invalid candidate object")
                rtl = apply_candidate(source, candidate.get("edits"))
            except ValueError as error:
                prior.append({"round": round_number, "candidate": index, "rejected": str(error)})
                continue
            digest = hashlib.sha256(rtl.encode()).hexdigest()
            if digest in seen:
                prior.append({"round": round_number, "candidate": index, "duplicate": digest})
                continue
            seen.add(digest)
            work = output / f"round-{round_number}-candidate-{index}"
            work.mkdir()
            path = work / "axis_adapter.v"
            path.write_text(rtl)
            result = evaluate(case, work, path, simulator)
            record = {"round": round_number, "candidate": index, "sha256": digest,
                      "edits": candidate["edits"], "public": result}
            prior.append(record)
            if result["oracle_pass"]:
                if seed_selection:
                    record["probe"] = assess(path, work / "probe", simulator)
                if not seed_selection or record["probe"]["status"] == "PASS":
                    passing.append((len(candidate["edits"]), index, path, digest))
        if passing:
            _, _, selected, digest = min(passing)
            (output / "frozen_axis_adapter.v").write_bytes(selected.read_bytes())
            write_receipt(output, prior, stages, simulator, digest,
                          feedback if seed_selection else None)
            return 0
        write_receipt(output, prior, stages, simulator, None,
                      feedback if seed_selection else None)
    return 1


def write_receipt(output, candidates, stages, simulator, selected, feedback=None):
    receipt = {"case": "axis-adapter-s3", "public_simulator": simulator,
               "model_stages": stages, "candidates": candidates,
               "selected_sha256": selected}
    if feedback is not None:
        receipt["feedback"] = feedback
    (output / "selection.json").write_text(json.dumps(receipt, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--simulator", choices=["iverilog", "vcs"], required=True)
    parser.add_argument("--rounds", type=int, choices=range(1, MAX_ROUNDS + 1), default=MAX_ROUNDS)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--seed-selection", type=Path,
                      help="Promote the short-frame bench to a public probe and replay an earlier selection")
    mode.add_argument("--replay-receipt", type=Path,
                      help="Rebuild and replay a published selection without invoking models")
    parser.add_argument("--feedback", choices=["coarse", "structured"], default="structured",
                        help="Seeded follow-up receives status only or status and first mismatch")
    args = parser.parse_args()
    try:
        case = pinned_case(args.artifact.resolve())
        if args.replay_receipt:
            return replay(case, args.out.resolve(), args.simulator, args.replay_receipt.resolve())
        return run(case, args.out.resolve(), args.simulator,
                   args.rounds, args.seed_selection.resolve() if args.seed_selection else None,
                   args.feedback)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"AXI pilot blocked: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
