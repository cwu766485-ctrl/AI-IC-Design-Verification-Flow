"""Pin the delivered V1.12 comparator and the V1.13 worker separately."""
from pathlib import Path
import shutil
import sys

from tools.v14r2.isolation import digest, read
from tools.v14r2.spectrum import require

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / 'docs/v1.13'
WORKER = "import sys;sys.path.insert(0,'/source');from tools.v113.worker import main;main()"
PRIOR = WORKER.replace('v113.worker', 'v112.replica')


def manifest():
    from tools.v113 import worker  # noqa: F401
    old = read(DOC.parent / 'v1.12/solver-r2.json')
    fixes = read(DOC.parent / 'v1.12/delivery.json')['sources']
    for path, pair in fixes.items():
        require(old[path] == pair['scored'], 'historical source changed')
        old[path] = pair['delivered']
    files = set(old)
    for obj in list(sys.modules.values()):
        if not getattr(obj, '__file__', ''):
            continue
        path = Path(obj.__file__).resolve()
        if path.is_relative_to(ROOT) and path.suffix == '.py' and path != Path(__file__).resolve():
            files.add(str(path.relative_to(ROOT)))
    from tools.v113.snapshot import frozen
    scored = read(DOC / 'solver.json')
    result = {key: digest(frozen(key, scored[key])) for key in sorted(files)}
    require(old.items() <= result.items(), 'baseline drift')
    require(set(result) - set(old) == {'tools/v113/' + key + '.py' for key in
            ('__init__', 'worker', 'search', 'induction', 'transactions')}, 'unregistered dependency')
    return old, result


def install(target, previous=False):
    from tools.v113.snapshot import frozen
    manifest = read(DOC / ('baseline.json' if previous else 'solver.json'))
    for name, expected in manifest.items():
        path = frozen(name, expected)
        require(not Path(name).is_absolute() and '..' not in Path(name).parts and
                not path.is_symlink() and path.resolve().is_relative_to(ROOT), 'unsafe source')
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        require(digest(dest) == expected, 'frozen solver drift')


if __name__ == '__main__':
    old, new = manifest()
    require(old == read(DOC / 'baseline.json') and new == read(DOC / 'solver.json'),
            'scored source roster drift')
    print('PASS: immutable baseline and scored worker')
