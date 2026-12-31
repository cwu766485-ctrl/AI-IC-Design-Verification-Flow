"""Read-only HWE-bench v1.1 import and offline FAIL→PASS environment check.

This is an evaluator. No reference, hidden test or upstream history reaches
the policy. Never invoke the dataset's provisioning scripts on the host.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

REVISION = "ef3f000af6abdb4a8b4ba6292069694f4d17f14d"
SHA = "89864f576c38eace67bf2f4b4279558621e12559b9fefc908ba8fc4be0164bf1"
SIZES = {"lowRISC/ibex": 35, "openhwgroup/cva6": 35,
         "chipsalliance/caliptra-rtl": 16, "chipsalliance/rocket-chip": 32,
         "lowRISC/opentitan": 245, "OpenXiangShan/XiangShan": 54}
SUPPORTED = ("ibex", "cva6", "caliptra-rtl")
BASH = """set -eu
ulimit -c 0
ulimit -f 262144
ulimit -v 4194304
tar -xf /inputs/source.tar --no-same-owner
if [ -s /inputs/test.patch ]; then git apply --whitespace=nowarn /inputs/test.patch; fi
if [ -f /inputs/repair.patch ]; then
  git apply --whitespace=nowarn /inputs/repair.patch
  git apply --reverse --check /inputs/repair.patch
fi
echo AICFLOW_TEST_STARTED
exec strace -qq -f -s 512 -e trace=execve /bin/bash /inputs/check.sh
"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load(path):
    raw = path.read_bytes()
    if digest(raw) != SHA:
        raise ValueError("HWE-bench snapshot changed")
    tasks = [json.loads(line) for line in raw.splitlines()]
    keys = [identity(t) for t in tasks]
    if len(keys) != len(set(keys)) or len(tasks) != sum(SIZES.values()):
        raise ValueError("duplicate or missing cases")
    for repo, size in SIZES.items():
        if sum(f"{t['org']}/{t['repo']}" == repo for t in tasks) != size:
            raise ValueError("repository population changed")
    return tasks


def identity(task):
    return f"{task['org']}/{task['repo']}#{task['number']}"


def baseline(task):
    # Two tasks provision a different baseline from the GitHub PR base.
    commits = re.findall(r"^git checkout ([0-9a-f]{40})\s*$",
                         task["prepare_script"], re.MULTILINE)
    revision = commits[-1] if commits else task["base"]["sha"]
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("bad base")
    return revision


def public_case(task):
    """Explicit allowlist. Export only to the agent's isolated work directory."""
    return {"repository": f"{task['org']}/{task['repo']}",
            "base": baseline(task), "problem": task["problem_statement"]}


def plan(tasks):
    rows = []
    for task in tasks:
        row = {"id": identity(task), "lineage": task["org"], "split": "external_eval",
               "base": baseline(task),
               "problem_sha256": digest(task["problem_statement"].encode()),
               "f2p_count": len(task["f2p_tests"])}
        row["backend"] = "local-adapter" if task["repo"] in SUPPORTED else (
            "needs-VCS" if task["repo"] == "opentitan" else "needs-Chisel")
        rows.append(row)
    return {"revision": REVISION, "sha256": SHA, "cases": rows}


def sandbox(root, mount, repo):
    if repo not in SUPPORTED:
        raise ValueError("unsupported project")
    path = "/home/" + repo
    args = ["/usr/bin/bwrap", "--unshare-all", "--new-session", "--die-with-parent",
            "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", "/home",
            "--dir", path, "--chdir", path, "--ro-bind", "/usr", "/usr",
            "--ro-bind", "/etc/alternatives", "/etc/alternatives",
            "--symlink", "/usr/lib64", "/lib64", "--symlink", "/usr/lib", "/lib",
            "--symlink", "/usr/bin", "/bin", "--ro-bind", str(root/"tools"), "/tools",
            "--ro-bind", str(root/"tools/opt"), "/opt",
            "--ro-bind", str(root/"cache"), "/ccache",
            "--ro-bind", str(mount), "/inputs", "--", "/bin/bash", "-c", BASH]
    env = {"PATH": "/tools/bin:/opt/rh/gcc-toolset-14/root/usr/bin:/tools/verilator/bin:/usr/bin:/bin",
           "HOME": "/tmp", "LANG": "C", "VERILATOR_ROOT": "/tools/verilator",
           "CCACHE_DIR": "/ccache", "CCACHE_NOHASHDIR": "1", "CCACHE_READONLY": "1",
           "CCACHE_TEMPDIR": "/tmp", "CCACHE_COMPILERCHECK": "content",
           "MAKEFLAGS": ("OBJCACHE=ccache PYTHON3=python3 CFG_CXXFLAGS_COROUTINES=-fcoroutines "
                         "CFG_LDLIBS_THREADS=-pthread OPT_GLOBAL=-O0 OPT_FAST=-O0")}
    return args, env


def linked_execution(trace):
    """A Verilator executable linked locally and then observed executing."""
    products = set()
    for line in trace.splitlines():
        match = re.search(r'execve\("([^"]+)", .*?\)\s+= 0$', line)
        if not match:
            continue
        path = match[1]
        if path == "/usr/bin/ld":
            for name in re.findall(r'"-o", "([^"]+)"', line):
                products.add(Path(name).name)
        elif path.startswith(("/home/", "./", "/tmp/")) and Path(path).name in products:
            return True
    return False


