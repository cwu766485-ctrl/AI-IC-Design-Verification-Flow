"""Evaluator-only reconstruction of pinned upstream pairs. No policy or language model."""
import argparse
from pathlib import Path
import random
import subprocess

from tools.v14r2.isolation import save
from tools.v14r2.spectrum import require


CASES = [
    ('pulp-platform/common_cells', '554ebbcdd3d4d55f9d94dbee47f957af93a835a8',
     ['src/delta_counter.sv','src/counter.sv']),
    ('alexforencich/verilog-wishbone','f47ef6245cc7f0c99ed0f86d5fc7f93a2d7a5a0e',
     ['rtl/axis_wb_master.v']),
    ('alexforencich/verilog-uart','db0017a22c57731d69a4a2844bc1e4f3f36abd10',
     ['rtl/uart_rx.v','rtl/uart_tx.v','rtl/uart.v']),
    ('stffrdhrn/sdram-controller','cd6c4c511fae5f5f4df1e234037a40dde9b6b7ab',
     ['rtl/sdram_controller.v']),
    ('YosysHQ/picorv32','7b6aa21f344c0482cb3f88b44bb47230bbf23882',
     ['picorv32.v']),
]
PRIMARY = ('1','2','4')
SPECS = [
    """Generic modulo up/down counter with asynchronous active-low reset, synchronous clear
and parallel load. Load and clear take priority over counting. In sticky mode a wrap in either
direction sets overflow until clear, load, or reset, including during disabled cycles.
Preserve transient mode, control priority, parameterization and latency. Observe {overflow,count}
after each rising edge.""",
    """AXI Stream to Wishbone master. Read packets supply command, byte address and byte length
in big-endian header order. Each accepted Wishbone read fetches an entire bus word even if
only some bytes are returned downstream. Preserve selected byte lanes for writes, address
stepping, framing and response backpressure. Observe {we,select} at acknowledged bus reads.""",
    """AXI-stream UART uses one low start bit, data in least-significant-bit first order, then
one high stop bit, in both directions. Preserve the prescaler, handshakes and error handling.
Checkpoints give {valid, framing_error, received_word, transmitted_word} after a full duplex
exchange, with serial output sampled by the host at bit centers.""",
    """SDRAM controller for a single-beat host interface. On each read or write, issue an
activate with bank and row, then a matching column command using the same bank. Request
automatic precharge at SDRAM address pin A10 on every column command. Unused address pins
must be zero. Preserve initialization, mode, refresh, row mapping, and timing. Checkpoints
show {RAS_n,CAS_n,WE_n,bank,address} for activate and column phases.""",
    """RISC-V PCPI divide/remainder coprocessor. Synchronous active-low reset cancels
outstanding requests. Wait, ready and writeback must be inactive immediately after the
reset edge, even during a divide. Preserve ordinary request recognition and completion,
including signed and unsigned operations. Observe {wait,ready,writeback} after each edge.""",
]
HEADER='module tb; integer i=0; reg clk=0; always #5 clk=~clk;\n'
TAIL='\n$finish(0); end\ninitial #2000000 $fatal(1,"timeout"); endmodule\n'
OBS='$display("OBS %0d %b",i,obs); i=i+1;'


def counter(extra,rng):
    width=7 if extra else 4
    mask=(1<<width)-1
    source=HEADER+f"""
localparam W={width};
reg r=0,clear=0,load=0,down=0,en=0; reg [W-1:0] data=0;
wire [W-1:0] q; wire ov; wire [W:0] obs={{ov,q}};
counter #(.WIDTH(W),.STICKY_OVERFLOW(1)) dut(.clk_i(clk),.rst_ni(r),.clear_i(clear),
.load_i(load),.down_i(down),.en_i(en),.d_i(data),.q_o(q),.overflow_o(ov));
task step(input [3:0] ctrl,input [W-1:0] val); begin
  {{clear,load,down,en}}=ctrl; data=val; @(negedge clk); {OBS}
end endtask
initial begin repeat(3) @(negedge clk); r=1;
"""
    expected=[]
    q=ov=0
    for k in range(12 if extra else 6):
        down=(k+extra)%2
        for ctrl,val in [(4,0 if down else mask),(1+2*down,0),(0,0),(1+2*down,0),
                         (rng.choice([0,1,3]),0),(8,0),(4,rng.randrange(mask+1)),(3,0)]:
            if ctrl&8:
                q=ov=0
            elif ctrl&4:
                q,ov=val,0
            elif ctrl&1:
                q+=-1 if ctrl&2 else 1
                ov|=int(q<0 or q>mask)
                q&=mask
            expected.append((ov<<width)|q)
            source+=f"step({ctrl},{val});\n"
    return 'counter',['overflow_o','q_o'],source+TAIL,expected


