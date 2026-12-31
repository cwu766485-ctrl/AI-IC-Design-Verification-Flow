"""Keep the prospective study byte-identical after unscored maintenance."""
from pathlib import Path

from tools.v112.recount import check, digest, read, safe_path

ROOT = Path(__file__).resolve().parents[2]


def frozen(name, expected, root=ROOT):
    check(safe_path(name), 'unsafe source')
    source = root / name
    check(source.resolve().is_relative_to(root) and not source.is_symlink(), 'source escape')
    if name == 'tools/v113/induction.py':
        pair = read(root / 'docs/v1.13/delivery.json')['sources'][name]
        archive = root / 'tools/v113/frozen/induction.py.txt'
        check(pair == dict(scored=expected, delivered=digest(source)) and
              archive.resolve().is_relative_to(root) and not archive.is_symlink() and
              digest(archive) == expected, 'induction source drift')
        return archive
    check(digest(source) == expected, 'source drift')
    return source
