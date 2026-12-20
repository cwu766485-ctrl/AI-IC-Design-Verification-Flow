"""Pinned V1.3 preflight and read-only replay of the development closure."""
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from xml.etree import ElementTree

PIN = "29a04d4e5c2b1515a4172bbaceefdc26714b8f64"
KIT_MANIFEST = "a25115dfb582f41b26620ee71abcc5a54ef41d334d24320dc032e416036a9140"
DOCS_MANIFEST = "3b2afe27f5d414f2d30930560ba0fb63659143feffd860dc9e5f865d8af043fa"


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _save(path, obj):
    with path.open("x") as stream:
        json.dump(obj, stream, sort_keys=True, indent=2)
        stream.write("\n")


def snapshot():
    """Path-free version and binary inventory. Refuse an unpinned toolchain."""
    tools = dict(python=sys.version.split()[0], pyslang=version("pyslang"),
                 pyvcd=version("pyvcd"), pytest=version("pytest"))
    binaries = {"python": _digest(Path(sys.executable))}
    for name, arg in (("iverilog", "-V"), ("vvp", "-V"), ("bwrap", "--version")):
        exe = shutil.which(name)
        _require(exe, f"required executable missing: {name}")
        result = subprocess.run([exe, arg], check=True, text=True, capture_output=True, timeout=15)
        tools[name] = (result.stdout or result.stderr).splitlines()[0]
        binaries[name] = _digest(Path(exe))
    _require(sys.version_info[:2] == (3, 12) and not sys.flags.optimize and
             tools["pyslang"] == "12.2.0" and tools["pyvcd"] == "0.5.2" and
             all("12.0" in tools[k].split() for k in ("iverilog", "vvp")),
             "V1.3 dependency drift or disabled assertions")
    return {**tools, "binary_sha256": binaries}


def _verify_manifest(folder, expected):
    manifest = folder / "SHA256SUMS"
    _require(_digest(manifest) == expected, "unexpected checksum manifest")
    seen = set()
    for line in manifest.read_text().splitlines():
        target, name = line.split(maxsplit=1)
        path = folder / name
        _require(path.resolve().is_relative_to(folder) and path not in seen and
                 not path.is_symlink() and _digest(path) == target, "input checksum mismatch")
        seen.add(path)
    return len(seen)


def _base(base):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=base, text=True).strip()
    _require(git("rev-parse", "HEAD") == PIN and git("rev-parse", "--abbrev-ref", "HEAD") == "HEAD"
             and Path(git("rev-parse", "--show-toplevel")).resolve() == base
             and not git("status", "--porcelain", "--untracked-files=all"),
             "expected a clean, detached V1.3 baseline at the pinned commit")
    _require(_verify_manifest(base / "docs/v1.3", DOCS_MANIFEST) == 37, "archive scope")
    return dict(pin=PIN, docs_sha256=DOCS_MANIFEST, verified_docs=37, dependencies=snapshot())


def _run(base, log, *args, errors=None):
    # Keep the dedicated dependency path but always import baseline modules from base.
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONOPTIMIZE": "0"}
    with log.open("xb") as stdout:
        if errors:
            with errors.open("xb") as stderr:
                subprocess.run([sys.executable, "-B", *args], cwd=base, check=True,
                               env=env, stdout=stdout, stderr=stderr)
        else:
            subprocess.run([sys.executable, "-B", *args], cwd=base, check=True,
                           env=env, stdout=stdout, stderr=subprocess.STDOUT)


def preflight(out: Path, kit: Path, base: Path):
    out, kit, base = (Path(p).resolve() for p in (out, kit, base))
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    inputs = _base(base)
    _require(_verify_manifest(kit, KIT_MANIFEST) == 10, "unexpected KIT scope")
    _save(out / "inputs.json", dict(**inputs, kit_sha256=KIT_MANIFEST))
    _run(base, out / "audit.json", kit / "audit_v13.py", ".", errors=out / "audit.stderr")
    _require((out / "audit.json").read_bytes() == (kit / "audit_result.json").read_bytes(),
             "KIT closure mismatch")
    _run(base, out / "kit.log", kit / "test_kit.py")
    _require("Ran 4 tests" in (out / "kit.log").read_text(), "unexpected KIT test count")
    _run(base, out / "demo.json", kit / "demo_buffer.py", errors=out / "demo.stderr")
    _require((out / "demo.json").read_bytes() == (kit / "demo_result.json").read_bytes(),
             "KIT behavior mismatch")
    _run(base, out / "demo_sv.json", kit / "demo_buffer.py", "--sv", errors=out / "demo_sv.stderr")
    _require(json.loads((out / "demo_sv.json").read_text()) ==
             dict(json.loads((out / "demo.json").read_text()), sv="27 runs matched Python"),
             "KIT HDL mismatch")
    _run(base, out / "base.log", "-m", "pytest", "-q", "tests", f"--junitxml={out/'base.xml'}")
    suites = ElementTree.parse(out / "base.xml").findall("testsuite")
    counts = {name: sum(int(s.get(name)) for s in suites)
              for name in ("tests", "skipped", "failures", "errors")}
    _require(counts == dict(tests=725, skipped=0, failures=0, errors=0), "baseline test drift")
    _require(inputs == _base(base) and _verify_manifest(kit, KIT_MANIFEST) == 10, "preflight drift")
    receipt = dict(**inputs, kit_sha256=KIT_MANIFEST, suite=counts, kit_tests=4, demo_sv=27,
                   outputs={name: _digest(out / name) for name in
                            ("audit.json", "kit.log", "base.xml", "base.log", "demo.json", "demo_sv.json")})
    _save(out / "receipt.json", receipt)
    return receipt


def replay(out: Path, old: Path, r3: Path, base: Path):
    """Re-score the exact sealed stage-5 predictions. No new prediction or simulation."""
    out, old, r3, base = (Path(p).resolve() for p in (out, old, r3, base))
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    inputs = _base(base)
    expected = base / "docs/v1.3/closure/results.json"
    cohorts = json.loads((base / "configs/v1.3/cohorts.json").read_text())
    for root, key in ((old / "dev", "dev"), (r3, "dev"), (old / "panel", "panel")):
        _require(all(_digest(root / name) == value for name, value in cohorts[key].items()),
                 "historical input does not match frozen cohort")
    inputs.update(cohorts=cohorts, reference_sha256=_digest(expected))
    _save(out / "inputs.json", inputs)
    historical = out / "historical.json"
    _run(base, out / "close.log", "-m", "tools.v13.close", "--dev", old / "dev",
         "--old", r3, "--panel", old / "panel", "--output", historical)
    _require(historical.read_bytes() == expected.read_bytes(), "historical closure differs from PIN")
    _require(all(inputs[k] == v for k, v in _base(base).items()), "baseline changed during replay")
    data = json.loads(historical.read_text())
    receipt = dict(**inputs, historical_sha256=_digest(historical), byte_identical=True,
                   mode="re-evaluation of sealed V1.3 predictions",
                   predictions={key: data[key]["predictions"] for key in ("development", "transfer")},
                   synthetic_gate=data["synthetic_gate"], overall=data["overall"])
    _save(out / "receipt.json", receipt)
    return receipt