def execution(trace, *, extended=False):
    # A failing build/no simulation is not evidence of the original defect.
    paths = re.findall(r'execve\("([^"]+)", .*?\)\s+= 0$', trace, re.MULTILINE)
    if extended:
        return linked_execution(trace)
    return any((p.startswith(("/home/", "./", "/tmp/")) and
                Path(p).name.startswith(("V", "sim_", "simv", "tb_"))) or
               p.endswith("/vvp") for p in paths)


def grade(output, trace, rc, f2p, *, extended=False):
    events = re.findall(r"HWE_BENCH_RESULTS_START(.*?)HWE_BENCH_RESULTS_END", output, re.S)
    name = r"([^\r\n]+?)" if extended else r"(\S+)"
    results = re.findall(r"^TEST:\s*" + name + r"\s*\.\.\.\s*(PASS|FAIL)\s*$",
                         events[0], re.M) if len(events) == 1 else []
    expected = set(f2p)
    ran = execution(trace, extended=extended)
    if not ran or not expected or len(results) != len(expected) or set(dict(results)) != expected:
        status = "UNVERIFIED"
    elif rc == 0 and all(v == "PASS" for _, v in results):
        status = "PASS"
    elif 0 < rc < 124 and all(v == "FAIL" for _, v in results):
        status = "FAIL"
    else:
        status = "UNVERIFIED"
    return {"status": status, "executed": ran, "rc": rc, "tests": len(results)}


def invoke(task, root, source, destination):
    args, env = sandbox(root, source, task["repo"])
    start = time.monotonic()
    with destination.with_suffix(".out").open("xb") as out, destination.with_suffix(".err").open("xb") as err:
        try:
            rc = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=err, timeout=180).returncode
        except subprocess.TimeoutExpired:
            rc = 124
    output = destination.with_suffix(".out").read_bytes()
    trace = destination.with_suffix(".err").read_bytes()
    row = grade(output.decode(errors="replace"), trace.decode(errors="replace"), rc, task["f2p_tests"])
    row.update(elapsed=round(time.monotonic() - start, 3), stdout_sha256=digest(output),
               trace_sha256=digest(trace))
    return row


def replay(task, root, out):
    repo = task["repo"]
    dest = out / f"{repo}-{task['number']}"
    dest.mkdir(mode=0o700)
    row = {"id": identity(task), "base": baseline(task), "status": "BLOCKED_SOURCE"}
    with tempfile.TemporaryDirectory(dir=dest) as td:
        source = Path(td)
        result = subprocess.run(["git", "-C", str(root / (repo+".git")), "archive",
                                 "--format=tar", "-o", str(source/"source.tar"), row["base"]],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=90)
        if result.returncode == 0:
            (source / "test.patch").write_bytes(task["test_patch"].encode())
            (source / "check.sh").write_bytes(task["tb_script"].encode())
            row["before"] = invoke(task, root, source, dest / "before")
            (source / "repair.patch").write_bytes(task["fix_patch"].encode())
            row["after"] = invoke(task, root, source, dest / "after")
            pair = row["before"]["status"], row["after"]["status"]
            row["status"] = ("REPRODUCED" if pair == ("FAIL", "PASS") else
                             "BLOCKED_ENV" if "UNVERIFIED" in pair else "MISMATCH")
    (dest / "result.json").write_text(json.dumps(row, sort_keys=True)+"\n")
    print(row["id"], row["status"], flush=True)
    return row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--jobs", type=int, default=3, choices=range(1, 9))
    p.add_argument("--repos", nargs="+", choices=SUPPORTED, default=SUPPORTED)
    p.add_argument("--recover-sources", type=Path, help="newly fetched baselines with no prior execution")
    p.add_argument("--run", action="store_true", help="launch the offline evaluator")
    a = p.parse_args()
    root, out = a.root.resolve(), a.out.resolve()
    os.umask(0o077)
    tasks = load(root/"hwe.jsonl")
    out.mkdir(mode=0o700)
    (out/"plan.json").write_text(json.dumps(plan(tasks), sort_keys=True, indent=2)+"\n")
    if a.run:
        chosen = [t for t in tasks if t["repo"] in a.repos]
        if a.recover_sources:
            blocked = []
            for task in chosen:
                previous = a.recover_sources / f"{task['repo']}-{task['number']}" / "result.json"
                if not previous.exists():
                    continue
                receipt = json.loads(previous.read_bytes())
                if receipt == {"id": identity(task), "base": baseline(task), "status": "BLOCKED_SOURCE"}:
                    if any(previous.parent.glob("*.out")) or any(previous.parent.glob("*.err")):
                        raise ValueError("previous execution of a missing source")
                    blocked.append(task)
            chosen = blocked
        with ThreadPoolExecutor(a.jobs) as pool:
            rows = list(pool.map(lambda t: replay(t, root, out), chosen))
        (out/"results.json").write_text(json.dumps(rows, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
