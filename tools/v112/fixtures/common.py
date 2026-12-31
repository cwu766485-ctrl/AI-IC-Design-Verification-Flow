"""Shared inputs and verification for the frozen V1.12 fixture recipes."""
from hashlib import sha256
import json
from pathlib import Path


FIXTURES = Path(__file__).resolve().parent
PREFLIGHT = FIXTURES.parents[2] / "docs" / "v1.12"


def read_selection(group):
    content = (FIXTURES / group / "selection.json").read_bytes()
    seals = json.loads((FIXTURES / "selection-digests.json").read_text())
    if sha256(content).hexdigest() != seals[group]["portable_sha256"]:
        raise ValueError(f"{group} portable selection checksum mismatch")
    return json.loads(content)


def repository(recipe, roots, name):
    for root in roots or [recipe / "repos"]:
        candidate = root / name
        if candidate.is_dir():
            return candidate
    raise ValueError(f"Missing public Git mirror for {name}. Supply a --repos directory.")


def verify_data(root, group):
    """Compare newly generated fixture files with the published preflight manifest."""
    expected = json.loads((PREFLIGHT / f"{group}-preflight.json").read_text())["files"]
    actual = {
        path.relative_to(root).as_posix(): sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file()
    }
    missing = sorted(expected.keys() - actual.keys())
    unexpected = sorted(actual.keys() - expected.keys())
    changed = sorted(name for name in expected.keys() & actual.keys()
                     if expected[name] != actual[name])
    if missing or unexpected or changed:
        raise ValueError(f"{group} fixture drift. Missing {missing}. "
                         f"Unexpected {unexpected}. Changed {changed}.")
    print(f"{group}: verified {len(actual)} files", flush=True)