def wishbone(extra,rng):
    lanes=8 if extra else 4
    source=HEADER+f"""
localparam LANES={lanes};
reg rst=1,v=0,last=0,ack=0; reg [7:0] b=0;
wire ready,cyc,stb,we; wire [LANES-1:0] sel; wire [LANES:0] obs={{we,sel}};
axis_wb_master #(.WB_DATA_WIDTH(LANES*8),.WB_ADDR_WIDTH(16),.COUNT_SIZE(8)) dut(
.clk(clk),.rst(rst),.input_axis_tdata(b),.input_axis_tkeep(1'b1),.input_axis_tvalid(v),
.input_axis_tready(ready),.input_axis_tlast(last),.input_axis_tuser(1'b0),
.output_axis_tready(1'b1),.wb_dat_i({{LANES{{8'h7a}}}}),.wb_we_o(we),.wb_sel_o(sel),
.wb_cyc_o(cyc),.wb_stb_o(stb),.wb_ack_i(ack),.wb_err_i(1'b0));
task put(input [7:0] value,input eos); begin
  v=1; b=value; last=eos; @(posedge clk); while(!ready) @(posedge clk);
  @(negedge clk); v=0; last=0;
end endtask
task fetch(input [15:0] a,input [7:0] n,input integer delay); integer k; begin
  put(8'ha1,0); put(a[15:8],0); put(a[7:0],0); put(n,1);
  for(k=0;k<n/LANES;k=k+1) begin
    while(!(cyc && stb)) @(negedge clk);
    repeat(delay) @(negedge clk); ack=1; #1; {OBS}
    @(negedge clk); ack=0;
  end
  repeat(12) @(negedge clk);
end endtask
initial begin repeat(3) @(negedge clk); rst=0;
"""
    expected=[]
    for k in range(14 if extra else 8):
        words=1+k%4
        source+=f"fetch({rng.randrange(800)*lanes},{words*lanes},{rng.randrange(5)});\n"
        expected.extend([(1<<lanes)-1]*words)
    return 'axis_wb_master',['wb_sel_o','wb_we_o'],source+TAIL,expected


def uart(extra,rng):
    width=7 if extra else 8
    source=HEADER+f"""
localparam W={width}, T={16 if extra else 8};
reg rst=1,rx=1,v=0,accept=0; reg [W-1:0] word=0,seen=0;
wire [W-1:0] received; wire ready,tx,good,frame;
wire [2*W+1:0] obs={{good,frame,received,seen}};
uart #(.DATA_WIDTH(W)) dut(.clk(clk),.rst(rst),.input_axi_tdata(word),
.input_axi_tvalid(v),.input_axi_tready(ready),.output_axi_tdata(received),
.output_axi_tvalid(good),.output_axi_tready(accept),.rxd(rx),.txd(tx),
.rx_frame_error(frame),.prescale(T/8));
task exchange(input [W-1:0] a,input [W-1:0] b);integer k; begin
  while(!ready) @(negedge clk); rx=0; word=a; v=1;
  @(negedge clk); v=0; repeat(T-1) @(negedge clk);
  for(k=0;k<W;k=k+1) begin
    rx=b[k]; repeat(T/2) @(negedge clk); seen[k]=tx; repeat(T/2) @(negedge clk);
  end
  rx=1; repeat(T) @(negedge clk); {OBS}
  accept=1; repeat(4) @(negedge clk); accept=0;
end endtask
initial begin repeat(3) @(negedge clk); rst=0;
"""
    expected=[]
    for _ in range(48 if extra else 24):
        a,b=rng.getrandbits(width),rng.getrandbits(width)
        source+=f"exchange({a},{b});\n"
        expected.append((2<<(2*width))+(b<<width)+a)
    return 'uart',['txd','output_axi_tdata','output_axi_tvalid','rx_frame_error'],source+TAIL,expected


