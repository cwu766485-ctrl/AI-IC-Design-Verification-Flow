"""Synthetic fixtures only. No remote inputs, solvers or simulations."""
import json

import pytest

from tools.v17 import split


LOGIC = """
module source(input logic clk, load, select,
              input logic [7:0] data, mask, output logic [7:0] y);
  logic [7:0] tmp, last;
  always_ff @(posedge clk) begin
    if (load && !select) begin
      tmp <= (mask ^ data) + 8'hfF;
      last <= data ^ 8'h0F;
    end else if (select) begin
      tmp <= tmp - 1;
      last <= {last[6:0], tmp[2]};
    end else begin
      tmp <= tmp + 3;
      last <= (data - 2) & mask;
    end
  end
  assign y = tmp ^ last;
endmodule
"""
SHORT = 'module gate1(input a, b, output y); assign y = a & b; endmodule'
OTHER = 'module other(input p, q, output t); assign t = p | q; endmodule'


def make(folder, key='secret-design', group='test', rtl=LOGIC, **metadata):
    folder.mkdir()
    files = rtl if isinstance(rtl, list) else [rtl]
    manifest = {'files': [f'hidden{k}.sv' for k in range(len(files))]}
    for name, source in zip(manifest['files'], files, strict=True):
        (folder / name).write_text(source)
    (folder / 'case.json').write_text(json.dumps(manifest))
    return dict({'id': key, 'split': group, 'repo': 'private/secret',
                 'public': folder, 'lineage': 'private-family'}, **metadata)


@pytest.fixture
def baseline(tmp_path):
    return make(tmp_path / 'known', key='known', group='development',
                lineage='known', repo='open/ref')


def check_reason(a, b, kind, status):
    result = split.audit([b, a])
    assert result['status'] == status
    issue = result['blocking' if status == 'BLOCKED' else 'review']
    assert kind in issue[0]['reasons']
    assert issue[0]['development'] == split.opaque(a['id'])
    assert issue[0]['test'] == split.opaque(b['id'])
    assert split.audit([a,b]) == result
    return result


@pytest.mark.parametrize('metadata,reason', [
    ({'repo': 'Open/REF.git'}, 'same_repository'),
    ({'lineage': 'KNown'}, 'same_lineage'),
    ({'pair': 'fk01', 'variant': 'anonymous'}, 'same_pair'),
])
def test_cross_partition_identity_blocks(tmp_path, baseline, metadata, reason):
    baseline.update(pair='fk01', variant='named')
    b = make(tmp_path / 'new', rtl=SHORT, **metadata)
    check_reason(baseline, b, reason, 'BLOCKED')


def test_owner_is_review_not_lineage(tmp_path, baseline):
    b = make(tmp_path / 'new', rtl=OTHER, repo='OPEN/other')
    check_reason(baseline, b, 'same_owner', 'REVIEW')


def test_exact_source_blocks_even_when_files_renamed_and_reordered(tmp_path):
    a = make(tmp_path / 'dev', 'a', 'development', [SHORT, LOGIC], lineage='a', repo='')
    b = make(tmp_path / 'new', rtl=[LOGIC, SHORT])
    check_reason(a, b, 'same_rtl', 'BLOCKED')


def test_alpha_rename_ignores_comments_and_file_boundaries(tmp_path):
    a = make(tmp_path / 'dev', 'a', 'development', [SHORT, LOGIC], lineage='a', repo='')
    renamed = LOGIC.replace('source', 'u').replace('data', 'd0').replace('tmp', 'mixed')
    b = make(tmp_path / 'new', rtl='// dummy\n' + renamed + '\n' + SHORT)
    result = check_reason(a, b, 'renamed_or_reordered_rtl', 'BLOCKED')
    serialized = json.dumps(result)
    for secret in ['source(', 'secret', 'known', 'private', 'hidden0', str(tmp_path), 'tmp <=']:
        assert secret not in serialized


@pytest.mark.parametrize('change', [
    LOGIC.replace("8'hfF", "8'hfC"),
    LOGIC.replace('tmp ^ last', 'tmp ^ tmp'),
    LOGIC.replace('tmp <= tmp - 1;', '// edit\n tmp <= tmp + 1;'),
])
def test_near_matches_need_review_even_when_names_change(tmp_path, baseline, change):
    b = make(tmp_path / 'new', rtl=change.replace('mask', 'unknown1').replace('tmp', 'unknown2'))
    check_reason(baseline, b, 'similar_module', 'REVIEW')


def test_adjacent_statements_reordered(tmp_path, baseline):
    changed = LOGIC.replace('tmp <= tmp + 3;\n      last <= (data - 2) & mask;',
                            'last <= (data - 2) & mask; tmp <= tmp + 3;')
    b = make(tmp_path / 'new', rtl=changed.replace('tmp', 'unknown2'))
    check_reason(baseline, b, 'reordered_statements', 'REVIEW')


