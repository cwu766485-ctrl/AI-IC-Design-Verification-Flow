"""Structural checks only: formal transfer outcomes never enter this suite."""
from collections import Counter, defaultdict
import re

from tools.v12.transfer.challenge import cases


def test_grouped_transfer_designs():
    rows = list(cases(4321))
    assert rows == list(cases(4321))
    assert len(rows) == len({r["rtl"] for r in rows}) == 192
    by_pair = defaultdict(dict)
    for row in rows:
        by_pair[row["pair"]][row["variant"]] = row
        mutant, clean = row["rtl"].splitlines(), row["corrected"].splitlines()
        deltas = [i for i, (a, b) in enumerate(zip(mutant, clean, strict=True), 1) if a != b]
        assert deltas == [row["target"]]
        assert all(token not in row["rtl"] for token in ("{|", "|:", "|}", "STUCK", "EXIT"))
        assert "module tb;" in row["stimulus"]
        for field in ("top", "request", "wait", "seed"):
            for piece in ("stimulus", "rtl", "corrected"):
                assert re.search(r"\b" + row[field] + r"\b", row[piece])
    assert len(by_pair) == 96
    grouped = Counter()
    for variants in by_pair.values():
        a, b = variants["plain"], variants["renamed"]
        grouped[a["family"]] += 1
        for field in ("family", "pair", "message", "target"):
            assert a[field] == b[field]
        for piece in ("rtl", "corrected", "stimulus"):
            # Recover the bijection by aligning every token, including literals,
            # all local identifiers and punctuators. Check whitespace separately.
            tokens = r"\w+|\W"
            pairs = list(zip(re.findall(tokens, a[piece]), re.findall(tokens, b[piece]), strict=True))
            mapping = dict(pairs)
            assert len(set(mapping.values())) == len(mapping)
            for before, after in pairs:
                assert mapping[before] == after
                assert before == after or re.fullmatch(r"p\d+", after)
            for field in ("top", "request", "wait", "seed"):
                assert mapping[a[field]] == b[field] != a[field]
    assert len(grouped) == 8 and set(grouped.values()) == {12}
