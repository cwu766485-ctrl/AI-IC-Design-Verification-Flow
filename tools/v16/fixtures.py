"""Trusted evaluator only. Reconstruct six fixed historical defects from local public Git mirrors."""
import argparse
from pathlib import Path
import random
import subprocess

from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import require
from tools.v16 import multiply, fabric

CASES = [
    ('Wren6991/Hazard3', 'c15bffd3e5e80d7b6eb1f98a735f63c8a68da149',
     ['hdl/debug/cdc/hazard3_sync_1bit.v', 'hdl/debug/cdc/hazard3_apb_async_bridge.v']),
    ('olofk/serv', 'b10a87149963090e365e349d8ffa7a7af3fa2d56', ['rtl/serv_immdec.v']),
    ('ZipCPU/wb2axip', '4414539e93a591b7b6fc90a68873d8aaaf3a16b9',
     ['rtl/skidbuffer.v', 'rtl/sfifo.v', 'rtl/axilupsz.v']),
    ('pulp-platform/apb_timer', '03eba2e6965f5363df12621882bc70498c551a73', ['src/timer.sv']),
    ('dawsonjon/fpu', '5f0e0fbcf16af9357efe533a63153157fab00f1d', ['double_multiplier/double_multiplier.v']),
    ('alexforencich/verilog-axi', 'b0cda50abaaa1786dc6685f6b9bca59eecadf4ca',
     ['rtl/priority_encoder.v', 'rtl/arbiter.v', 'rtl/axil_interconnect.v']),
]
SPECS = [
    """Bridge single APB operations between asynchronous clocks. Respect APB setup and access phases.
Each source transaction must complete exactly once downstream, even while the initiator holds
select high through the final access edge. Preserve the existing return data path, synchronized
request/acknowledge protocol and timing. Checkpoints count completed destination transfers since
reset after allowing an idle interval for synchronization. No free-running or speculative transfers.""",
    """RV32 bit-serial immediate decoder. The instruction payload is captured on the fetch writeback
edge. Decode controls refer to the instruction being executed and are not valid for an incoming
instruction until after its capture. At the final serial bit, ordinary signed immediates use
the instruction MSB. CSR immediates are zero extended. Preserve both register-sharing options,
shift controls, other bit positions and register address outputs. Each sample is the final bit.""",
    """AXI-Lite write width converter. Narrow aligned writes map to the corresponding byte lanes
of the wide bus. Preserve byte order, each source lane's enable, independent handshakes,
response ordering, read logic and low-power options. Checkpoints give the entire downstream
write strobe vector on the wide write beat. Arbitrary byte masks, including zero, are legal.""",
    """APB timer. Control bit zero enables counting. Bits 5:3 encode a divider minus one.
Starting from phase zero, advance phase every clock modulo the programmed divider.
A timer tick occurs at terminal phase. Overflow and nonzero compare match produce a one-cycle
interrupt only at a tick, resetting the timer count. Preserve bus priority, register map,
async reset and normal divide-by-one operation. Each sample is {compare_irq,overflow_irq}
after a rising edge. Programming uses offsets 0,4,8 for count,control,compare.""",
    multiply.spec, fabric.spec,
]


