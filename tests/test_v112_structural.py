import json

from tools.v110.replica.observer import record
from tools.v112.structural import proposals
from tools.v112.replica import run
from tools.v112.search import run as original
from tools.v161.check import check_answer
from tools.v19.source import identity


def fixture(path, ticks):
    path.mkdir()
    (path/'design.sv').write_text("""module timer #(parameter LIMIT=10)
    (input clk,clr,output reg pulse);
reg [2:0] count;
always @(posedge clk) begin
    if (clr) begin count <= 0; pulse <= 0; end
    else if (count == LIMIT) begin
        count <= 0;
        pulse <= 1;
    end else begin
        count <= count + 1;
        pulse <= 0;
    end
end
endmodule
""")
    (path/'bench.sv').write_text("""module tb;
reg clk=0,clr=1;
wire pulse;
integer i;
timer dut(clk,clr,pulse);
initial begin
for (i=0;i<%d;i=i+1) begin
#1; clk=1; #1; clk=0; #1;
$display("OBS %%0d %%b",i,pulse);
clr=0;
end
end
endmodule
"""%ticks)
    case=dict(top='timer',files=['design.sv'],observe='pulse',outputs=['pulse'],
              expected=[int(i>0 and i%11==0) for i in range(ticks)])
    (path/'case.json').write_text(json.dumps(case))
    return case


def test_unobservable_counter_capacity(tmp_path):
    folder=tmp_path/'public'
    case=fixture(folder,40)
    fixture(tmp_path/'extra',79)
    trace=record(folder)
    rows=proposals(folder,case,trace)
    assert len(rows)==len({identity(r['edits']) for r in rows})<=160
    row,=[r for r in rows if r['kind']=='structural-capacity']
    assert 'LIMIT' in row['edits'][0]['after']
    assert check_answer(folder,dict(root_cause='undersized counter',edits=row['edits']),
                        tmp_path/'extra')['status']=='VERIFIED'


def test_replication_reuses_both_controls(tmp_path):
    folder=tmp_path/'public'
    fixture(folder,40)
    trace=record(folder)
    one=original(folder,trace,cap=24,compare=True)
    two=run(folder,trace,cap=24,compare=True)
    assert two['decisions']['A24']==one['decisions']['A24']
    assert two['decisions']['B24']==one['decisions']['D24']
    assert two['channels']['structural']
    assert any(v.startswith('structural-') for v in two['decisions']['D24']['kinds'].values())


def test_sibling_writes_expose_priority_without_probes(tmp_path):
    folder=tmp_path/'public'
    case=fixture(folder,40)
    (folder/'design.sv').write_text("""module timer(input clk,clr,output reg pulse);
always @(posedge clk) begin
    if (clr) pulse <= 0;
    if (pulse) pulse <= 1;
end
endmodule
""")
    proposals_only=proposals(folder,case,dict(values=[1]))
    priority,=[r for r in proposals_only if r['kind']=='structural-priority']
    assert priority['edits'][0]['after']=='else if (pulse) pulse <= 1;'


def test_port_sizing_is_not_changed(tmp_path):
    folder=tmp_path/'public'
    case=fixture(folder,40)
    p=folder/'design.sv'
    p.write_text(p.read_text().replace('pulse);\nreg [2:0] count;', 'pulse,output reg [2:0] count);'))
    bench=folder/'bench.sv'
    bench.write_text(bench.read_text().replace('timer dut(clk,clr,pulse);','timer dut(clk,clr,pulse,);'))
    assert not any(row['kind']=='structural-capacity' for row in proposals(folder,case,dict(values=[1])))


def test_nested_arithmetic_is_not_a_direct_counter(tmp_path):
    folder = tmp_path / 'public'
    case = fixture(folder, 40)
    src = folder / 'design.sv'
    src.write_text(src.read_text().replace('count + 1', "(count ^ 3'b001) + 1"))
    rows = proposals(folder, case, dict(values=[1]))
    assert not any(row['kind'] == 'structural-capacity' for row in rows)
