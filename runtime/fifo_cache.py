"""Content-addressed cache for complete Icarus public FIFO checks."""

import errno
import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

from runtime import fifo_plan, fifo_sim
from runtime.hardware import rtl_ast
from runtime.hardware_checkers import sampled
from runtime.fifo_plan import json_bytes, sha256
from runtime.fifo_sim import check_candidate, check_disk, write_json

FILES = ("dut.sv", "contract.json", "plan.json", "tb.sv", "compile.log",
         "simulation.log", "observations.json", "report.json")


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def identity(spec, rtl, strategy):
    paths = {tool: shutil.which(tool) for tool in ("iverilog", "vvp")}
    if not all(paths.values()):
        return None
    plan = fifo_plan.build_plan(spec, strategy)
    version = subprocess.run([paths["iverilog"], "-V"], capture_output=True, timeout=10)
    if version.returncode:
        return None
    # Resolve the driver backend files as well as the two command binaries.
    lib = Path(paths["iverilog"]).resolve().parents[1] / "lib" / "ivl"
    if not all((lib / name).is_file() for name in ("ivl", "ivlpp", "vvp.tgt")):
        return None
    return {
        "schema": 1, "rtl_hash": sha256(rtl.encode()), "testbench_hash": sha256(
            fifo_plan.render_bench(spec, plan).encode()),
        "contract_hash": sha256(json_bytes(spec)), "strategy": strategy,
        "filelist_hash": sha256(json_bytes(["dut.sv", "tb.sv"])),
        "includes": [], "defines": [], "parameter_overrides": {},
        "seed": "deterministic-no-randomness",
        "compile_options": ["-g2012", "-s", "aic_fifo_tb", "-o", "simv"],
        "run_options": ["simv"],
        "simulator_version": version.stdout.decode(errors="replace").splitlines()[0],
        "simulator_files": {tool: digest(path) for tool, path in paths.items()},
        "backend_files": {str(path.relative_to(lib)): digest(path)
                          for path in sorted(lib.rglob("*")) if path.is_file()},
        "front_end": importlib.metadata.version("pyslang"),
        "implementation": [digest(module.__file__) for module in (fifo_plan, fifo_sim, sampled, rtl_ast)],
        "host": [platform.system(), platform.machine()],
        "environment_hash": sha256(json_bytes(dict(os.environ))),
    }


def restore(cache, output, key):
    try:
        index = json.loads((cache / "manifest.json").read_text())
        if index["key"] != key or set(index["files"]) != set(FILES):
            return None
        if not all((cache / name).is_file() and not (cache / name).is_symlink()
                   and digest(cache / name) == expected for name, expected in index["files"].items()):
            return None
        report = json.loads((cache / "report.json").read_text())
    except (OSError, ValueError, KeyError, TypeError):
        return None
    output.mkdir()
    for name in FILES:
        shutil.copyfile(cache / name, output / name)
    for phase in ("compile", "simulation"):
        report[phase].update(launched=False, wall_seconds=0, peak_rss_kib=None)
    report["cache"] = {"status": "HIT", "key": key}
    write_json(output / "report.json", report)
    return report


def publish(cache_root, entry, output, key):
    with tempfile.TemporaryDirectory(dir=cache_root, prefix=".publish-") as temp:
        staged = Path(temp) / "entry"
        staged.mkdir()
        for name in FILES:
            shutil.copyfile(output / name, staged / name)
        write_json(staged / "manifest.json", {"key": key, "files": {name: digest(staged / name) for name in FILES}})
        try:
            staged.rename(entry)
        except OSError as error:
            if error.errno not in {errno.ENOTEMPTY, errno.EEXIST}:
                raise


def cached_check(spec, rtl, output, cache_root, *, tool="iverilog", strategy="compact"):
    output, cache_root = Path(output), Path(cache_root)
    check_disk(output.parent)
    check_disk(cache_root.parent)
    try:
        material = identity(spec, rtl, strategy) if tool == "iverilog" else None
    except (OSError, ValueError, subprocess.SubprocessError, importlib.metadata.PackageNotFoundError):
        material = None
    if material is None:
        return check_candidate(spec, rtl, output, tool=tool, strategy=strategy)
    key = sha256(json_bytes(material))
    cache_root.mkdir(parents=True, exist_ok=True)
    entry = cache_root / key
    hit = restore(entry, output, key)
    if hit is not None:
        return hit
    report = check_candidate(spec, rtl, output, tool=tool, strategy=strategy)
    report["cache"] = {"status": "MISS", "key": key}
    write_json(output / "report.json", report)
    # Only complete executions. Partial observations and tool failures are retried cold.
    sim = report["simulation"]
    if (sim.get("execution_status") == "passed"
            and sim.get("cycles") == len(fifo_plan.build_plan(spec, strategy)["cycles"])
            and all((output / name).is_file() for name in FILES)):
        publish(cache_root, entry, output, key)
    return report
