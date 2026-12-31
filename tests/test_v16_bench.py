"""No network, credentials, original dataset or RTL simulator required."""
import json
from pathlib import Path

import pytest

from tools.v16 import bench, bench_audit

BASE = "1" * 40
OTHER = "a" * 40
TASK = {
    "org": "sandbox", "repo": "ibex", "number": 1,
    "base": {"sha": BASE}, "prepare_script": "exit 1\n",
    "title": "answer", "body": "answer", "fix_patch": "answer",
    "test_patch": "answer", "tb_script": "answer", "commits": ["answer"],
    "problem_statement": "public problem", "f2p_tests": {"private_case": {}},
}
TRACE = ('[pid    7] execve("/tools/verilator/bin/verilator_bin", ["v"], 0x1) = 0\n'
         '[pid   27] execve("/usr/bin/ld", ["ld", "-o", "Vtb"], 0x1) = 0\n'
         '[pid  123] execve("/home/ibex/obj_dir/Vtb", ["Vtb"], 0x1) = 0\n')


def output(verdict):
    return ("AICFLOW_TEST_STARTED\nHWE_BENCH_RESULTS_START\n"
            f"TEST: private_case ... {verdict}\nHWE_BENCH_RESULTS_END\n")


def test_hwe_dataset_rejected_before_interpreting_scripts(tmp_path):
    source = tmp_path / "hwe.jsonl"
    source.write_text("corrupt")
    with pytest.raises(ValueError, match="snapshot"):
        bench.load(source)


def test_hwe_uses_checkout_without_running_provisioner():
    assert bench.baseline(TASK) == BASE
    task = dict(TASK, prepare_script=f"git checkout {OTHER}\ntouch not-executed")
    assert bench.baseline(task) == OTHER
    with pytest.raises(ValueError):
        bench.baseline(dict(task, prepare_script="", base={"sha": "../private"}))


def test_hwe_public_surface_keeps_all_cases_external():
    view = bench.public_case(TASK)
    assert view == {"repository": "sandbox/ibex", "base": BASE, "problem": "public problem"}
    assert "answer" not in json.dumps(view)
    rows = bench.plan([TASK, dict(TASK, repo="opentitan", number=2)])["cases"]
    assert {r["split"] for r in rows} == {"external_eval"}
    assert rows[0]["lineage"] == rows[1]["lineage"]
    assert rows[1]["backend"] == "needs-VCS"
    assert "private_case" not in json.dumps(rows)


def test_hwe_sandbox_has_no_harness_data_or_network(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    cmd, env = bench.sandbox(tmp_path, tmp_path / "isolated", "ibex")
    assert "--unshare-all" in cmd and "--share-net" not in cmd
    assert "--bind" not in cmd and str(tmp_path) not in cmd
    assert "secret" not in str(env)
    assert "prepare_script" not in cmd[-1]
    with pytest.raises(ValueError):
        bench.sandbox(tmp_path, Path("."), "../escape")


@pytest.mark.parametrize("out,trace,rc,names", [
    (output("FAIL"), "", 1, ["private_case"]),
    (output("FAIL"), TRACE.replace(" = 0", " = -1 ENOENT"), 1, ["private_case"]),
    (output("FAIL"), TRACE, 124, ["private_case"]),
    (output("PASS"), TRACE, 1, ["private_case"]),
    (output("FAIL"), TRACE, 0, ["private_case"]),
    (output("FAIL"), TRACE, 1, ["unrelated"]),
    (output("PASS"), TRACE, 0, ["private_case", "extra"]),
    (output("PASS") * 2, TRACE, 0, ["private_case"]),
    ("TEST: private_case ... PASS", TRACE, 0, ["private_case"]),
])
def test_hwe_missing_evidence_cannot_count(out, trace, rc, names):
    assert bench.grade(out, trace, rc, names)["status"] == "UNVERIFIED"


def test_hwe_offline_reaudit_requires_both_runs_and_rejects_tamper(tmp_path):
    record = {"id": bench.identity(TASK), "base": BASE, "status": "REPRODUCED"}
    for name, verdict, rc in (("before", "FAIL", 1), ("after", "PASS", 0)):
        data = output(verdict)
        (tmp_path / (name + ".out")).write_text(data)
        (tmp_path / (name + ".err")).write_text(TRACE)
        record[name] = dict(bench.grade(data, TRACE, rc, TASK["f2p_tests"]),
                            stdout_sha256=bench.digest(data.encode()),
                            trace_sha256=bench.digest(TRACE.encode()))
    (tmp_path / "result.json").write_text(json.dumps(record))
    assert bench_audit.audit_case(TASK, tmp_path)["status"] == "REPRODUCED"
    (tmp_path / "before.err").write_text("")
    with pytest.raises(ValueError, match="modified"):
        bench_audit.audit_case(TASK, tmp_path)


def test_hwe_extra_review_never_changes_strict_receipt():
    actual = TRACE.replace("Vtb", "custom_binary")
    text = output("PASS").replace("private_case", "test with spaces")
    assert bench.grade(text, actual, 0, ["test with spaces"])["status"] == "UNVERIFIED"
    assert bench.grade(text, actual, 0, ["test with spaces"], extended=True)["status"] == "PASS"
    assert bench.grade(text, actual, 0, ["different"], extended=True)["status"] == "UNVERIFIED"
