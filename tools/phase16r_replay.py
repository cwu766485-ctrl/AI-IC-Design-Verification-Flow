"""Check sealed R12 CLI replies and sample citations without evaluation labels.

Use the existing trusted development catalog and graph cache. Raw CLI replies
only exist inside a private temporary directory. Print counts, never excerpts.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from runtime.evidence.context_budget import cost
from runtime.evidence.evidence_store import EvidenceStore
from runtime.phase16 import digest, read
from runtime.phase16f import canonical_sha, code_hashes, items_from
from runtime.phase16q import QUERIES
from runtime.phase16r import BASELINE_SHA, FORMAL, POLICY, verify_scope
from runtime.waveform import read_vcd


def check_samples(root, cfg, raw):
    samples = [s for event in raw["obligations"]["events"] for s in event["samples"]]
    if not samples:
        if raw["obligations"]["selected"]:
            raise ValueError("promotion without observations")
        return 0, 0
    path = cfg["waveform"]["path"]
    store = EvidenceStore(root)
    aliases = cfg.get("aliases", {})
    signals = {aliases.get(s["name"], s["name"]) for s in samples}
    wave = read_vcd(store.public_path(path), signals=sorted(signals))
    if wave.sha256 != raw["input_hashes"][path]:
        raise ValueError("different waveform")
    unique = set()
    for sample in samples:
        name = aliases.get(sample["name"], sample["name"])
        t, before = sample["time_fs"], sample["before"]
        bits = wave.value(name, t, before=before)
        location = wave.citation(name, t, before=before)
        if not bits or set(bits) - {"0", "1"} or int(bits, 2) != sample["value"]:
            raise ValueError("unknown or incorrect sample")
        if not location or list(location) != sample["lines"]:
            raise ValueError("sample source mismatch")
        ref = store.register_reference({
            "path": path, "sha256": wave.sha256,
            "start_line": location[0], "end_line": location[1],
        })
        if ref != sample["id"]:
            raise ValueError("sample citation ID mismatch")
        unique.add((name, t, before))
    return len(samples), len(unique)


def replay(task, artifact, cache, tmp):
    cfg = Path(task["hardware_config"])
    root = Path(task["source_trial"]) / "packet"
    if digest(cfg) != task["hardware_config_sha256"] or digest(root / "challenge.json") != task["packet_sha256"]:
        raise ValueError("modified public input")
    raw = read(artifact)
    if raw["policy"] != POLICY or raw["analysis_config_sha256"] != canonical_sha({**read(cfg), **POLICY}):
        raise ValueError("different policy")
    target = tmp / artifact.name
    subprocess.run([
        sys.executable, "-m", "runtime.hardware_session", str(root), str(cfg),
        "--ranking-mode", POLICY["ranking_mode"], "--evidence-mode", POLICY["evidence_mode"],
        "--seed-limit", str(POLICY["seed_limit"]), "--graph-cache", str(cache),
        "--requests", str(tmp / "queries.json"), "--output", str(target),
    ], check=True)
    replies = read(target)
    expected = raw["packets"][FORMAL]["queries"]
    if len(replies) != len(QUERIES) or len(expected) != len(QUERIES):
        raise ValueError("missing query")
    for reply, frozen in zip(replies, expected):
        if canonical_sha(reply) != frozen["reply_sha256"] or cost(reply) != frozen["bytes"]:
            raise ValueError("CLI diverged from the sealed runtime")
    head = [i["content"]["rank"] for i in items_from(replies[0]) if i["kind"] == "RTL"]
    samples, distinct = check_samples(root, read(cfg), raw)
    return dict(task=task["challenge_id"], replies=len(replies), samples=samples,
                distinct_samples=distinct, first_rank_delivered=1 in head)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("catalog", "frozen", "cache"):
        parser.add_argument("--" + field, type=Path, required=True)
    args = parser.parse_args()
    freeze = read(args.frozen / "generation-freeze.json")
    verify_scope(freeze)
    if (
        digest(args.catalog) != freeze["catalog_sha256"]
        or freeze["code_hashes"] != code_hashes()
        or freeze["policy"] != POLICY
        or freeze["baseline_freeze_sha256"] != BASELINE_SHA
    ):
        raise ValueError("different catalog, source or policy")
    tasks = [t for t in read(args.catalog) if t["split"] == "development"]
    if sorted(t["challenge_id"] for t in tasks) != sorted(freeze["tasks"]):
        raise ValueError("development scope differs")
    for name, sha in freeze["sha256"].items():
        if digest(args.frozen / name) != sha:
            raise ValueError("ranking digest mismatch")
    with TemporaryDirectory() as directory:
        tmp = Path(directory)
        (tmp / "queries.json").write_text(json.dumps(QUERIES))
        for t in tasks:
            row = replay(t, args.frozen / (t["challenge_id"] + ".json"), args.cache, tmp)
            print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
