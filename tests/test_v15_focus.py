import json
import pytest

from tools.v15 import focus
from tools.v15.windows import select, unpack, window
from tools.v14r5.packet import packet


def example(root):
    root.mkdir()
    for name, op in [('a', '|'), ('b', '^')]:
        (root/(name+'.v')).write_text(f'''module {name}(input x,input y,output z);
assign z=x {op} y;
endmodule
''')
    (root/'top.v').write_text('''module core(input x,y,output [1:0] z);
wire u,v;
a left(x,y,u);
b right(x,y,v);
assign z={u,v};
endmodule
''')
    (root/'bench.sv').write_text('''module tb;
wire [1:0] observed;
integer i;
core dut(1'b0, 1'b1,observed);
initial begin
  i=0;
  #1 $display("OBS %0d %b",i,observed);
end
endmodule
''')
    case = dict(top='core',observe='z',expected=[1],files=['a.v','b.v','top.v'])
    (root/'case.json').write_text(json.dumps(case))
    return case, dict(inputs=packet(root), width=2, values=[3], pins=[{'x':0,'y':1}],
                      probes=[{'u':1,'v':1}], dependencies=[], work={'truncated':False})


def test_exact_multi_file_cone(tmp_path):
    root = tmp_path/'packet'
    case, t = example(root)
    text, info = focus.render(root,t,'expected behavior')
    assert info['bits'] == {'z':[1]}
    assert set(info['lines']) == {'a.v','top.v'}
    assert 'First mismatch #0, XOR 2,' in text and 'assign z=x | y;' in text
    assert 'assign z=x ^ y;' not in text
    assert info['bytes'] == len(text.encode()) <= 18000
    assert focus.render(root,t,'expected behavior') == (text,info)
    (root/'a.v').write_text('changed')
    with pytest.raises(ValueError,match='source changed'):
        focus.render(root,t,'spec')


def test_unknown_or_clean_retains_context(tmp_path):
    root = tmp_path/'packet'
    case,t = example(root)
    t['values'] = [1]
    assert focus.narrow(root,case,t) == ({},set(),'clean')
    assert 'No mismatch' in focus.render(root,t,'x'*50000)[0]
    t['values'] = [2]
    (root/'bench.sv').write_text((root/'bench.sv').read_text().replace(
        'core dut(1\'b0, 1\'b1,observed);', "wire [1:0] x; core dut(1'b0,1'b1,x); assign observed={x[0],^x};"))
    t['inputs'] = packet(root)
    assert focus.narrow(root,case,t)[2] == 'partial'
    assert set(focus.render(root,t,'spec')[1]['lines']) == set(case['files'])


def test_witnesses_and_contrast():
    case = {'expected':[0]*8}
    trace = dict(values=[0,0,1,1,3,1,0,4], width=3, pins=[{'x':0}]*8, probes=[{}]*8)
    ids,note = focus.evidence(case,trace)
    assert ids == [1,2,4,7] and 'OR of all XORs 7' in note


def test_sparse_roundtrip_and_projection():
    header = 'index actual expected xor in.i net.u net.w'.replace(' ','\t')
    samples = [f'{i}\t0\t0\t0\t0\tfffffffff\t'+('?' if i%3==2 else '2') for i in range(28)]
    data = '\n'.join([header,*samples])
    indices = [i for i in range(28) if i != 3]
    text = window(data,indices)
    assert text.startswith('# delta')
    assert unpack(text) == [x.split('\t') for x in [header]+[samples[i] for i in indices]]
    assert window(data,[2,5],['net.w']).endswith('5\t0\t0\t0\t?\n')
    with pytest.raises(ValueError,match='bad delta'):
        unpack(text+'29\t0\t0\t0\t6=1\n')


@pytest.mark.parametrize('ids', ([],[0,0],[2,1],[1.0],[-1],[0,1,2],[False]))
def test_invalid_ids(ids):
    with pytest.raises(ValueError):
        select('index\tactual\texpected\txor\n0\t0\t0\t0\n1\t1\t1\t0',ids)


def test_cli_reads_exact_samples(tmp_path, monkeypatch, capsys):
    folder = tmp_path/'packet'
    _,t = example(folder)
    t['dependencies']=[dict(signal='u',target='u',priority=[0,1,0],span=['a.v',2,2])]
    spec = tmp_path/'spec'
    spec.write_text('check the outputs')
    out = tmp_path/'out'
    args = ['--packet',str(folder),'--out',str(out)]
    monkeypatch.setattr(focus.ob,'record',lambda path:t)
    focus.main(['build',*args,'--spec',str(spec)])
    focus.main(['query',*args,'--columns','net.u','--sites','u'])
    got = capsys.readouterr().out
    assert 'net.u' in got and 'net.w' not in got and '2 assign z=x | y;' in got
    with pytest.raises(ValueError,match='unknown probe'):
        focus.main(['query',*args,'--columns','net.unknown'])
    (out/'paths.json').write_text('[]')
    with pytest.raises(ValueError,match='site drift'):
        focus.main(['query',*args,'--sites','u'])
    (out/'trace.tsv').write_text('bad')
    with pytest.raises(ValueError,match='trace drift'):
        focus.main(['query',*args])
