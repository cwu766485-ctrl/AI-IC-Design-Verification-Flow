#!/usr/bin/env python3
"""Evaluator-side M4.1 harness. Run only in the trusted evaluator environment."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from blind_debug_benchmark import BenchmarkInputError, score_response, _validate_expected

UNKNOWN = "UNKNOWN"
STAGES = {"compile", "failed_seed", "directed", "hidden_random", "mandatory"}
FATAL = re.compile(
    r"(?im)^\s*(?:UVM_(?:ERROR|FATAL)\s+[^\s:]|"
    r"(?:fatal|error)(?:\s*[:\[]|-\[|\b.*\$fatal)|"
    r".*assertion.*(?:failed|failure)|.*license.*(?:failed|denied|unavailable))"
)
UVM_TOTAL = re.compile(r"(?m)^\s*UVM_(?:ERROR|FATAL)\s*:\s*(\d+)\s*$")
PROTECTED_RTL = re.compile(
    r"\b(?:assert|assume|cover|bind|property|sequence)\b|"
    r"\$(?:fatal|error|warning|finish|stop|exit)|"
    r"`(?:ifn?def|elsif|else|endif|define|undef|include)\b|"
    r"(?:translate_off|translate_on|synthesis\s+off|synthesis\s+on)"
)
TELEMETRY_FIELDS = (
    "model_identifier", "reasoning_effort", "input_tokens", "output_tokens",
    "tool_calls", "simulation_count", "wall_clock_seconds", "eda_runtime_seconds",
    "failure_classification", "diagnosis_accuracy", "patch_correctness",
    "regression_outcome", "evidence_completeness",
)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text())


def write(path, data):
    with Path(path).open("x") as stream:
        json.dump(data, stream, indent=2, sort_keys=True)
        stream.write("\n")
    Path(path).chmod(0o400)


def inventory(root):
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise BenchmarkInputError("invalid snapshot root")
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise BenchmarkInputError("nonregular artifact: " + str(path))
        if any(part in {".git", "__pycache__"} for part in path.relative_to(root).parts):
            raise BenchmarkInputError("history/cache in packet")
        if path.is_file():
            result[path.relative_to(root).as_posix()] = sha(path)
    return result


def check_tree(root, expected):
    if inventory(root) != expected:
        raise BenchmarkInputError("snapshot hash or file set changed")


def seal(root):
    for path in sorted(Path(root).rglob("*"), reverse=True):
        path.chmod(0o500 if path.is_dir() else 0o400)
    Path(root).chmod(0o500)


def copy_snapshot(source, destination, files):
    source = Path(source).resolve()
    destination = Path(destination)
    if len(files) != len(set(files)):
        raise BenchmarkInputError("duplicate source path")
    for name in files:
        relative = Path(name)
        path = source / relative
        if (relative.is_absolute() or ".." in relative.parts or
                not path.resolve().is_relative_to(source) or
                not path.is_file() or any(p.is_symlink() for p in
                    [path, *path.parents] if p != source and p.is_relative_to(source))):
            raise BenchmarkInputError("unsafe source path: " + name)
    destination.mkdir()
    for name in files:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, target)


def outcome(exit_code, log, required, *, uvm=False, expected_diagnostics=()):
    # Negative-control stages may require specific diagnostic lines, exactly once.
    for pattern in expected_diagnostics:
        matches = list(re.finditer(pattern, log, re.M))
        if len(matches) != 1:
            return "FAIL"
        start, end = matches[0].span()
        log = log[:start] + log[end:]
    if exit_code != 0 or FATAL.search(log) or any(int(n) for n in UVM_TOTAL.findall(log)):
        return "FAIL"
    if uvm and any(len(re.findall(r"(?m)^\s*UVM_" + level + r"\s*:\s*0\s*$", log)) != 1
                   for level in ("ERROR", "FATAL")):
        return "FAIL"
    return "PASS" if required and all(re.search(marker, log, re.M) for marker in required) else "FAIL"


def execute(work, stage, log, *, env=None):
    started = time.monotonic()
    with Path(log).open("x") as stream:
        try:
            rc = subprocess.run(stage["argv"], cwd=work, env=env, stdout=stream,
                                stderr=subprocess.STDOUT,
                                timeout=stage.get("timeout", 300)).returncode
        except (OSError, subprocess.TimeoutExpired) as error:
            stream.write(str(error))
            rc = UNKNOWN
    result = Path(log).read_text(errors="replace")
    return {"name": stage["name"], "kind": stage["kind"], "argv": stage["argv"],
            "exit_code": rc, "seconds": round(time.monotonic() - started, 3),
            "log_sha256": sha(log), "status": outcome(rc, result, stage["required"],
                                                       uvm=stage.get("uvm", False),
                                                       expected_diagnostics=stage.get("expected_diagnostics", ()))}


def prepare(config, destination):
    """Reproduce first, then seal only approved inputs. Private config stays outside."""
    cfg = read(config)
    destination = Path(destination).resolve()
    destination.mkdir(mode=0o700)
    private = destination / "evaluator"
    private.mkdir(mode=0o700)
    packet = destination / "packet"
    packet.mkdir()
    for name in cfg["files"]:
        path = Path(name)
        if (path.suffix.lower() not in {".v", ".sv", ".vh", ".svh", ".f", ".vhd", ".vhdl", ".py", ".c", ".h"} or
                re.search(r"(?i)(answer|reference.patch|diagnosis|known.fault|before.fix|after.fix)", name)):
            raise BenchmarkInputError("unapproved input type or answer-bearing path: " + name)
    copy_snapshot(cfg["source"], packet / "source", cfg["files"])
    shutil.copyfile(cfg["spec"], packet / "design_spec.md")
    baseline = private / "baseline"
    shutil.copytree(packet / "source", baseline)
    compile_stage, fail_stage = cfg["stages"][:2]
    if [compile_stage["kind"], fail_stage["kind"]] != ["compile", "failed_seed"]:
        raise BenchmarkInputError("first stages must be compile and failed_seed")
    results = [execute(baseline, compile_stage, private / "compile.log")]
    status = "BLOCKED"
    if results[0]["status"] == "PASS":
        results.append(execute(baseline, fail_stage, private / "failure.log"))
        log = (private / "failure.log").read_text(errors="replace")
        if (results[-1]["status"] == "FAIL" and results[-1]["exit_code"] != UNKNOWN
                and re.search(cfg["failure_signature"], log, re.M)):
            status = "PASS"
            shutil.copyfile(private / "failure.log", packet / "failure.log")
    write(private / "baseline.json", {"status": status, "stages": results})
    if status != "PASS":
        return {"status": status, "phase": "failure_reproduction"}
    if cfg.get("public_waveform"):
        wave_name = Path(cfg["public_waveform"])
        source = baseline / wave_name
        if (wave_name.is_absolute() or ".." in wave_name.parts or wave_name.suffix.lower() != ".vcd"
                or source.is_symlink() or not source.resolve().is_relative_to(baseline.resolve()) or not source.is_file()):
            raise BenchmarkInputError("public waveform missing or invalid")
        shutil.copyfile(source, packet / "waveform.vcd")
    forbidden = cfg.get("forbidden_fragments", [])
    for path in packet.rglob("*"):
        if path.is_file() and forbidden and any(fragment and fragment in path.read_text(errors="replace")
                                                for fragment in forbidden):
            raise BenchmarkInputError("curator-designated answer material in packet")
    public = {"schema_version": 1, "challenge_id": cfg["challenge_id"],
              "seed": cfg["seed"], "commands": [compile_stage["argv"], fail_stage["argv"]],
              "inputs": inventory(packet)}
    write(packet / "challenge.json", public)
    # Explicit curator review includes content, filenames, comments and raw log.
    write(private / "seal.json", {"files": inventory(packet), "config_sha256": sha(config)})
    seal(packet)
    return {"status": "PASS", "phase": "failure_reproduction", "packet": str(packet)}


def default_runtime():
    """Generic AICFlow subset without task-specific examples or scorer sources."""
    root = Path(__file__).resolve().parents[3]
    eda = "skills/eda-tool-engineering/"
    verify = "skills/verification-closure/"
    files = ["aicflow", eda + "SKILL.md", verify + "SKILL.md",
             eda + "references/project-eda-contract.md",
             eda + "references/tool-capability-matrix.md",
             verify + "references/plan-schema.md",
             verify + "scripts/verification_closure.py",
             "skills/rtl-ppa-optimization/scripts/optimization_readiness.py"]
    files.extend(eda + "scripts/" + name for name in (
        "check_environment.py", "eda-env.sh", "eda.py", "eda_config.py",
        "eda_runner.py", "eda_runtime.py", "flow_engine.py", "stage_runtime.py"))
    return {"source": str(root), "files": files}


def handoff(config, destination, export, arm, settings=None, *, lightweight=False, runtime_override=None):
    """Export to an external fresh session. No process is launched on this host."""
    cfg = read(config)
    root = Path(destination)
    receipt = read(root / "evaluator/seal.json")
    check_tree(root / "packet", receipt["files"])
    if sha(config) != receipt["config_sha256"]:
        raise BenchmarkInputError("evaluator config changed")
    if cfg.get("leakage_review") != "PASS":
        raise BenchmarkInputError("content leakage review required")
    export = Path(export)
    if export.exists() or export.resolve().is_relative_to(root.resolve()):
        raise BenchmarkInputError("handoff must be new and outside evaluator workspace")
    export.mkdir(mode=0o700)
    shutil.copytree(root / "packet", export / "input")
    if arm == "B" and not lightweight:
        runtime = runtime_override or cfg.get("runtime", default_runtime())
        copy_snapshot(runtime["source"], export / "runtime", runtime["files"])
    settings = settings or {"model": cfg["model"], "budget": cfg["budget"],
                            "reasoning_effort": cfg.get("reasoning_effort", UNKNOWN)}
    write(export / "session.json", {"arm": arm, "challenge_id": cfg["challenge_id"],
                                    **settings,
                                    "task": "Return diagnosis.json (schema_version=1, challenge_id, root_cause_class, primary_module, primary_signal, causal_facts, patch_invariants, revalidation_stages) and candidate.diff against source/. Preserve all behavior and checkers."})
    seal(export)
    export_manifest = inventory(export)
    write(root / "evaluator" / (arm + "-handoff.json"),
          {"files": export_manifest, "challenge_id": cfg["challenge_id"],
           "packet_sha256": sha(root / "packet/challenge.json"),
           **settings})
    return {"status": "BLOCKED", "phase": "independent_agent_execution",
            "export": str(export), "sha256_manifest": export_manifest,
            "reason": "Requires a fresh external session with exclusive access to this export."}


def freeze(config, destination, response, arm, attestation):
    cfg = read(config)
    root = Path(destination)
    response = Path(response)
    receipt = read(root / "evaluator/seal.json")
    if sha(config) != receipt["config_sha256"]:
        raise BenchmarkInputError("evaluator config changed")
    check_tree(root / "packet", receipt["files"])
    handoff_receipt = root / "evaluator" / (arm + "-handoff.json")
    evidence = read(attestation)
    if Path(attestation).resolve().is_relative_to(response.resolve()):
        raise BenchmarkInputError("session attestation must come from the trusted evaluator")
    settings = read(handoff_receipt)
    if (settings["model"] == UNKNOWN or settings["budget"] == UNKNOWN or
            evidence.get("handoff_sha256") != sha(handoff_receipt)):
        raise BenchmarkInputError("unmatched session handoff or unknown experiment settings")
    if (evidence.get("isolation_review") != "PASS" or
            evidence.get("challenge_id") != cfg["challenge_id"] or
            evidence.get("arm") != arm or not evidence.get("session_id") or
            evidence.get("model") != settings["model"] or evidence.get("budget") != settings["budget"] or
            evidence.get("reasoning_effort", UNKNOWN) != settings["reasoning_effort"]):
        raise BenchmarkInputError("trusted evaluator session evidence is incomplete or unmatched")
    diagnosis = read(response / "diagnosis.json")
    fields = {k: v for k, v in diagnosis.items() if k not in {"schema_version", "challenge_id", "diagnosis_details"}}
    _validate_expected(fields)
    if "diagnosis_details" in diagnosis:
        # V1 extensions are validated without changing M4's scoring fields.
        # Legacy skill-only installations can still freeze v1 responses.
        sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
        from runtime.diagnosis import validate_details
        validate_details(diagnosis["diagnosis_details"], root / "packet")
    if diagnosis.get("challenge_id") != cfg["challenge_id"] or diagnosis.get("schema_version") != 1:
        raise BenchmarkInputError("diagnosis identity mismatch")
    target = root / "evaluator" / arm
    files = ["diagnosis.json"]
    if (response / "candidate.diff").exists() or not evidence.get("diagnosis_only", False):
        files.append("candidate.diff")
    copy_snapshot(response, target, files)
    shutil.copyfile(attestation, target / "session-evidence.json")
    write(target / "frozen.json", inventory(target))
    seal(target)
    write(root / "evaluator" / (arm + "-freeze-receipt.json"),
          {"frozen_manifest_sha256": sha(target / "frozen.json")})
    return {"status": "PASS", "phase": "response_frozen", "sha256": sha(target / "diagnosis.json")}


def frozen_response(root, arm):
    target = Path(root) / "evaluator" / arm
    receipt = read(Path(root) / "evaluator" / (arm + "-freeze-receipt.json"))
    digest = sha(target / "frozen.json")
    if digest != receipt["frozen_manifest_sha256"]:
        raise BenchmarkInputError("frozen response manifest changed")
    hashes = read(target / "frozen.json")
    check_tree(target, {**hashes, "frozen.json": digest})
    return target


def integrity(before, after, allowed):
    original, changed = inventory(before), inventory(after)
    if original.keys() != changed.keys():
        raise BenchmarkInputError("candidate added or deleted files")
    differences = [name for name in original if original[name] != changed[name]]
    if not differences or not set(differences) <= set(allowed):
        raise BenchmarkInputError("candidate changed non-RTL inputs or is empty")
    for name in differences:
        if Path(name).suffix.lower() not in {".v", ".sv", ".vh", ".svh", ".vhd", ".vhdl"}:
            raise BenchmarkInputError("candidate modified non-RTL file")
        old = (Path(before) / name).read_text()
        new = (Path(after) / name).read_text()
        protected = lambda s: [line.strip() for line in s.splitlines() if PROTECTED_RTL.search(line)]
        if protected(old) != protected(new):
            raise BenchmarkInputError("candidate changed assertion/checker directives")
    return differences


def validate(config, destination, arm):
    cfg = read(config)
    root = Path(destination)
    receipt = read(root / "evaluator/seal.json")
    if sha(config) != receipt["config_sha256"]:
        raise BenchmarkInputError("evaluator config changed")
    check_tree(root / "packet", receipt["files"])
    response = frozen_response(root, arm)
    if not (response / "candidate.diff").is_file():
        return {"status": "NOT_RUN", "reason": "independent session returned diagnosis only"}
    stages = cfg["stages"]
    if (set(stage["kind"] for stage in stages) != STAGES or
            len({s["name"] for s in stages}) != len(stages) or
            any(not re.fullmatch(r"[A-Za-z0-9_-]+", s["name"]) for s in stages) or
            len({tuple(s["argv"]) for s in stages if s["kind"] != "compile"}) < 4):
        raise BenchmarkInputError("regression plan incomplete or duplicate stage")
    output = root / "evaluator" / (arm + "-validation")
    output.mkdir()
    candidate = output / "candidate"
    shutil.copytree(root / "packet/source", candidate)
    for path in [candidate, *candidate.rglob("*")]:
        path.chmod(0o700 if path.is_dir() else 0o600)
    # git apply operates without repository history; post-apply inventory is authoritative.
    subprocess.run(["git", "apply", "--", str((response / "candidate.diff").resolve())],
                   cwd=candidate, check=True, capture_output=True)
    changed = integrity(root / "packet/source", candidate, cfg["patchable_rtl"])
    for fixture in cfg.get("private_fixtures", []):
        name = Path(fixture["path"])
        source = Path(fixture["source"])
        if (name.is_absolute() or ".." in name.parts or (candidate / name).exists()
                or source.is_symlink() or sha(source) != fixture["sha256"]):
            raise BenchmarkInputError("private regression fixture changed or overlaps public source")
        target = candidate / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    hashes = inventory(candidate)
    results = []
    for stage in stages:
        # Each command executes copied source; generated files cannot contaminate the seal.
        results.append(execute(candidate, stage, output / (stage["name"] + ".log")))
        for name, digest in hashes.items():
            if not (candidate / name).is_file() or sha(candidate / name) != digest:
                raise BenchmarkInputError("validation modified source: " + name)
        if results[-1]["status"] != "PASS":
            break
    passed = len(results) == len(stages) and all(r["status"] == "PASS" for r in results)
    report = {"status": "PASS" if passed else "FAIL", "stages": results,
              "changed_rtl": changed, "candidate_source_hashes": hashes,
              "semantic_integrity_review": "NOT_RUN",
              "patch_correctness": "NOT_RUN" if passed else "FAIL"}
    report["telemetry"] = telemetry(read(response / "session-evidence.json"),
                                    results, report["status"])
    write(output / "validation.json", report)
    return report


def telemetry(session=None, stages=(), regression=UNKNOWN):
    """Unknown agent measurements remain unknown; evaluator counts are separate."""
    session = session or {}
    record = {field: session.get(field, UNKNOWN) for field in TELEMETRY_FIELDS}
    record["regression_outcome"] = regression
    record["evaluation_simulation_count"] = sum(s["kind"] != "compile" for s in stages)
    record["evaluation_eda_runtime_seconds"] = round(sum(s["seconds"] for s in stages), 3)
    return record


def comparison(a, b, *, diagnosis_only=False):
    """Compare only matched, independently executed, fully reviewed trials."""
    match = ("challenge_id", "packet_sha256", "model_identifier", "reasoning_effort",
             "budget", "scoring_sha256", "regression_plan_sha256")
    metrics = ("input_tokens", "output_tokens", "tool_calls", "simulation_count",
               "wall_clock_seconds", "eda_runtime_seconds")
    outcomes = (("diagnosis_accuracy",) if diagnosis_only else
                ("diagnosis_accuracy", "patch_correctness", "regression_outcome"))
    if (a.get("arm") != "A" or b.get("arm") != "B" or
            any(a.get(field, UNKNOWN) == UNKNOWN or a.get(field) != b.get(field)
                for field in match) or
            any(row.get("independent_execution") != "PASS" or
                row.get("evidence_completeness") != "PASS" or
                any(row.get(field, UNKNOWN) in (UNKNOWN, "NOT_RUN", "BLOCKED")
                    for field in outcomes) or
                any(type(row.get(metric)) not in (int, float) or row[metric] < 0
                    for metric in metrics) for row in (a, b)) or
            not a.get("session_id") or not b.get("session_id") or
            a["session_id"] == b["session_id"]):
        return {"status": "NOT_COMPARABLE"}
    return {"status": "PASS", "deltas_B_minus_A": {m: b[m] - a[m] for m in metrics},
            "outcomes": {row["arm"]: {field: row[field] for field in outcomes}
                         for row in (a, b)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("prepare", "handoff", "freeze", "score", "validate"):
        cmd = sub.add_parser(action)
        cmd.add_argument("config")
        cmd.add_argument("destination")
        if action != "prepare":
            cmd.add_argument("--arm", choices=["A", "B"], required=True)
        if action == "handoff":
            cmd.add_argument("--export", required=True)
            cmd.add_argument("--model")
            cmd.add_argument("--reasoning-effort")
            cmd.add_argument("--budget-json")
        if action == "freeze":
            cmd.add_argument("--response", required=True)
            cmd.add_argument("--attestation", required=True)
        if action == "score":
            cmd.add_argument("--key", required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        result = prepare(args.config, args.destination)
    elif args.action == "handoff":
        settings = None
        if any((args.model, args.reasoning_effort, args.budget_json)):
            if not all((args.model, args.reasoning_effort, args.budget_json)):
                parser.error("supply model, reasoning effort and budget JSON together")
            settings = {"model": args.model, "reasoning_effort": args.reasoning_effort,
                        "budget": read(args.budget_json)}
        result = handoff(args.config, args.destination, args.export, args.arm, settings)
    elif args.action == "freeze":
        result = freeze(args.config, args.destination, args.response, args.arm, args.attestation)
    elif args.action == "score":
        cfg = read(args.config)
        root = Path(args.destination)
        receipt = read(root / "evaluator/seal.json")
        if sha(args.config) != receipt["config_sha256"]:
            raise BenchmarkInputError("evaluator config changed")
        if (Path(args.key).resolve().is_relative_to((root / "packet").resolve()) or
                cfg.get("answer_key_sha256") != sha(args.key)):
            raise BenchmarkInputError("answer key must be private and pinned before handoff")
        target = frozen_response(root, args.arm)
        result = score_response(args.key, target / "diagnosis.json")
        write(root / "evaluator" / (args.arm + "-score.json"), result)
    else:
        result = validate(args.config, args.destination, args.arm)
    print(json.dumps(result, indent=2))
    return 0 if result.get("status") in ("PASS", "SCORED") else 1


if __name__ == "__main__":
    raise SystemExit(main())
