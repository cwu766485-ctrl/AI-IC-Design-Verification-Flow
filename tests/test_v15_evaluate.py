import pytest

from tools.v15.evaluate import aggregate, changed, checked, references


def test_changes_no_credit_for_insertions_and_skipped_lines(tmp_path):
    (tmp_path/'x.sv').write_text('head\n// before\n  \nold\nend\n')
    labels, counts = changed(tmp_path, [('x.sv', b'intro\nhead\nnew\nend\n')])
    assert labels == {('x.sv', 4)}
    assert counts == {'insert_only_lines': 1, 'excluded_blank_or_comment': 2}


def test_unchanged_and_inserted_only(tmp_path):
    (tmp_path/'x.v').write_text('line\n')
    for new in (b'line\n', b'line\nmore\n'):
        assert not changed(tmp_path, [('x.v', new)])[0]


@pytest.mark.parametrize('source,expected', [
    ('File a.v\n2 assign x = y;', 0), ('File a.v\n2 assign x = z;', 1),
    ('File a.v\n1 assign x = y;', 3), ('File a.v\n', 1),
    ('File a.v\n2 assign x = y;\n2 assign x = y;', 1)])
def test_citations_match_visible_and_declared_lines(source, expected):
    verified, errors = references('1 0 1\n'+source, {'lines': {'a.v': [2]}},
                                  {'a.v': ['foo', '  assign x = y;']})
    assert errors == expected
    if not errors:
        assert verified == {('a.v', 2)}


def test_reject_changed_fixture(tmp_path):
    p = tmp_path/'input'
    p.write_text('unsealed')
    with pytest.raises(ValueError, match='changed'):
        checked(p, '0'*64)


def test_macro_is_per_project_and_counts_lost_hits_separately():
    def row(n, old, new, lost):
        def arm(hits):
            return dict(hits=hits, bytes=100, citation_errors=0, verified_lines=20, first_correct=True)
        return dict(repo='shared/foo', old_lines=n, r6=arm(old), v15=arm(new), lost=lost,
                    gained=new-old+lost, insert_only_lines=0, excluded_blank_or_comment=0)
    total = aggregate([row(1, 1, 0, 1), row(10, 2, 5, 1), row(0, 0, 0, 0)])
    assert total['owners'] == 1 and total['evaluable'] == 2
    assert total['v15']['macro_coverage'] == .25
    assert total['lost'] == 2 and total['gained'] == 4
    assert total['r6']['any_hit'] == 2 and total['v15']['any_hit'] == 1
