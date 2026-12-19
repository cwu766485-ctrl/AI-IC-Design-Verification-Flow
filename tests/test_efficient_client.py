"""Run the standalone client against synthetic exchange files only."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest


@pytest.fixture
def client(tmp_path):
    executable = tmp_path / "aicflow"
    shutil.copyfile(Path(__file__).resolve().parents[1] / "tools/efficient/client.py", executable)
    executable.chmod(0o700)
    (tmp_path / "exchange").mkdir()
    (tmp_path / "output").mkdir()
    public = tmp_path / "bundle/input"
    source = public / "source"
    source.mkdir(parents=True)
    (source / "example.sv").write_text("module sample;\nassign y = a; // 示例\nendmodule")
    (source / "sub unit.v").write_text("assign x = y;\n")
    (public / "design_spec.md").write_text("sample spec\n")
    (public / "challenge.json").write_text('{"challenge_id":"fixture"}\n')
    (public / "failure.log").write_text("sample failure\n")
    (public / "sample.vcd").write_text("sample waveform\n")
    (public / "escape.sv").symlink_to(tmp_path / "outside")
    (tmp_path / "outside").write_text("sample forbidden\n")

    def invoke(*args, stdin=None):
        return subprocess.run([sys.executable, str(executable), *args], input=stdin or "", cwd=tmp_path,
                              text=True, capture_output=True, timeout=5)
    return invoke


def serve(root, client, *args, responses, stdin=None):
    """Only answer when a properly framed, complete request is visible."""
    directory = root / "exchange"
    seen = set(directory.glob("evidence-request-*"))
    request_list = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        process = pool.submit(client, *args, stdin=stdin)
        while not process.done():
            for request in set(directory.glob("evidence-request-*")) - seen:
                seen.add(request)
                body = json.loads(request.read_text())
                request_list.append(body)
                if body["action"] == "brief":
                    assert (directory / "request-1").is_file()
                    (directory / "simulation-1.log").write_text("hidden replay output")
                    (directory / "reply-1.json").write_text('{"status":"PASS","compile":"PASS"}')
                response = responses[len(request_list) - 1]
                reply = directory / request.name.replace("request", "reply")
                reply.write_text(json.dumps(response))
            time.sleep(.01)
    assert len(request_list) == len(responses)
    return process.result(), request_list


def test_start_enqueues_both_and_never_prints_log(tmp_path, client):
    result, requests = serve(tmp_path, client, "start", responses=[{"status": "PASS", "text": "brief only"}])
    assert requests == [{"action": "brief"}]
    assert result.returncode == 0 and "replay PASS" in result.stdout and "brief only" in result.stdout
    assert "hidden replay output" not in result.stdout
    assert client("start").returncode != 0
    assert not (tmp_path / "exchange/request-2").exists()


def test_cite_combines_ranges_and_accounts_for_local_challenge(tmp_path, client):
    result, requests = serve(tmp_path, client, "lines", "example.sv:2", "design_spec.md:1-1",
                             "failure.log:1", "challenge.json:1", "--limit", "900",
                             responses=[{"status": "PASS", "text": "citation text"}])
    assert result.returncode == 0
    first = result.stdout.splitlines(keepends=True)[0]
    assert first.startswith("challenge.json:1:")
    assert requests == [{"action": "cite", "limit": 900 - len(first.encode()), "ranges": [
        {"path": "source/example.sv", "start_line": 2, "end_line": 2},
        {"path": "design_spec.md", "start_line": 1, "end_line": 1},
        {"path": "failure.log", "start_line": 1, "end_line": 1},
    ]}]
    assert result.stdout.endswith("citation text\n")
    assert client("lines", "example.sv:2-1").returncode != 0


def test_find_public_files_only_and_limit(client):
    result = client("find", "sample")
    assert result.returncode == 0 and "source/example.sv:1:module sample;" in result.stdout
    assert "waveform" not in result.stdout and "forbidden" not in result.stdout
    result = client("find", r"^assign\s+", "example.sv", "source/example.sv", "--limit", "41")
    assert result.stdout.startswith("source/example.sv:2:assign y")
    assert len(result.stdout.encode()) <= 41 and "\ufffd" not in result.stdout
    assert client("find", "sample", "../outside").returncode != 0
    assert client("find", "sample", "/etc/passwd").returncode != 0
    assert client("lines", "escape.sv:1").returncode != 0


def test_finish_is_sequential_and_one_shot(tmp_path, client):
    result, requests = serve(tmp_path, client, "finish", "--stdin", stdin='{"id":"fixture"}',
                             responses=[{"status": "PASS"}, {"status": "PATCH_SUBMITTED"}])
    assert result.returncode == 0 and "PATCH_SUBMITTED" in result.stdout
    assert (tmp_path / "output/diagnosis.json").read_text() == '{"id":"fixture"}'
    assert requests == [{"action": "validate"}, {"action": "submit", "status": "PATCH_SUBMITTED"}]
    assert client("finish").returncode != 0
    assert client("submit", '{"status":"PATCH_SUBMITTED"}').returncode != 0
    assert len(list((tmp_path / "exchange").glob("evidence-request-*"))) == 2


def test_failed_validation_reports_feedback_without_submission(tmp_path, client):
    result, requests = serve(tmp_path, client, "finish",
                             responses=[{"status": "FAIL", "public_feedback": "sample failure"}])
    assert result.returncode != 0 and "sample failure" in result.stdout
    assert requests == [{"action": "validate"}]
    assert not (tmp_path / "exchange/client-submission").exists()


def test_patch_sequential_replacements_and_git_apply(tmp_path, client):
    edits = [{"path": "example.sv", "old": "y = a", "new": "y = b"},
             {"path": "source/example.sv", "old": "y = b", "new": "y = c"},
             {"path": "sub unit.v", "old": "x = y", "new": "x = z"}]
    original = tmp_path / "bundle/input/source"
    scratch = tmp_path / "copy"
    shutil.copytree(original, scratch)
    result = client("patch", stdin=json.dumps(edits))
    assert result.returncode == 0, result.stderr
    subprocess.run(["git", "apply", "--", str(tmp_path / "output/candidate.diff")], check=True, cwd=scratch)
    assert "y = a" in (original / "example.sv").read_text()
    assert "y = c" in (scratch / "example.sv").read_text()
    assert (scratch / "sub unit.v").read_text() == "assign x = z;\n"


@pytest.mark.parametrize("name,old,new", [
    ("example.sv", "module", "changed"), ("example.sv", "", "x"), ("example.sv", "x", "x"),
    ("example.sv", "missing", "x"), ("../outside", "sample", "x"),
    ("escape.sv", "sample", "x"), ("design_spec.md", "sample", "x"),
])
def test_patch_rejects_bad_edits(tmp_path, client, name, old, new):
    edit = [{"path": name, "old": old, "new": new}]
    assert client("patch", stdin=json.dumps(edit)).returncode != 0
    assert not (tmp_path / "output/candidate.diff").exists()


def test_legacy_request_is_forwarded(tmp_path, client):
    result, requests = serve(tmp_path, client, "evidence", '{"action":"submit","level":"L1"}',
                             responses=[{"items": []}])
    assert requests == [{"action": "evidence", "level": "L1"}]
    assert result.returncode == 0 and json.loads(result.stdout) == {"items": []}
