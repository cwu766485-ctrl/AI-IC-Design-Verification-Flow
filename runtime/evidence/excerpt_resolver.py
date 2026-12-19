"""Resolve evidence IDs into the exact V1 citation format."""
import hashlib
from pathlib import Path


def resolve(root, reference):
    root = Path(root).resolve()
    path = root / reference["path"]
    if not path.is_file() or not path.resolve().is_relative_to(root):
        raise ValueError("evidence path outside public root or missing")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != reference["sha256"]:
        raise ValueError("evidence source hash mismatch")
    lines = data.decode(errors="replace").splitlines()
    start, end = reference["start_line"], reference["end_line"]
    if not 1 <= start <= end <= len(lines):
        raise ValueError("invalid evidence span")
    return {"path": reference["path"], "start_line": start, "end_line": end,
            "excerpt": "\n".join(lines[start-1:end])}


def materialize_details(details, store):
    """Accept Evidence IDs for V1.1 and materialize before the V1 evaluator."""
    result = dict(details)
    result["supporting_evidence"] = [
        store.resolve(item["evidence_id"]) if isinstance(item, dict) and set(item) == {"evidence_id"} else item
        for item in details["supporting_evidence"]]
    return result
