"""R6 instrumentation, source identity, exact page boundaries and fallback."""
import json

import pytest

from tools.v14r6 import observe as ob


def project(root, name='carry'):
    root.mkdir()
    (root/'piece.sv').write_text(f'''module piece(input [3:0] x, output z);
wire {name} = ^x;
assign z = {name};
endmodule
''')
    (root/'core.v').write_text('''module core(input [3:0] p, output q);
piece part(p,q);
endmodule
''')
    (root/'bench.sv').write_text('''module tb;
reg [3:0] inp;
wire observed;
integer i;
core dut(inp,observed);
initial begin
    for(i=0;i<3;i=i+1) begin
        inp=i;
        #1 $display("OBS %0d %b",i,observed);
    end
end
endmodule
''')
    case = dict(top='core', observe='q', expected=[0, 0, 1], files=['core.v','piece.sv'])
    (root/'case.json').write_text(json.dumps(case))
    return case


def trace():
    return dict(width=1, values=[0, 1, 1], pins=[{'p': 0}, {'p': 1}, {'p': 2}],
                probes=[{'d': 0, 'u': None}, {'d': 1, 'u': 2}, {'d': 1, 'u': 2}])


def test_rename_observation_is_invariant(tmp_path):
    results = []
    for name in ('carry','v0304'):
        folder = tmp_path/name
        case = project(folder, name)
        driver, comp, dut = ob.bind(folder, case)
        raw, work = ob.dependency_index(folder, case, driver, dut)
        pins, probes = ob.sample_plan(dut, raw)
        assert pins == {'p': 4} and probes['part.'+name] == 1
        results.append([(span, x['priority']) for span, x in raw.items()])
    assert results[0] == results[1]


def test_unknown_is_not_a_transition():
    first, chosen, delta = ob.contrast({'expected':[0,0,1]}, trace())
    assert (first, chosen, delta) == (1, 0, {'d':[0,1]})


def test_no_invented_comparison():
    t = trace()
    assert ob.contrast({'expected':[1,0,0]}, t) == (0, None, {})
    assert ob.contrast({'expected':[0,1,1]}, t) == (None, None, {})
    t['pins'][1]['p'] = None
    assert ob.contrast({'expected':[0,0,1]}, t) == (1, None, {})


def test_trace_roundtrip_and_header():
    out = ob.table({'expected':[0,0,1]}, trace())
    assert out.splitlines()[1].endswith('\t?')
    assert ob.page(out, 1, 1).splitlines() == [out.splitlines()[0], out.splitlines()[2]]
    assert ob.page(out, 2, 2).splitlines()[1].startswith('2\t')
    assert ob.page('a\n\nc\n',2,2,rtl=True) == '2 \n3 c\n'


@pytest.mark.parametrize('start,count', [(-1, 1), (0, 0), (2, 1), (True, 2), (0,33)])
def test_bad_page(start,count):
    with pytest.raises(ValueError):
        ob.page('head\n0\n1\n', start, count)


def test_page_never_silently_truncates():
    with pytest.raises(ValueError, match='too large'):
        ob.page('x'*ob.PAGE_BYTES, 1, 1, rtl=True)


def test_unknown_probe_packed_as_invalid():
    bench = '$display("OBS %0d %b",n,s);'
    augmented, fields = ob.instrument(bench, 'u', {'p':4}, {'part.q':1})
    assert 'u.part.q' in augmented and "=== 1'bx" in augmented
    out = ob.unpack([0b1_10000_00], 8, fields)
    assert out['values']==[1] and out['pins']==[{'p':0,'part.q':None}]
    assert ob.instrument('no simple observation', 'u', {'p':4}, {})[1] == []


def test_structural_and_dynamic_sites_are_distinct():
    t = trace()
    t['dependencies'] = [dict(priority=[0,1,1], span=['x.sv',4,4], signal='d',target='y')]
    sites = ob.change_sites(t, 1, {})
    assert sites == ['d previous 0->1 guard for y x.sv:4-4']
    assert ob.change_sites(t, 0, {}) == []


def test_whole_tie_and_changed_group_priority(tmp_path):
    folder = tmp_path/'src'
    case = project(folder)
    dependencies = [dict(priority=[0,1,0], span=['piece.sv',n,n], signal=s, target=s)
                    for n,s in [(2,'a'),(3,'b')]]
    t = dict(dependencies=dependencies)
    text, *_ = ob.excerpts(folder, case, t, {}, 35)
    assert not text
    text, *_ = ob.excerpts(folder, case, t, {'b':[0,1]}, 35)
    assert '3 assign z = carry;' in text and '2 wire' not in text


def test_read_back_checks_manifest_and_sums(tmp_path,monkeypatch,capsys):
    folder = tmp_path/'src'
    project(folder)
    spec = tmp_path/'spec'
    spec.write_text('checker')
    out = tmp_path/'out'
    t = dict(trace(), dependencies=[], inputs=ob.packet(folder), work={'truncated':False})
    monkeypatch.setattr(ob,'record',lambda f: t)
    args = ['--packet',str(folder),'--out',str(out)]
    ob.main(['build', *args, '--spec',str(spec)])
    ob.main(['read', *args, '--start','1','--count','1','--file','piece.sv'])
    assert capsys.readouterr().out.startswith('1 module piece')
    with pytest.raises(ValueError, match='unknown source'):
        ob.main(['read', *args, '--start','1','--file','../spec'])
    (out/'trace.tsv').write_text('altered')
    with pytest.raises(ValueError, match='trace drift'):
        ob.main(['read', *args, '--start','0'])
    (folder/'piece.sv').write_text('altered')
    with pytest.raises(ValueError, match='packet drift'):
        ob.main(['read', *args, '--start','1','--file','piece.sv'])


def test_source_drift_and_large_spec(tmp_path):
    folder = tmp_path/'src'
    project(folder)
    t = dict(trace(), dependencies=[], inputs=ob.packet(folder), work={})
    text, info = ob.render(folder, t, 'x'*40000)
    assert info['bytes'] <= ob.MAX_BRIEF and 'Consult spec.md' in text
    (folder/'core.v').write_text('changed')
    with pytest.raises(ValueError, match='source changed'):
        ob.render(folder, t, 'spec')
