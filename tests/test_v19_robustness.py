"""Checks on the independent serializer checker, with no solver execution."""
from hashlib import sha256

import pytest

from tools.v19.robustness import PROTOCOL, WIDTHS, fixture, representable, vectors


def test_predeclared_configuration_sets():
    assert sha256(PROTOCOL.encode()).hexdigest() == '92a231d9212e3819df5bf130b73615cd0e5a5b0d885e1ab013e16ec4dbd5ff8d'
    assert WIDTHS == (*range(3, 34), 63, 64, 65)
    assert [w for w in WIDTHS if not representable(w)] == [3, 5, 9, 17, 33, 65]


@pytest.mark.parametrize('msb', (0, 1))
def test_serializer_transactions(msb):
    for width in WIDTHS:
        seq = list(vectors(width, msb))
        assert [row[:3] for row in seq] == [row[:3] for row in vectors(width, 1-msb)]
        assert fixture(width, msb)[1] == [row[-1] for row in seq]
        launches = [i for i, row in enumerate(seq) if row[1]]
        assert len(launches) == 10
        for ordinal, i in enumerate(launches):
            assert seq[i-1][-1] == 0
            count = width//2 if ordinal == 8 else width
            assert seq[i+count][-1] == 0
            assert seq[i+count][0] == int(ordinal == 8)
            for k in range(count):
                index = width-1-k if msb else k
                assert seq[i+k][-1] == 2 | ((seq[i][2] >> index) & 1)


def test_guard_against_changed_choices(tmp_path):
    from tools.v19.robustness import prepare
    (tmp_path/'seal.json').write_text('{}')
    with pytest.raises(ValueError, match='changed choices'):
        prepare(tmp_path, tmp_path, tmp_path/'out')


def test_iverilog_quiet_finish_for_strict_parser():
    bench, _ = fixture(8, 1)
    assert '$finish(0);' in bench
    assert '$finish;' not in bench
