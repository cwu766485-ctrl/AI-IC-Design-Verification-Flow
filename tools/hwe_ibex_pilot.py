"""Freeze one dual-model patch for a qualified public HWE-Bench case."""

import argparse
import difflib
import hashlib
import json
import subprocess
import uuid
from pathlib import Path

from runtime.model_adapter import discover_codex
from tools.axis_repair_pilot import apply_candidate, plan_and_propose


FILES = {
    54: "rtl/ibex_compressed_decoder.sv",
    907: "rtl/ibex_prefetch_buffer.sv",
    1383: "rtl/ibex_decoder.sv",
    3059: "core/compressed_decoder.sv",
}


def read_public_rtl(label, image, filename, repo="ibex"):
    name = f"{label}-{uuid.uuid4().hex[:8]}"
    try:
        return subprocess.check_output([
            "docker", "run", "--rm", "--network", "none", "--name", name,
            "--label", f"aicflow.experiment={label}", "--entrypoint", "cat", image,
            f"/home/{repo}/{filename}",
        ], text=True, timeout=45)
    finally:
        subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=10)


def run(dataset, output, label, number):
    filename = FILES[number]
    org, repo = ("openhwgroup", "cva6") if number == 3059 else ("lowRISC", "ibex")
    image = f"hwebench/{org.lower()}_m_{repo}:pr-{number}"
    row = next(record for line in dataset.read_text().splitlines()
               if (record := json.loads(line))["number"] == number
               and record["org"] == org and record["repo"] == repo)
    source = read_public_rtl(label, image, filename, repo)
    output.mkdir()
    numbered = "\n".join(f"{index}: {line}" for index, line in enumerate(source.splitlines(), 1))
    context = (
        f"Public HWE-Bench {org}/{repo} issue. Only {filename} may be edited. "
        "Keep the decoder interface and existing behavior for instructions outside this issue.\n\n"
        f"Public issue description:\n{row['problem_statement']}\n\n"
        f"Numbered buggy RTL:\n{numbered}"
    )
    proposals, stages = plan_and_propose(discover_codex(), context, 1)
    verdicts = []
    selected = None
    # Choose before the official evaluator sees the candidate. No hidden feedback is used.
    for index, proposal in enumerate(proposals, 1):
        try:
            if not isinstance(proposal, dict):
                raise ValueError("invalid proposal")
            target = apply_candidate(source, proposal.get("edits"))
        except ValueError as error:
            verdicts.append({"candidate": index, "reason": str(error)})
            continue
        selected = "".join(difflib.unified_diff(
            source.splitlines(keepends=True), target.splitlines(keepends=True),
            f"a/{filename}", f"b/{filename}",
        ))
        verdicts.append({"candidate": index, "selected": True, "edits": proposal["edits"]})
        break
    if selected:
        patch = {"org": org, "repo": repo, "number": number, "fix_patch": selected}
        (output / "patches.jsonl").write_text(json.dumps(patch) + "\n")
    receipt = {"case": f"{org}/{repo}:pr-{number}", "image": image, "file": filename,
               "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
               "patch_sha256": hashlib.sha256(selected.encode()).hexdigest() if selected else None,
               "model_stages": stages, "candidates": verdicts}
    (output / "selection.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return 0 if selected else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--case", type=int, choices=FILES, default=54)
    args = parser.parse_args()
    return run(args.dataset, args.out, args.label, args.case)


if __name__ == "__main__":
    raise SystemExit(main())
