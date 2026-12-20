"""Differential simulation of trusted, locally generated SystemVerilog fixtures.

Use an empty private directory per run. Never compile user-supplied benchmarks
or private DUTs through this helper. The caller supplies Icarus on PATH.
"""
from functools import lru_cache
from pathlib import Path
import shutil
import subprocess


@lru_cache(maxsize=4)
def _version(compiler, engine):
    versions = []
    for executable in (compiler, engine):
        proc = subprocess.run(
            [executable, "-V"], capture_output=True, text=True, timeout=10, check=True
        )
        versions.append((proc.stdout or proc.stderr).splitlines()[0])
    return " / ".join(versions)


def run_sv(rtl: str, bench: str, directory: Path) -> dict:
    """Compile and simulate only top tb, retaining source, logs and any VCD."""
    out = {"ok": False, "error": "", "stdout": "", "version": "unavailable"}
    try:
        compiler, engine = shutil.which("iverilog"), shutil.which("vvp")
        if not compiler or not engine:
            raise ValueError("Icarus Verilog and vvp are required on PATH")
        out["version"] = _version(compiler, engine)
        directory = Path(directory)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if any(directory.iterdir()):
            raise ValueError("simulation output directory must be empty")
        for name, source in (("design.sv", rtl), ("bench.sv", bench)):
            with (directory / name).open("x", encoding="utf-8") as stream:
                stream.write(source)
        for stage, argv in (
            ("compile", [compiler, "-g2012", "-s", "tb", "-o", "design.vvp", "design.sv", "bench.sv"]),
            ("simulate", [engine, "-N", "design.vvp"]),
        ):
            result = subprocess.run(
                argv, cwd=directory, timeout=10, text=True, capture_output=True,
                stdin=subprocess.DEVNULL,
            )
            (directory / f"{stage}.stdout").write_text(result.stdout)
            (directory / f"{stage}.stderr").write_text(result.stderr)
            if result.returncode:
                out["error"] = f"{stage} failed ({result.returncode})"
                return out
        out.update(ok=True, stdout=result.stdout)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        out["error"] = str(error)
    return out


def check_mutation(case: dict, directory: Path) -> dict:
    """Require a precise, single-line change with an observed STUCK → EXIT."""
    rtl, fixed, target = case["rtl"], case["corrected"], case["target"]
    before, after = rtl.splitlines(), fixed.splitlines()
    if (type(target) is not int or len(before) != len(after)
            or [i for i, (a, b) in enumerate(zip(before, after), 1) if a != b] != [target]):
        return {"ok": False, "error": "mutation differs from the declared line", "version": "not run"}

    failures = []
    for arm, design, expected in (("mutant", rtl, "STUCK"), ("corrected", fixed, "EXIT")):
        result = run_sv(design, case["stimulus"], Path(directory) / arm)
        if not result["ok"]:
            failures.append(f"{arm}: {result['error']}")
        elif result["stdout"].splitlines() != [expected]:
            failures.append(f"{arm}: expected exactly one {expected} line")
    return {"ok": not failures, "error": " / ".join(failures), "version": result["version"]}
