"""Supplemental compatibility check using the existing evaluator, with no repairs."""
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from transfer import digest, load, save, verify


def check(uid):
    try:
        return qualify(data / uid, observer=record, strict_replay=False)
    except Exception as error:
        stderr = getattr(error, "stderr", b"") or b""
        if isinstance(stderr, bytes):
            stderr = stderr.decode(errors="replace")
        return {"error": f"{type(error).__name__}: {error}", "stderr": stderr}


if __name__ == "__main__":
    from tools.v110.preflight import qualify
    from tools.v110.replica.observer import record

    root = Path(__file__).resolve().parent
    manifest = root / "freeze.json"
    data = root / "data"
    verify(data, manifest)
    identifiers = load(data / "ids.json")
    with ThreadPoolExecutor(max_workers=4) as workers:
        receipts = dict(zip(identifiers, workers.map(check, identifiers), strict=True))
    passed = sum(row.get("profile") == "strict" for row in receipts.values())
    save(root / "harness-preflight.json",
         {"freeze_sha256": digest(manifest), "strict_count": passed, "cases": receipts})
    print(f"Existing evaluator: {passed}/{len(receipts)} strict cases.")
    verify(data, manifest)
    raise SystemExit(passed != len(receipts))