def stimuli(n, extra):
    rng = random.Random(16090 + n + 1000*extra)
    count = 48 if extra else 24
    if n in (5, 6):
        design = (multiply, fabric)[n-5]
        source, expected = design.sample('private' if extra else 'public')
        return design.top, design.outputs, source, expected
    header = 'module tb; integer i;\n'
    tail = '\n$finish(0); end\ninitial #1000000 $fatal(1,"timeout"); endmodule\n'
    if n == 1:
        source = header + """
reg s=0,d=0,r=0,sel=0,en=0,wr=0; reg [7:0] addr=0;
wire ready,ps,pe; reg [15:0] obs=0;
always #5 s=~s;
always #PERIOD d=~d;
hazard3_apb_async_bridge dut(.clk_src(s),.clk_dst(d),.rst_n_src(r),.rst_n_dst(r),
.src_psel(sel),.src_penable(en),.src_pwrite(wr),.src_paddr(addr),.src_pwdata({4{addr}}),
.src_pready(ready),.dst_psel(ps),.dst_penable(pe),.dst_prdata(32'h1450),
.dst_pready(1'b1),.dst_pslverr(1'b0));
always @(posedge d) if (ps && pe) obs <= obs+1;
initial begin
repeat(6) @(negedge s); r=1;
for(i=0;i<COUNT;i=i+1) begin
  repeat(3) @(negedge s); sel=1; en=0; addr=i*17; wr=i%2;
  @(negedge s); en=1;
  @(posedge s); while(!ready) @(posedge s);
  @(negedge s); sel=0; en=0;
  repeat(32) @(negedge s);
  $display("OBS %0d %b",i,obs);
end
""".replace('PERIOD', '7' if extra else '3').replace('COUNT', str(count))
        return 'hazard3_apb_async_bridge', ['dst_psel','dst_penable','src_pready'], source+tail, list(range(1,count+1))
    if n == 2:
        source = header + """
reg clk=0,load=0,csr=0; reg [31:7] rd; wire obs;
always #5 clk=~clk;
serv_immdec #(.SHARED_RFADDR_IMM_REGS(SHARE)) dut(.i_clk(clk),.i_cnt_en(1'b0),
.i_cnt_done(1'b1),.i_immdec_en(4'b0),.i_csr_imm_en(csr),.i_ctrl(4'b0),
.i_wb_en(load),.i_wb_rdt(rd),.o_imm(obs));
initial begin i=0;
""".replace('(SHARE)','('+str(int(not extra))+')')
        expected = []
        for _ in range(4*count):
            data, prev, current = rng.getrandbits(25), rng.getrandbits(1), rng.getrandbits(1)
            expected.append((data>>24) & (1-current))
            source += f"@(negedge clk); load=1; rd=25'h{data:x}; csr={prev}; @(negedge clk); load=0; csr={current}; #1; "+'$display("OBS %0d %b",i,obs); i=i+1;\n'
        return 'serv_immdec', ['o_imm'], source+tail, expected
    if n == 3:
        wide = 128 if extra else 64
        source = header + """
reg clk=0,rstn=0,valid=0,resp=0; reg [31:0] addr=0; reg [3:0] mask=0;
wire [SIZE-1:0] obs; wire awready,wready,v;
always #5 clk=~clk;
axilupsz #(.C_M_AXIL_DATA_WIDTH(WIDTH)) dut(
.S_AXI_ACLK(clk),.S_AXI_ARESETN(rstn),.S_AXIL_AWVALID(valid),.S_AXIL_AWREADY(awready),
.S_AXIL_AWADDR(addr),.S_AXIL_AWPROT(3'b0),.S_AXIL_WVALID(valid),.S_AXIL_WREADY(wready),
.S_AXIL_WDATA(32'h18273645),.S_AXIL_WSTRB(mask),.S_AXIL_BREADY(1'b1),.S_AXIL_ARVALID(1'b0),
.S_AXIL_ARADDR(32'b0),.S_AXIL_ARPROT(3'b0),.S_AXIL_RREADY(1'b1),.M_AXIL_AWREADY(1'b1),
.M_AXIL_WREADY(1'b1),.M_AXIL_WSTRB(obs),.M_AXIL_WVALID(v),.M_AXIL_BVALID(resp),
.M_AXIL_BRESP(2'b0),.M_AXIL_ARREADY(1'b1),.M_AXIL_RVALID(1'b0),.M_AXIL_RDATA(WIDTH'b0),
.M_AXIL_RRESP(2'b0));
initial begin i=0; repeat(4) @(negedge clk); rstn=1;
""".replace('SIZE',str(wide//8)).replace('WIDTH)',str(wide)+')').replace("WIDTH'b",str(wide)+"'b")
        expected=[]
        for _ in range(3*count):
            addr, mask = rng.randrange(2**16)*4, rng.randrange(16)
            expected.append(mask << (addr%(wide//8)))
            source += f"@(negedge clk); addr={addr}; mask={mask}; valid=1;"+"""
#1; if(!awready || !wready) $fatal;
@(negedge clk); valid=0; while(!v) @(negedge clk);
$display("OBS %0d %b",i,obs); i=i+1;
@(negedge clk); resp=1; @(negedge clk); resp=0; repeat(3) @(negedge clk);
"""
        return 'axilupsz',['M_AXIL_WSTRB','M_AXIL_WVALID'],source+tail,expected
    source=header+"""
reg clk=0,rstn=0,sel=0,en=0; reg [11:0] addr; reg [31:0] data;
always #5 clk=~clk; wire [1:0] obs;
timer dut(.HCLK(clk),.HRESETn(rstn),.PADDR(addr),.PWDATA(data),.PWRITE(1'b1),
.PSEL(sel),.PENABLE(en),.irq_o(obs));
task put(input [11:0] a,input [31:0] b);
begin sel=1;en=0;addr=a;data=b;@(negedge clk);en=1;@(negedge clk);sel=0;en=0;end
endtask
initial begin i=0;
"""
    expected=[]
    for div in ([1,3,5,7] if extra else [0,2,4,6]):
        match = 5 if extra else 3
        start = 0xffff_fffe if div >= 4 else 0
        source+=f"""rstn=0;repeat(3) @(negedge clk);rstn=1;
put(8,{match}); put(4,{div*8+1}); put(0,{start});
repeat(64) begin #1; $display("OBS %0d %b",i,obs); i=i+1; @(negedge clk); end
"""
        phase = 2%(div+1)
        value = start
        for _ in range(64):
            tick = phase==div
            irq = (int(value==match)*2 + int(value==0xffff_ffff)) if tick else 0
            expected.append(irq)
            value = 0 if irq else value+int(tick)
            phase=(phase+1)%(div+1)
    return 'timer',['irq_o'], source+tail,expected


def generate(repos, out):
    protocol = read(Path(__file__).resolve().parents[2]/'docs/v1.6/protocol.json')
    out.mkdir(mode=0o700, parents=True)
    projects = {}
    for n,(repo,fix,paths) in enumerate(CASES,1):
        require((repo+'@'+fix[:7]) == protocol['independent_faults'][n-1], 'changed cohort')
        def git(*args):
            return subprocess.check_output(['git','--no-replace-objects','-C',str(repos/repo),*args])
        parent=git('rev-parse',fix+'^1').decode().strip()
        require(git('rev-parse',fix).decode().strip()==fix, 'upstream pin')
        root=out/str(n)
        for where,sha in (('public',parent), ('private/rtl',fix)):
            folder=root/where
            folder.mkdir(mode=0o700,parents=True)
            for path in paths:
                raw=git('show',sha+':'+path)
                if n==4:  # Equivalent packed-array all-zero reset in Icarus 12.
                    require(raw.count(b"'{default: 32'b0}")==1,'packed reset drift')
                    raw=raw.replace(b"'{default: 32'b0}", b"'0")
                (folder/Path(path).name).write_bytes(raw)
        for group in ('public','private'):
            top,outputs,bench,expected=stimuli(n,group=='private')
            save(root/group/'case.json',dict(files=[Path(p).name for p in paths],top=top,
                                           outputs=outputs,observe=outputs[0],expected=expected))
            (root/group/'bench.sv').write_text(bench)
        (root/'spec.md').write_text(SPECS[n-1])
        projects[str(n)]=dict(repo=repo,parent=parent,fix=fix,paths=paths)
    (out/'export').mkdir()
    save(out/'export/projects.json',projects)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repos',type=Path)
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    generate(args.repos,args.out)
