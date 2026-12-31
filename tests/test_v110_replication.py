"""Replication checks are synthetic and never included in empirical scores."""
import pytest

from tests.test_v110_invariants import synthetic_search
from tools.v110.replica import search, updates
from tools.v19 import search as frozen
from tools.v110.recount import DOC, read, recount, validate_row


def test_expanded_attempts_are_local_and_preserve_the_baseline(monkeypatch,synthetic_search):
    from tools.v110 import search as old
    folder,trace,simulated=synthetic_search
    for fn in ('packet','read','links','portfolios','expansions','alternate','Estimates','trial'):
        monkeypatch.setattr(search,fn,getattr(old,fn))
    monkeypatch.setattr(search.align,'proposals',lambda *_:[])
    monkeypatch.setattr(updates,'channels',lambda *_:dict.fromkeys(
        ['predicates','redundant','retire','parameters','boundary','progress'],[]))
    result=search.run(folder,trace,compare=True)
    d=result['decisions']
    assert result['simulations']==len(simulated)+1
    assert d['legacy24']==frozen.run(folder,trace)['decisions']['blocks']
    for arm in ('legacy','rebuild'):
        a=d[arm+'24']['attempts']
        b=d[arm+'192']['attempts']
        assert a==b[:24] and len(set(b))==len(b)==192
    assert d['rebuild192']==search.run(folder,trace)['decisions']['rebuild192']
    assert d['rebuild192']['selected'] and not d['legacy192']['selected']


def test_recount_and_tamper():
    data,ledger=recount()
    assert data==read(DOC/'offline/summary.json')
    assert ledger==(DOC/'offline/cases.csv').read_text()
    row=next(r for r in read(DOC/'offline/a.json')['rows'].values() if 'arms' in r)
    row['arms']['temporal']['passed']=True
    with pytest.raises(ValueError):
        validate_row(row)


@pytest.mark.parametrize('names',[('v','x','encoding'),('t_074','a19','m35')])
def test_encoding_binds_actual_storage_and_defaults(tmp_path,names):
    v,x,encoding=names
    (tmp_path/'unit.sv').write_text(f"""module unit(input c, input a, output reg {v});
localparam {encoding}=2'd1;
reg [1:0] {x};
always @(posedge c) begin
 {v} <= 0;
 if (a) begin
   {x} <= {encoding};
   {v} <= 1;
 end
 if ({encoding}) {v} <= 0;
end
endmodule
""")
    (tmp_path/'bench.sv').write_text('module tb; reg c,a;wire y; unit dut(c,a,y); endmodule')
    case=dict(files=['unit.sv'],top='unit')
    groups=updates.channels(tmp_path,case)
    assert len(groups['predicates'])==1
    assert f'{x} == {encoding}' in groups['predicates'][0]['edits'][0]['after']
    assert groups['redundant'] and not groups['parameters']


def test_no_clocked_channel_on_continuous_assign(tmp_path):
    (tmp_path/'unit.sv').write_text('module unit(input a,b,output y);assign y=a||b;endmodule')
    (tmp_path/'bench.sv').write_text('module tb; reg c,a;wire y;unit dut(c,a,y);endmodule')
    assert not any(updates.channels(tmp_path,dict(files=['unit.sv'],top='unit')).values())


def test_procedure_local_variable_is_not_a_module_capture(tmp_path):
    from tools.v110.capture import _local
    from tools.v110.state import occurrences
    from pyslang import ast
    (tmp_path/'unit.sv').write_text('''module unit(input c,a, output reg y);
    always @(posedge c) begin
        reg t;
        t = a;
        y <= t;
    end
    endmodule''')
    (tmp_path/'bench.sv').write_text('module tb;reg c,a;wire y;unit dut(c,a,y);endmodule')
    driver,comp,dut=updates.bind(tmp_path,dict(files=['unit.sv'],top='unit'))
    inner=next(x for x in occurrences(dut.body,ast.VariableSymbol) if x.name=='t')
    assert _local(dut.body,inner) is False


def test_public_budgets_do_not_leak_trials(tmp_path):
    from tests.test_v110_state import pattern
    from tools.v110.replica.observer import record
    from tools.v110.replica.__main__ import main

    path,case=pattern(tmp_path/'public')
    output=tmp_path/'reply'
    main(['--packet',str(path),'--out',str(output)])
    report=read(output/'search.json')
    assert set(report['decisions'])=={'rebuild24'}
    assert len(report['results'])<=24
    assert report['decisions']['rebuild24']==search.run(path,record(path))['decisions']['rebuild24']
    with pytest.raises(ValueError):
        main(['--packet',str(path),'--out',str(path/'inside')])