def sdram(extra,rng):
    col=8 if extra else 9
    source=HEADER+f"""
localparam C={col};
reg r=0,wr=0,rd=0; reg [14+C:0] a=0;
wire [12:0] addr; wire [1:0] bank; wire ras,cas,we,cs;
wire [17:0] obs={{ras,cas,we,bank,addr}};
sdram_controller #(.COL_WIDTH(C)) dut(.clk(clk),.rst_n(r),.wr_addr(a),.rd_addr(a),
.wr_data(16'h7bac),.wr_enable(wr),.rd_enable(rd),.addr(addr),.bank_addr(bank),
.ras_n(ras),.cas_n(cas),.we_n(we),.cs_n(cs));
task cycle(input [14+C:0] address,input write); begin
  a=address; wr=write; rd=!write; @(negedge clk); {OBS}
  wr=0; rd=0; repeat(3) @(negedge clk); {OBS}
  repeat(8) @(negedge clk);
end endtask
initial begin repeat(4) @(negedge clk); r=1; repeat(54) @(negedge clk);
"""
    expected=[]
    for k in range(32 if extra else 16):
        bank,row,column=rng.randrange(4),rng.randrange(8192),rng.getrandbits(col)
        wr=k%2
        source+=f"cycle({((bank<<13|row)<<col)|column},{wr});\n"
        expected.extend([(3<<15)|(bank<<13)|row,((5-wr)<<15)|(bank<<13)|1024|column])
    return 'sdram_controller',['addr','bank_addr','ras_n','cas_n','we_n'],source+TAIL,expected


def divide(extra,rng):
    source=HEADER+f"""
reg r=0,v=0; reg [31:0] insn=0,left=0,right=1; wire pending,ready,wr;
wire [2:0] obs={{pending,ready,wr}};
picorv32_pcpi_div dut(.clk(clk),.resetn(r),.pcpi_valid(v),.pcpi_insn(insn),
.pcpi_rs1(left),.pcpi_rs2(right),.pcpi_wait(pending),.pcpi_ready(ready),.pcpi_wr(wr));
task step;begin @(negedge clk); {OBS} end endtask
task run(input [31:0] code,input [31:0] a,input [31:0] b,input integer cycles); begin
  r=1; v=1; insn=code; left=a; right=b; repeat(cycles) step;
  r=0; v=0; step; step; r=1; step;
end endtask
initial begin repeat(3) @(negedge clk);
"""
    expected=[]
    for k in range(14 if extra else 8):
        n=rng.randrange(5,24) if extra else rng.randrange(2,5)
        code=0x02000033|((4+k%4)<<12)
        source+=f"run(32'h{code:x},32'h{rng.getrandbits(32):x},32'h{rng.randrange(1,256):x},{n});\n"
        expected.extend([0]+[4]*(n-1)+[0,0,0])
    return 'picorv32_pcpi_div',['pcpi_wait','pcpi_ready','pcpi_wr'],source+TAIL,expected


def stimuli(i,extra):
    rng=random.Random(161000+i+100*int(extra))
    return (counter,wishbone,uart,sdram,divide)[i-1](extra,rng)


def generate(repos,out):
    out.mkdir(parents=True,mode=0o700)
    projects={}
    for i,(repo,fix,paths) in enumerate(CASES,1):
        def git(*args):
            return subprocess.check_output(['git','--no-replace-objects','-C',str(repos/repo),*args])
        require(git('rev-parse',fix).decode().strip()==fix,'revision drift')
        parent=git('rev-parse',fix+'^1').decode().strip()
        root=out/str(i)
        for flag,revision,where in [(False,parent,'public'),(True,fix,'private/rtl')]:
            folder=root/where
            folder.mkdir(mode=0o700,parents=True)
            for p in paths:
                (folder/Path(p).name).write_bytes(git('show',revision+':'+p))
            top,outputs,bench,expected=stimuli(i,flag)
            side=root/('private' if flag else 'public')
            (side/'bench.sv').write_text(bench)
            save(side/'case.json',dict(files=[Path(p).name for p in paths],top=top,
                                       outputs=outputs,observe=outputs[0],expected=expected))
        (root/'spec.md').write_text(SPECS[i-1])
        projects[str(i)]=dict(repo=repo,fix=fix,parent=parent,paths=paths)
    (out/'export').mkdir()
    save(out/'export/projects.json',projects)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repos',type=Path)
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    generate(args.repos,args.out)
