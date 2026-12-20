"""Coordinate the supplemental experiment with separate oracle and public roots."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import subprocess
import sys

from runtime.phase16 import digest, read
from tools.v12.offline import write

METHOD = "9f8be54fa950ff7ffb85ade8463a4064140cc3e8"
# The seed and receipts use the original ID. Verify identical source against the public history.
PUBLIC_METHOD = "d7e505e6971a722fb12133c831c1d44ae7340129"
ROOT = Path(__file__).resolve().parents[3]
PROTOCOL = ROOT / "configs/v1.2/transfer.json"
PACKAGE = Path("tools/v12/transfer")
SEED = int(hashlib.sha256(METHOD.encode("ascii")).hexdigest()[:16], 16)
# Required by the inherited phase16 -> phase9 import chain. No benchmark data.
HELPERS = [Path("skills/rtl-ppa-optimization/scripts") / (n + ".py")
           for n in ("independent_blind_debug", "blind_debug_benchmark")]
WORKER = ["__init__", "predict", "localize", "witness"]
FROZEN = [*WORKER, "packets", "challenge", "simulate", "stress", "traces"]


def check_code():
    pinned = [*map(str, HELPERS), "runtime", "configs/v1.2", *[str(PACKAGE / (n + ".py")) for n in FROZEN]]
    pinned.extend("tools/v12/" + f + ".py" for f in ("offline", "phase23", "contracts", "witness", "__init__"))
    subprocess.run(["git", "diff", "--exit-code", "--quiet", PUBLIC_METHOD, "--", *pinned], cwd=ROOT, check=True)
    if subprocess.check_output(["git", "ls-files", "--others", "--exclude-standard", "--", "runtime"],
                               cwd=ROOT).strip():
        raise ValueError("unexpected runtime source")


def prepare(run, jobs):
    from tools.v12.transfer.challenge import cases
    from tools.v12.transfer.packets import static_packet
    from tools.v12.transfer.simulate import check_mutation
    from tools.v12.transfer.stress import stress_case
    from tools.v12.transfer.traces import SCENARIOS, scenario

    check_code()
    run.mkdir(mode=0o700)
    rows = list(cases(SEED))
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["family"], row["pair"]].append(row["variant"])
    if (len(grouped) != 96 or len({r["rtl"] for r in rows}) != 192 or
            any(sorted(v) != ["plain", "renamed"] for v in grouped.values()) or
            sorted(Counter(f for f, p in grouped).values()) != [12] * 8):
        raise ValueError("missing or duplicated challenge design")
    rows.extend(stress_case(n) for n in (224, 320, 512))
    rows.extend((kind, i) for kind in range(len(SCENARIOS)) for i in range(6))

    def build(item):
        idx, row = item
        name = hashlib.sha256(f"{SEED}/{idx}".encode()).hexdigest()[:24]
        packet, sim = run / "public" / name, run / "oracle" / name
        if isinstance(row, tuple):
            kind, i = row
            result = scenario(kind, SEED + 100 * kind, i, packet, sim)
            return name, {"set": "dynamic", **result}
        proof = check_mutation(row, sim)
        if not proof["ok"]:
            raise ValueError("unverified mutation: " + name + " " + proof["error"])
        static_packet(packet, **{k: row[k] for k in ("rtl", "top", "seed", "request", "wait", "message")})
        return name, {"set": "stress" if row["family"] == "stress" else "challenge",
                      "version": proof["version"], **{k: row[k] for k in ("pair", "variant", "family", "target")},
                      "rtl": digest(sim / "mutant/design.sv"), "corrected": digest(sim / "corrected/design.sv"),
                      "stimulus": digest(sim / "mutant/bench.sv")}

    with ThreadPoolExecutor(max_workers=jobs) as executor:
        truth = dict(executor.map(build, enumerate(rows)))
    if len(truth) != 291:
        raise ValueError("incomplete case set")
    write(run / "oracle/truth.json", truth)
    write(run / "public/public.json", {n: digest(run / "public" / n / "challenge.json") for n in sorted(truth)})
    write(run / "inputs.json", {"method": METHOD, "seed": SEED, "protocol": digest(PROTOCOL),
                                "public": digest(run / "public/public.json"),
                                "truth": digest(run / "oracle/truth.json")})


def isolation(run, jobs, *, diagnostic=False):
    """Mount only Python sources for the worker and the sealed public packets."""
    import pyslang

    check_code()
    receipt = read(run / "inputs.json")
    if (receipt["method"] != METHOD or receipt["protocol"] != digest(PROTOCOL)
            or digest(run / "public/public.json") != receipt["public"]):
        raise ValueError("wrong input seal")
    venv, deps = Path(sys.prefix), Path(pyslang.__file__).resolve().parents[1]
    if venv == Path("/usr") or deps == Path("/"):
        raise ValueError("use an isolated Python environment")
    cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--ro-bind", "/usr", "/usr",
           "--ro-bind", "/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
           "--setenv", "HOME", "/tmp", "--setenv", "PATH", "/usr/bin",
           "--setenv", "PYTHONPATH", str(deps), "--setenv", "PYTHONDONTWRITEBYTECODE", "1"]
    for path in (venv, deps):
        cmd.extend(["--ro-bind", str(path), str(path)])
    allowed = [*HELPERS, Path("runtime"), Path("configs/v1.2/protocol.json")]
    allowed += [Path("tools/v12") / (s + ".py") for s in ("offline", "phase23", "contracts", "witness", "__init__")]
    allowed += [PACKAGE / (s + ".py") for s in WORKER]
    if diagnostic:
        allowed.append(PACKAGE / "frontier.py")
    for path in allowed:
        cmd.extend(["--ro-bind", str(ROOT / path), str(Path("/code") / path)])
    cmd.extend(["--ro-bind", str(run / "public"), "/packets", "--chdir", "/code"])
    if diagnostic:
        out = run / "diagnostic"
        out.mkdir(mode=0o700)
        launch = cmd + ["--bind", str(out), "/output", "--", str(venv / "bin/python"),
                        "-m", "tools.v12.transfer.frontier"]
        subprocess.run(launch, check=True, env={"PATH": "/usr/bin", "LANG": "C.UTF-8"})
        write(out / "freeze.json", {"public": receipt["public"], "frontier": digest(out / "frontier.json"),
                                    "implementation": digest(ROOT / PACKAGE / "frontier.py")})
        return
    for stage in ("forward", "reverse"):
        out = run / stage
        out.mkdir(mode=0o700)
        launch = cmd + ["--bind", str(out), "/output", "--", str(venv / "bin/python"),
                        "-m", "tools.v12.transfer.predict", "/packets", "/output/results", "--jobs", str(jobs)]
        if stage == "reverse":
            launch.append("--reverse")
        subprocess.run(launch, check=True, env={"PATH": "/usr/bin", "LANG": "C.UTF-8"})
    a = digest(run / "forward/results/freeze.json")
    if a != digest(run / "reverse/results/freeze.json"):
        raise ValueError("independent prediction mismatch")
    check_code()
    write(run / "predictions.json", {"inputs": digest(run / "inputs.json"), "predictions": a,
                                     "reverse_verified": True, "network": "unshared",
                                     "worker_mounts": [str(p) for p in allowed]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "predict", "diagnose"])
    parser.add_argument("run", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.run.resolve(), args.jobs)
    else:
        isolation(args.run.resolve(), args.jobs, diagnostic=args.action == "diagnose")
