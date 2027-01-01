"""Run the public-probe A/B/C comparison for HWE-Bench Ibex PR 907."""

import argparse
import difflib
import hashlib
import json
import subprocess
from pathlib import Path

from runtime.model_adapter import discover_codex
from tools.axis_repair_arms import CAP, mix
from tools.axis_repair_pilot import apply_candidate, plan_and_propose
from tools.axis_v19_source import generate_rules
from tools.hwe_ibex_pilot import read_public_rtl


NUMBER = 907
IMAGE = "hwebench/lowrisc_m_ibex:pr-907"
FILES = ("ibex_prefetch_buffer.sv", "ibex_fetch_fifo.sv")
HEADER = "prim_assert.sv"
RULE_HEADER = "prim_assert.svh"
BENCH = Path(__file__).with_name("ibex_prefetch_probe.sv").resolve()


def write_packet(case, output, source):
    output.mkdir()
    for name in FILES:
        text = (source.parent / name).read_text().replace(f'"{HEADER}"', f'"{RULE_HEADER}"')
        (output / name).write_text(text)
    (output / RULE_HEADER).write_text("`define SYNTHESIS\n" + (case / HEADER).read_text())
    (output / "bench.sv").write_text("`define AICFLOW_MEASURE\n" + BENCH.read_text())
    (output / "case.json").write_text(json.dumps({
        "top": "ibex_prefetch_buffer", "observe": "instr_req_o",
        "outputs": ["instr_req_o", "instr_addr_o", "valid_o", "addr_o", "rdata_o"],
        "files": list(FILES), "headers": [RULE_HEADER], "expected": [7, 7],
    }))


def public_probe(case, rtl, work, *, bench=BENCH):
    work.mkdir()
    for name, content in rtl.items():
        (work / name).write_text(content)
    command = ["iverilog", "-g2012", "-DSYNTHESIS", "-I", str(case), "-s", "tb",
               "-o", "probe", str(bench), *FILES]
    build = subprocess.run(command, cwd=work, capture_output=True, text=True, timeout=20)
    (work / "compile.log").write_text(build.stdout + build.stderr)
    if build.returncode:
        return {"status": "COMPILE_FAIL"}
    simulation = subprocess.run(["vvp", "./probe"], cwd=work, capture_output=True,
                                text=True, timeout=20)
    (work / "simulation.log").write_text(simulation.stdout + simulation.stderr)
    lines = simulation.stdout.splitlines()
    measurements = [line for line in lines if line.startswith(("AICFLOW_PROBE ", "AICFLOW_ASSEMBLY "))]
    if "AICFLOW_PROBE_FAIL" in simulation.stdout:
        status = "FAIL"
    elif "AICFLOW_PROBE_PASS" in lines and simulation.returncode == 0:
        status = "PASS"
    else:
        status = "BLOCKED"
    return {"status": status, "measurements": measurements}


def apply_edits(sources, edits):
    if not isinstance(edits, list) or not 1 <= len(edits) <= 8:
        raise ValueError("expected one to eight file-bound edits")
    grouped = {}
    for entry in edits:
        if not isinstance(entry, dict) or set(entry) != {"file", "line", "old", "new"}:
            raise ValueError("invalid file-bound edit")
        name = entry["file"]
        if not isinstance(name, str) or name not in sources:
            raise ValueError("edit outside public RTL scope")
        grouped.setdefault(name, []).append({key: entry[key] for key in ("line", "old", "new")})
    return {name: apply_candidate(text, grouped[name]) if name in grouped else text
            for name, text in sources.items()}


def rule_proposals(candidates):
    for edits in candidates:
        yield "v19", [{"file": e["file"], "line": e["line"], "old": e["before"].strip(),
                       "new": e["after"].strip()} for e in edits]


def select_arm(case, sources, folder, proposals, *, checker=None, probe_budget=None):
    folder.mkdir()
    verdicts = []
    seen = set()
    passing = []
    duplicates = 0
    budget_limited = False
    for origin, edits in proposals:
        if len(verdicts) == CAP:
            break
        record = {"origin": origin, "edits": edits}
        try:
            target = apply_edits(sources, edits)
        except ValueError as error:
            verdicts.append({**record, "rejected": str(error)})
            continue
        patch = "".join(
            "".join(difflib.unified_diff(sources[name].splitlines(keepends=True),
                                         target[name].splitlines(keepends=True),
                                         f"a/rtl/{name}", f"b/rtl/{name}"))
            for name in FILES
        )
        digest = hashlib.sha256(patch.encode()).hexdigest()
        if digest in seen:
            duplicates += 1
            continue
        seen.add(digest)
        slot = len(verdicts) + 1
        worst_case = 2 if checker is not None else 1
        if probe_budget is not None and probe_budget < worst_case:
            budget_limited = True
            break
        if checker is not None:
            report = checker(target, folder / f"checker-{slot}", digest)
            if probe_budget is not None:
                probe_budget -= report["simulations"]
            record["semantic_checker"] = report
            if report["decision"] == "REJECT":
                verdicts.append({**record, "patch_sha256": digest, "rejected": "HARDWARE_CONTRACT"})
                continue
        result = public_probe(case, target, folder / f"candidate-{slot}")
        if probe_budget is not None:
            probe_budget -= 1
        verdicts.append({**record, "patch_sha256": digest, "probe": result})
        if result["status"] == "PASS":
            passing.append((len(edits), slot, patch, digest))
    selected = None
    if passing:
        _, slot, patch, digest = min(passing)
        model_patch = {"org": "lowRISC", "repo": "ibex", "number": NUMBER, "fix_patch": patch}
        (folder / "patches.jsonl").write_text(json.dumps(model_patch) + "\n")
        selected = {"slot": slot, "sha256": digest, "origin": verdicts[slot - 1]["origin"]}
    return {"attempts": verdicts, "selected": selected, "duplicates": duplicates,
            "budget_limited": budget_limited}


