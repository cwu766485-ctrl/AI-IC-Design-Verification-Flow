"""Resolve immutable inference files, including the two pre-maintenance copies."""
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def scored_source(relative, expected):
    path = ROOT / relative
    if (Path(relative).is_absolute() or '..' in Path(relative).parts or path.is_symlink()
            or not path.resolve().is_relative_to(ROOT)):
        raise ValueError('source boundary')
    actual = sha256(path.read_bytes()).hexdigest()
    if actual == expected:
        return path
    versions = json.loads((ROOT / 'docs/v1.12/delivery.json').read_bytes())['sources']
    archive = ROOT / 'tools/v112/frozen' / (path.name + '.txt')
    if (versions.get(relative) != dict(delivered=actual, scored=expected)
            or archive.is_symlink() or not archive.resolve().is_relative_to(ROOT)
            or sha256(archive.read_bytes()).hexdigest() != expected):
        raise ValueError(f'frozen solver source drift for {relative}')
    return archive
