"""Freeze the imported inference modules, excluding fixture builders and evaluators."""
from pathlib import Path
import shutil
import sys

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT/'docs/v1.12'
WORKER = "import sys;sys.path.insert(0,'/source');from tools.v112.worker import main;main()"


def manifest():
    from tools.v112 import worker  # noqa: F401
    files = {'configs/v1.2/protocol.json', 'docs/v1.6/policy.json', 'configs/v1.4/r3/protocol.json'}
    for obj in list(sys.modules.values()):
        if not getattr(obj, '__file__', ''):
            continue
        path = Path(obj.__file__).resolve()
        if path.is_relative_to(ROOT) and path.suffix == '.py' and path != Path(__file__).resolve():
            files.add(str(path.relative_to(ROOT)))
    return {k:digest(ROOT/k) for k in sorted(files)}


def install(target, doc=DOC, *, source="solver.json"):
    for rel, expected in read(doc/source).items():
        path = ROOT/rel
        require(path.resolve().is_relative_to(ROOT) and '..' not in Path(rel).parts
                and not Path(rel).is_absolute() and not path.is_symlink(), 'source boundary')
        dest = target/rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        require(digest(dest) == expected, 'frozen solver drift')


if __name__ == '__main__':
    if '--replication' in sys.argv:
        from tools.v112 import replica  # noqa: F401
        save(DOC/'solver-r2.json', manifest())
    else:
        save(DOC/'solver.json', manifest())
