"""Only mounted in the single-public-packet sandbox."""
import sys
from pathlib import Path

from tools.v14r2.spectrum import encoded, require
from tools.v110.compat import profile
from tools.v110.replica.observer import record
from tools.v112.search import run


def main():
    root = Path('/public')
    require(not Path('/private').exists() and not Path('/source/tests').exists()
            and not Path('/source/tools/v112/evaluate.py').exists(), 'unexpected input')
    with profile(sys.argv[1]):
        result = run(root, record(root), compare=True)
    sys.stdout.buffer.write(encoded(dict(result, profile=sys.argv[1])))


if __name__ == '__main__':
    main()
