import json
import os
import pytest

from tools.v16 import project as p


def fixture(root):
    for name in ('lists/sub','rtl','include'):
        (root/name).mkdir(parents=True)
    (root/'lists/start.f').write_text(
        '// relative filelist\n-F sub/nested.f\n-f ../root.f\n'
        '+define+ENABLED+SHIFT=1\n-P top.W=12\n-timescale=1ns/1ps\n')
    (root/'lists/sub/nested.f').write_text('+incdir+../../include\n../../rtl/leaf.sv\n')
    # For -f the referenced list is located from the parent, while its contents
    # have root-relative paths. For -F its contents are relative to itself.
    (root/'root.f').write_text('rtl/top.sv /* module */\n')
    (root/'include/width.svh').write_text('\x60define FACTOR 2\n')
    (root/'rtl/leaf.sv').write_text(
        '\x60include "width.svh"\nmodule leaf #(parameter N=4)(output wire [N-1:0] y);\n'
        '\x60ifdef ENABLED\nassign y=\x60FACTOR << \x60SHIFT;\n\x60endif\nendmodule\n')
    (root/'rtl/top.sv').write_text(
        'module top #(parameter W=3)(output wire [W-1:0] result);\n'
        'if (W>8) begin : wide\nleaf #(.N(W)) child(result);\nend\nendmodule\n')
    return dict(argv=['-F','lists/start.f'], top='top', rtl_files=['rtl/leaf.sv','rtl/top.sv'],
                headers=['include/width.svh'], filelists=['lists/start.f','lists/sub/nested.f','root.f'])


def test_real_compile_and_seal(tmp_path):
    config = fixture(tmp_path)
    # This sibling is neither a compile input nor an input to the seal.
    (tmp_path/'include/unused.svh').symlink_to(tmp_path/'include/width.svh')
    report = p.inspect_project(tmp_path, config)
    assert report['errors'] == 0 and report['generates'] == ['top.wide']
    assert report['compile']['defines'] == ['ENABLED','SHIFT=1']
    assert report['compile']['parameters'] == {'W':'12'}
    assert report['compile']['include_dirs'] == ['include']
    assert report['compile']['timescale'] == '1ns/1ps'
    assert set(report['compile']['hashes']) == set(p.inventory(config))
    assert [(r['instance'],r['module']) for r in report['instances']] == [
        ('top','top'), ('top.wide.child','leaf')]
    assert report['instances'][1]['ports']['y'] == 12
    assert report['instances'][1]['source']['path'] == 'rtl/leaf.sv'
    assert str(tmp_path) not in json.dumps(report)
    with (tmp_path/'include/width.svh').open('a') as header:
        header.write('// authorized change\n')
    assert p.inspect_project(tmp_path, config)['seal'] != report['seal']


@pytest.mark.parametrize('option',[
    '-f /outside.f','-F ../../../outside.f','-F start.f',
    '+incdir+../../secrets','rtl/undeclared.sv','-pvalue+unrelated.W=4',
    '-P child.P=1','-y external','-F','-P','-timescale','-f *.f',
    '; touch marker', '$(touch marker)', '+define+LEAK=$HOME', '-v ./library.v',
])
def test_reject_escape_and_shell_without_execution(tmp_path, option, monkeypatch):
    config = fixture(tmp_path)
    (tmp_path/'lists/start.f').write_text(option+'\n')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(p.subprocess, 'run', lambda *args,**kw: pytest.fail('unexpected execution'))
    with pytest.raises(ValueError):
        p.flatten(tmp_path,config)
    assert not (tmp_path/'marker').exists()


@pytest.mark.parametrize('unsafe', ['"../../../bad.svh"', '"/etc/passwd"', '"not_allowed.svh"',
                                    '\x60DYNAMIC_PATH'])
def test_reject_unlisted_includes(tmp_path, unsafe):
    config = fixture(tmp_path)
    (tmp_path/'rtl/leaf.sv').write_text('\x60include '+unsafe+'\n')
    with pytest.raises(ValueError):
        p.flatten(tmp_path,config)


@pytest.mark.parametrize('unsafe', ['soft','hard','directory','fifo'])
def test_reject_links_and_special_files(tmp_path, unsafe):
    root = tmp_path/'public'
    root.mkdir()
    outside = tmp_path/'sibling.sv'
    outside.write_text('outside')
    if unsafe == 'soft':
        (root/'file.sv').symlink_to(outside)
    if unsafe == 'hard':
        os.link(outside,root/'file.sv')
    if unsafe == 'directory':
        (root/'sub').symlink_to(tmp_path,target_is_directory=True)
    if unsafe == 'fifo':
        os.mkfifo(root/'file.sv')
    name = 'sub/sibling.sv' if unsafe == 'directory' else 'file.sv'
    with pytest.raises((OSError,ValueError)):
        p.read_authorized(root,[name])


def test_no_extra_packet_inputs(tmp_path):
    case = dict(files=['a.sv'],top='example',expected=[1,9,2],observe='out')
    (tmp_path/'case.json').write_text(json.dumps(case))
    assert p.packet_config(tmp_path) == dict(top='example',rtl_files=['a.sv'],
                                            argv=['+incdir+.','a.sv'], headers=[])
    assert p.packet_config(tmp_path,True)['rtl_files'] == ['a.sv','bench.sv']
    assert p.packet_config(tmp_path,True)['timescale'] == '1ns/1ps'


def test_verify_numeric_parameters_and_missing_inputs(tmp_path):
    config = fixture(tmp_path)
    config['argv'] = ['vcs', *config['argv'], '-pvalue+top.DELAY=3','-PCount=6']
    params = p.flatten(tmp_path, config)['parameters']
    assert params == {'W':'12','DELAY':'3','Count':'6'}
    config['rtl_files'].append('another.sv')
    with pytest.raises(ValueError, match='missing'):
        p.flatten(tmp_path, config)
