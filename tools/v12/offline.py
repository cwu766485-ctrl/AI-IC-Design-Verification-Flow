"""Generate private V1.2 development evidence from sealed inputs only."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import resource
import time

from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.rtl_ast import compile_rtl
from runtime.hardware_debug import HardwareDebug
from runtime.localization.obligation_trace import POLICY
from runtime.localization.ranking_forensics import key
from runtime.phase16 import read, digest
from runtime.phase16f import code_hashes, exact_delivery, canonical_sha
from runtime.phase16q import query_run
from runtime.v12.pool import CLASSES, RecoveryBuilder, collect, extend, scope_index
from runtime.v12.session import V12Debug

PROTOCOL = read(Path(__file__).resolve().parents[2] / "configs/v1.2/protocol.json")


def write(path, data):
    with path.open("x") as stream:
        json.dump(data, stream, separators=(",", ":"))


def verify_freeze(directory, stage):
    seal = read(directory / "freeze.json")
    if seal["stage"] != stage or seal["protocol"] != canonical_sha(PROTOCOL) or seal["runtime"] != code_hashes():
        raise ValueError("generation provenance differs")
    if len(set(seal["tasks"])) != 6 or set(seal["sha256"]) != {name + ".json" for name in seal["tasks"]}:
        raise ValueError("incomplete development scope")
    for name, sha in seal["sha256"].items():
        if Path(name).name != name or digest(directory / name) != sha:
            raise ValueError("generation seal mismatch")
    return seal


def input_context(task, baseline):
    name = task["challenge_id"]
    cfg = Path(task["hardware_config"])
    root = Path(task["source_trial"]) / "packet"
    if digest(cfg) != task["hardware_config_sha256"] or digest(root / "challenge.json") != task["packet_sha256"]:
        raise ValueError("public input changed")
    old = read(baseline / (name + ".json"))
    if old["hardware_config_sha256"] != digest(cfg) or old["packet_sha256"] != digest(root / "challenge.json"):
        raise ValueError("historical seals differ")
    return name, root, {**read(cfg), **POLICY}, old


def compiled_lines(debug):
    return {path: len(debug.store.public_path("source/" + path).read_text(errors="replace").splitlines()) for path in debug.config["compile"]["rtl_files"]}


def audit_task(task, baseline, output, cache):
    name, root, cfg, old = input_context(task, baseline)
    started = time.monotonic()
    debug = HardwareDebug(root, {**cfg, "ranking_mode": "R5"}, cache_dir=cache)
    base = old["rankings"]["R12"]
    files = compiled_lines(debug)
    if sum(files.values()) != old["total_lines"]:
        raise ValueError("source denominator changed")
    slices = debug.slices
    all_slices = slices + debug.static_slices if debug.wave else slices
    audit = scope_index(debug.graph, all_slices, base, files)
    audit["seeds"] = len(debug.seed_records)
    audit.update(positive=[key(r) for r in base if r["score"] > 0], top5=[key(r) for r in base[:5]], top200=[key(r) for r in base[:200]])
    for label, n in (("first", 1), ("two", 2)):
        audit[label] = [(ref["path"].removeprefix("source/"), ref["start_line"], ref["end_line"]) for q in old["packets"]["R12/E5"]["queries"][:n] for ref in q["citations"] if ref["path"].startswith("source/")]
    manifest = CompileManifest.from_vcs(root / "source", **cfg["compile"])
    driver, compilation, report = compile_rtl(root / "source", manifest)
    if report["errors"]:
        raise ValueError("re-elaboration failed")
    recovered = RecoveryBuilder(driver.sourceManager, root / "source").build(compilation.getRoot())
    candidates, traversal = collect(recovered, slices, base)
    # Serialize all candidate proofs before any evaluation reads labels.
    rows = [{"span": span, **{**raw, "families": sorted(raw["families"]), "seeds": sorted(raw["seeds"])}} for span, raw in sorted(candidates.items())]
    write(output / (name + ".json"), {"audit": audit, "candidates": rows, "traversal": traversal, "seconds": time.monotonic() - started,
                                          "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss})
    print("audited", name, flush=True)
    return name


def generate_task(task, baseline, output, cache, audit_dir):
    name, root, cfg, old = input_context(task, baseline)
    started = time.monotonic()
    debug = V12Debug(root, cfg, cache_dir=cache)
    base = old["rankings"]["R12"]
    if debug.ranking != base:
        raise ValueError("P0 ranking differs from the sealed baseline")
    audit = read(audit_dir / (name + ".json"))
    candidates = {tuple(r["span"]): r for r in audit["candidates"]}
    files = compiled_lines(debug)
    pool, delta = extend(base, candidates, files=files)
    ablations = {}
    for family in CLASSES:
        ablation, _ = extend(base, candidates, allowed=tuple(c for c in CLASSES if c != family), files=files)
        ablations[family] = [key(r) for r in ablation]
    rankings, deliveries, audits = {}, {}, {}
    for mode in ("off", "backward", "bidirectional"):
        ranks = debug.set_pool(pool, mode)
        rankings[mode] = ranks
        audits[mode] = debug.static_audit
        deliveries[mode] = query_run(debug)
    directed = exact_delivery(debug, debug.directed_static_query())
    write(output / (name + ".json"), {"base": base, "pool": pool, "delta": delta, "ablations": ablations, "rankings": rankings,
          "deliveries": deliveries, "static": audits, "diagnostic": directed, "waveform": bool(debug.wave), "total_lines": old["total_lines"],
          "seconds": time.monotonic() - started, "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss})
    print("generated", name, flush=True)
    return name


def run(args):
    if digest(args.catalog) != PROTOCOL["catalog_sha256"] or digest(args.baseline / "generation-freeze.json") != PROTOCOL["baseline_freeze_sha256"]:
        raise ValueError("unregistered public catalog or baseline")
    seal = read(args.baseline / "generation-freeze.json")
    tasks = [t for t in read(args.catalog) if t["split"] == "development"]
    names = sorted(t["challenge_id"] for t in tasks)
    if names != sorted(seal["tasks"]) or len(set(names)) != 6:
        raise ValueError("development scope differs")
    for file, sha in seal["sha256"].items():
        if Path(file).name != file or digest(args.baseline / file) != sha:
            raise ValueError("baseline task seal mismatch")
    if args.action == "generate":
        verify_freeze(args.audit, "audit")
    args.output.mkdir(mode=0o700)
    hashes = code_hashes()
    with ProcessPoolExecutor(max_workers=args.jobs, max_tasks_per_child=1) as executor:
        if args.action == "audit":
            futures = [executor.submit(audit_task, t, args.baseline, args.output, args.cache) for t in tasks]
        else:
            futures = [executor.submit(generate_task, t, args.baseline, args.output, args.cache, args.audit) for t in tasks]
        for future in futures:
            future.result()
    if hashes != code_hashes():
        raise ValueError("runtime changed during generation")
    write(args.output / "freeze.json", {"stage": args.action, "tasks": names, "protocol": canonical_sha(PROTOCOL), "runtime": hashes,
          "sha256": {name + ".json": digest(args.output / (name + ".json")) for name in names}})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("audit", "generate"))
    for arg in ("catalog", "baseline", "output", "cache"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--jobs", type=int, default=2)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
