"""Invariants of the transfer panel, independent of prediction or labels."""
import re

import pytest

from tools.v13.panel import CHECKER, DESIGNS, IDENT, LOADS, RESERVED, circuit


@pytest.mark.parametrize('family', DESIGNS)
def test_distinct_sites_and_protocol_crossing(family):
    sites, protocols, loads = set(), set(), set()
    for site in range(4):
        broken, fixed, bench, target, _, _ = circuit(family, site, False)
        sites.add(target)
        assert [i for i, (a, b) in enumerate(zip(broken.splitlines(), fixed.splitlines(),
                                                strict=True), 1) if a != b] == [target]
        assert '$error("WAIT_EXPIRED")' in bench.splitlines()[10]
        taps = [s for s in broken.splitlines() if s.startswith('wire observe')]
        loads.add(len(taps))
        protocols.add(('while(' in bench, any('pending' in s for s in taps)))
    assert len(sites) == 4
    assert loads == set(LOADS)
    assert len(protocols) == 4


@pytest.mark.parametrize('family', DESIGNS)
def test_paired_bijection_preserves_literals_and_ports(family):
    for site in range(4):
        plain = circuit(family, site, False)
        masked = circuit(family, site, True)
        assert plain[3] == masked[3]
        # Recover a single bijection from both designs and the executable checker.
        aliases = {}
        for i in (0, 1, 2, 4, 5):
            for name, alias in zip(IDENT.findall(plain[i]), IDENT.findall(masked[i]), strict=True):
                if name != alias:
                    assert re.fullmatch('q[0-9a-f]{12}', alias)
                    assert aliases.setdefault(name, alias) == alias
        assert set(aliases) == (set(IDENT.findall(plain[0]+plain[1])) - RESERVED) | CHECKER
        assert len(set(aliases.values())) == len(aliases)
        for i in (0, 1, 2, 4, 5):
            assert IDENT.sub(lambda m: aliases.get(m[0], m[0]), plain[i]) == masked[i]
            assert re.findall(r"\d+'[a-zA-Z][0-9a-f]+", plain[i]) == re.findall(
                r"\d+'[a-zA-Z][0-9a-f]+", masked[i])