def test_partial_module_match_does_not_merge_distinct_designs(tmp_path, baseline):
    b = make(tmp_path / 'new', rtl=[LOGIC, OTHER])
    check_reason(baseline, b, 'shared_module', 'REVIEW')


def test_tiny_template_has_no_automatic_exclusion(tmp_path):
    a = make(tmp_path / 'dev', 'a', 'development', SHORT, lineage='a', repo='')
    b = make(tmp_path / 'new', rtl=SHORT)
    check_reason(a, b, 'short_or_template_same_rtl', 'REVIEW')
    (b['public'] / 'hidden0.sv').write_text(SHORT.replace('gate1', 'net2'))
    check_reason(a, b, 'short_or_template_renamed_or_reordered_rtl', 'REVIEW')


def test_long_declaration_template_is_still_a_template(tmp_path):
    ports = ', '.join(f'input wire [{i}:0] d{i}' for i in range(50))
    rtl = f'module top({ports}, output z); assign z = d0[0]; endmodule'
    a = make(tmp_path / 'dev', 'a', 'development', rtl, lineage='a', repo='')
    b = make(tmp_path / 'new', rtl=rtl)
    check_reason(a, b, 'short_or_template_same_rtl', 'REVIEW')


def test_same_split_and_transitive_reuse_count_once(tmp_path, baseline):
    a = make(tmp_path / '1', rtl=SHORT, pair=0, variant='anonymous')
    b = make(tmp_path / '2', key='b', rtl=SHORT, pair=0, variant='named', lineage='B', repo='')
    c = make(tmp_path / '3', key='c', rtl=OTHER, pair=1, lineage='B', repo='org/q')
    d = make(tmp_path / '4', key='d', rtl=OTHER, pair=2, lineage='D', repo='org/p')
    result = split.audit([baseline,a,b,c,d])
    assert result['status'] == 'PASS'
    assert result['counts']['test_clusters'] == 2
    assert result['counts']['test_repositories'] == 3
    assert result['counts']['test_owners'] == 2
    assert sorted(map(len, result['test_clusters'])) == [1,3]


def test_does_not_open_bench_or_unlisted_includes(tmp_path, baseline):
    b = make(tmp_path / 'new', rtl='`include "not-here.svh"\n' + SHORT)
    folder = b['public']
    (folder / 'bench.sv').symlink_to(tmp_path / 'missing')
    one = split.audit([baseline, b])
    assert one['status'] == 'PASS'
    (folder / 'case.json').write_text(json.dumps({'files': ['hidden0.sv'], 'expected': ['private']}))
    assert split.audit([baseline,b]) == one
    (folder / 'hidden0.sv').write_text(OTHER)
    assert split.audit([baseline,b])['manifest_sha256'] != one['manifest_sha256']


@pytest.mark.parametrize('invalid', [
    {'split':'unknown'}, {'lineage':''}, {'repo':'url/with/path'}, {'id':'known'}, {'pair':''},
])
def test_invalid_split_or_identity_refused(tmp_path, baseline, invalid):
    b = make(tmp_path / 'new')
    b.update(invalid)
    with pytest.raises(ValueError):
        split.audit([baseline,b])


def test_needs_both_partitions(baseline):
    with pytest.raises(ValueError):
        split.audit([baseline])


@pytest.mark.parametrize('name', ['bench.sv','../outside.v','/tmp/source.sv','hidden0.sv'])
def test_illegal_paths_and_links_refused(tmp_path, baseline, name):
    b = make(tmp_path / 'new')
    folder = b['public']
    (folder / 'case.json').write_text(json.dumps({'files': [name]}))
    if name == 'hidden0.sv':
        (folder / name).rename(tmp_path / name)
        (folder / name).symlink_to(tmp_path / name)
    with pytest.raises(ValueError):
        split.audit([baseline,b])


def test_cli_checks_relative_paths_and_refuses_output_overwrite(tmp_path, baseline, capsys):
    b = make(tmp_path / 'new')
    cfg = tmp_path / 'rows.json'
    out = tmp_path / 'report.json'
    cfg.write_text(json.dumps([dict(x, public=x['public'].name) for x in [baseline,b]]))
    assert split.main([str(cfg), '--out', str(out)]) == 1
    assert json.loads(out.read_text()) == split.audit([baseline,b])
    with pytest.raises(SystemExit) as e:
        split.main([str(cfg), '--out', str(out)])
    assert e.value.code == 2
    assert str(tmp_path) not in capsys.readouterr().err
