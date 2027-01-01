"""Adapt the pinned AXI author stimulus to the frozen V1.9 candidate API."""

import csv
import json
import os
import re
import subprocess
import sys
import tarfile
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory


FROZEN_V19 = "f1faa5ab3e1b45c721764aad86b031477c8c95d3"
RTL = "axis_adapter.v"
OUTPUTS = ("input_axis_tready", "output_axis_tvalid", "output_axis_tlast",
           "output_axis_tkeep", "output_axis_tuser", "output_axis_tdata")
WIDTHS = (1, 1, 1, 1, 1, 8)
BRIDGE = """
import json
import subprocess
import sys
from pathlib import Path
from tools.v14r5.packet import measure, packet
from tools.v14r6.observe import record
from tools.v161.edits import portfolios
from tools.v17.links import links
from tools.v17.vocabulary import expansions, ordered
from tools.v18 import generate, routing
from tools.v18.search import interleave
from tools.v19.search import alternate, new_candidates, run

public, reference = map(Path, sys.argv[1:3])
full_search = sys.argv[3] == "full"
case = json.loads((public / "case.json").read_text())
expected = case["expected"]
try:
    golden, golden_width = measure(reference)
    assert golden == expected, "reference does not satisfy translated public oracle"
    trace = record(public)
except subprocess.CalledProcessError as error:
    sys.stderr.buffer.write(error.stderr or b"")
    raise
assert trace["width"] == golden_width and trace["values"] != expected, "invalid public trace"
channels, _ = alternate(public, case, trace)
new = new_candidates(channels, "blocks")
graph = links(public, trace)
prior, _ = portfolios(public, trace)
legacy = ordered(prior, expansions(public, case), graph)
legacy = interleave(legacy, generate.proposals(public, case) + routing.proposals(public, case), graph)
result = {
    "inputs": packet(public),
    "reference_inputs": packet(reference),
    "rule_candidates": [r["edits"] for r in new] + [[r["edit"]] for r in legacy],
    "generation_counts": {k: len(v) for k, v in channels.items()},
    "inherited_count": len(legacy),
}
if full_search:
    report = run(public, trace)
    decision = report["decisions"]["blocks"]
    result["full_search"] = {
        "decision": decision,
        "simulations_including_original": report["simulations"],
        "selected_edits": report["results"][decision["selected"]]["edits"] if decision["selected"] else None,
    }
print(json.dumps(result))
"""


def write_packet(case, output, source):
    bench = (case / "tb.v").read_text()
    bench = bench.replace("module test_axis_adapter_64_8();", "module tb();", 1)
    bench = bench.replace("$finish;", "$finish(0);")
    bench, diagnostics = re.subn(r'\$display\("@@@Error:[^"\n]*"\);', ";", bench)
    if diagnostics != 1:
        raise ValueError("unexpected author diagnostic layout")
    sample = "    @(posedge clk);\n    $fwrite(f,"
    if bench.count(sample) != 1:
        raise ValueError("could not bind translated observations to the author sample")
    expression = ", ".join(OUTPUTS)
    bench = bench.replace(
        sample,
        "    @(posedge clk);\n"
        '    $display("OBS %0d %b", observation_index, observation_value);\n'
        "    observation_index = observation_index + 1;\n    $fwrite(f,",
    ).replace("integer f;", "integer f;\ninteger observation_index = 0;\n"
              f"wire [12:0] observation_value = {{{expression}}};", 1)
    with (case / "tb.csv").open(newline="") as stream:
        rows = csv.DictReader(stream, skipinitialspace=True)
        expected = []
        for row in rows:
            packed = 0
            for name, width in zip(OUTPUTS, WIDTHS):
                value = int(row[name])
                if not 0 <= value < (1 << width):
                    raise ValueError("translated public observation is out of range")
                packed = (packed << width) | value
            expected.append(packed)
    output.mkdir()
    (output / RTL).write_bytes(source.read_bytes())
    (output / "bench.sv").write_text(bench)
    (output / "case.json").write_text(json.dumps({
        "top": "axis_adapter", "observe": OUTPUTS[0], "outputs": list(OUTPUTS),
        "files": [RTL], "expected": expected,
    }))


def generate_rules(case, output, dependencies, *, full_search=False,
                   packet_writer=write_packet, reference=RTL, buggy="axis_adapter_bug_s3.v",
                   reference_case=None):
    with TemporaryDirectory(prefix="aicflow-v19-frozen-") as directory:
        root = Path(directory)
        snapshot = subprocess.check_output([
            "git", "archive", FROZEN_V19, "tools", "runtime", "configs",
            "skills/rtl-ppa-optimization/scripts", "docs/v1.6/policy.json",
        ], cwd=Path(__file__).resolve().parents[1])
        with tarfile.open(fileobj=BytesIO(snapshot)) as archive:
            archive.extractall(root, filter="data")
        packet_writer(case, root / "public", case / buggy)
        reference_source = (reference_case if reference_case is not None else case) / reference
        packet_writer(case, root / "reference", reference_source)
        env = {**os.environ, "PYTHONPATH": str(dependencies)}
        result = subprocess.run(
            [sys.executable, "-B", "-c", BRIDGE, str(root / "public"), str(root / "reference"),
             "full" if full_search else "candidates"],
            cwd=root, env=env, capture_output=True, text=True, timeout=180,
        )
        if result.returncode:
            (output / "rule-source-error.log").write_text(result.stderr)
            raise ValueError(f"V1.9 candidate adapter failed. See {output / 'rule-source-error.log'}")
    rule_data = json.loads(result.stdout)
    rule_data["engine_commit"] = FROZEN_V19
    (output / "rule-source.json").write_text(json.dumps(rule_data, indent=2) + "\n")
    return rule_data["rule_candidates"]