def run(dataset, prior_path, output, deps, label, llm_receipt=None):
    row = next(r for line in dataset.read_text().splitlines()
               if (r := json.loads(line))["number"] == NUMBER
               and r["org"] == "lowRISC" and r["repo"] == "ibex")
    output.mkdir()
    private = output / "controls"
    reference = private / "rtl"
    reference.mkdir(parents=True)
    public = output / "public"
    public.mkdir()
    sources = {name: read_public_rtl(label, IMAGE, f"rtl/{name}") for name in FILES}
    for name, content in sources.items():
        (public / name).write_text(content)
        (reference / name).write_text(content)
    header_path = f"vendor/lowrisc_ip/prim/rtl/{HEADER}"
    (public / HEADER).write_text(read_public_rtl(label, IMAGE, header_path))
    subprocess.run(["git", "apply", *[f"--include=rtl/{name}" for name in FILES]],
                   cwd=private, input=row["fix_patch"], text=True, check=True)
    expected = {name: (reference / name).read_text() for name in FILES}
    baseline = public_probe(public, sources, output / "probe-buggy")
    positive = public_probe(public, expected, output / "probe-reference")
    prior = json.loads(prior_path.read_text())
    if (prior["case"] != "lowRISC/ibex:pr-907"
            or prior["source_sha256"] != hashlib.sha256(sources[FILES[0]].encode()).hexdigest()):
        raise ValueError("prior candidate receipt does not match the pinned buggy source")
    previous_edits = next(item["edits"] for item in prior["candidates"] if item.get("selected"))
    prior_variant = apply_edits(sources, [{"file": FILES[0], **edit} for edit in previous_edits])
    failed_patch = public_probe(public, prior_variant, output / "probe-old-candidate")
    if (baseline["status"], positive["status"], failed_patch["status"]) != ("FAIL", "PASS", "FAIL"):
        raise ValueError("public probe controls failed")
    rules = list(rule_proposals(generate_rules(
        public, output, deps, full_search=True, packet_writer=write_packet,
        reference=FILES[0], buggy=FILES[0], reference_case=reference,
    )))
    numbered = "\n\n".join(
        f"File {name}\n" + "\n".join(f"{i}: {line}" for i, line in enumerate(content.splitlines(), 1))
        for name, content in sources.items()
    )
    context = (
        f"Public issue description:\n{row['problem_statement']}\n\n"
        "Public probe: grant addresses 0x100 and 0x104 with decode stalled, then return "
        "0x00000013 and 0x00930001. Re-enable requests while the two words are buffered. "
        "Expect a request for 0x108 while 0x100 remains the head. Then grant it, consume "
        "the aligned instruction and C.NOP, and return 0xcafe1234. Expect valid instruction "
        "0x12340093 at PC 0x106. Preserve response capacity and all other behavior.\n"
        f"Buggy probe: {json.dumps(baseline)}\n"
        f"Prior candidate edits and its public probe: {json.dumps(previous_edits)} "
        f"{json.dumps(failed_patch)}\n\n{numbered}"
    )
    if llm_receipt is not None:
        stored = json.loads(llm_receipt.read_text())
        if stored.get("case") != "lowRISC/ibex:pr-907":
            raise ValueError("model receipt covers a different case")
        proposals, stages = stored["candidates"], stored["model_stages"]
    else:
        proposals, stages = plan_and_propose(discover_codex(), context, 1, files=FILES)
    (output / "llm-proposals.json").write_text(json.dumps({
        "case": "lowRISC/ibex:pr-907", "candidates": proposals, "model_stages": stages,
    }, indent=2) + "\n")
    llm = [("llm", p.get("edits") if isinstance(p, dict) else None) for p in proposals]
    arms = {name: select_arm(public, sources, output / name, candidates)
            for name, candidates in (("A", rules), ("B", llm), ("C", mix(rules, llm)))}
    report = {"case": "lowRISC/ibex:pr-907", "candidate_slot_cap": CAP, "model_stages": stages,
              "controls": {"buggy": baseline, "reference": positive, "previous_patch": failed_patch},
              "bench_sha256": hashlib.sha256(BENCH.read_bytes()).hexdigest(), "arms": arms}
    (output / "selection.json").write_text(json.dumps(report, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--previous-selection", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--v19-dependencies", type=Path, required=True)
    parser.add_argument("--llm-receipt", type=Path)
    parser.add_argument("--label", required=True)
    args = parser.parse_args()
    run(args.dataset.resolve(), args.previous_selection.resolve(), args.out.resolve(),
        args.v19_dependencies.resolve(), args.label, args.llm_receipt)


if __name__ == "__main__":
    main()
