"""Evaluator-only third stimuli. Never read model outputs, trial folders or policy results.

Retrospective sensitivity checks on three existing designs, not new independent
samples or a replacement for the registered verdict. Expectations follow modular
arithmetic, bus transfers and SDRAM addressing. These checks do not cover all
counter sequences, AXI response payloads, Wishbone errors, refresh or memory data.
No elapsed time in these cycle-level simulations is a hardware timing guarantee.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess

from tools.v14r2.isolation import digest, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import measure, identity
from tools.v161.fresh import CASES, HEADER, TAIL, OBS


def counter():
    bench = HEADER + """
reg rst=0,clear=0,load=0,en=0,down=0;
reg [2:0] value=0,jump=0;
wire [2:0] a,b,c; wire oa,ob,oc;
wire [11:0] obs={oa,a,ob,b,oc,c};
counter #(.WIDTH(3),.STICKY_OVERFLOW(1)) dut(clk,rst,clear,en,load,down,value,a,oa);
counter #(.WIDTH(3),.STICKY_OVERFLOW(0)) plain(clk,rst,clear,en,load,down,value,b,ob);
delta_counter #(.WIDTH(3),.STICKY_OVERFLOW(1)) delta(clk,rst,clear,en,load,down,jump,value,c,oc);
task step(input [3:0] op,input [2:0] v,input [2:0] d); begin
  {clear,load,down,en}=op; value=v; jump=d; @(negedge clk);
  """ + OBS + """
end endtask
task pulse; begin
  #1; rst=0; #1;
  """ + OBS + """
  #1; rst=1;
end endtask
initial begin repeat(4) @(negedge clk); rst=1;
"""
    # Use modular arithmetic for the transient counter's full carry + count register.
    q = flag = delta = sticky = 0
    expected = []
    for start in range(8):
        for step in range(8):
            for down in range(2):
                move = 1 | (down << 1)
                for op in [4 | move, move, 0, 2, move ^ 2, move, 15]:
                    bench += f'step({op},{start},{step});\n'
                    if op & 8:
                        q = flag = delta = sticky = 0
                    elif op & 4:
                        q = delta = start
                        flag = sticky = 0
                    elif op & 1:
                        sign = -1 if op & 2 else 1
                        flag |= int(not 0 <= (q & 7) + sign < 8)
                        q = (q + sign) & 15
                        delta += step * sign
                        sticky |= int(not 0 <= delta < 8)
                        delta &= 7
                    expected.append((flag << 11) | ((q & 7) << 8) | (q << 4) | (sticky << 3) | delta)
                # Pulse reset fully between active edges, after an underflow.
                bench += 'step(3,0,7); pulse;\n'
                expected.extend([0xff9, 0])
                q = flag = delta = sticky = 0
    return 'counter', ['overflow_o','q_o'], bench + TAIL, expected, 12


def wishbone():
    bench = HEADER + """
reg rst=1, v=0, last=0, ack=0; reg [7:0] b=0;
integer tick=0; always @(posedge clk) tick<=tick+1;
wire accept=(tick%9>=4);
wire ready,cyc,stb,we; wire [1:0] sel; wire [23:0] adr; wire [15:0] dat;
wire [15:0] enabled={{8{we && sel[1]}},{8{we && sel[0]}}};
wire [44:0] obs={cyc,stb,we,sel,adr,dat&enabled};
axis_wb_master #(.WB_DATA_WIDTH(16),.WB_ADDR_WIDTH(24),.COUNT_SIZE(16)) dut(
.clk(clk),.rst(rst),.input_axis_tdata(b),.input_axis_tkeep(1'b1),.input_axis_tvalid(v),
.input_axis_tready(ready),.input_axis_tlast(last),.input_axis_tuser(1'b0),
.output_axis_tready(accept),.wb_dat_i(16'h5ac3),.wb_we_o(we),.wb_sel_o(sel),
.wb_adr_o(adr),.wb_dat_o(dat),.wb_cyc_o(cyc),.wb_stb_o(stb),.wb_ack_i(ack),.wb_err_i(1'b0));
task put(input [7:0] byte_in,input eos); begin
  v=1; b=byte_in; last=eos; @(posedge clk); while(!ready) @(posedge clk);
  @(negedge clk); v=0; last=0;
end endtask
task send(input [23:0] a,input [15:0] n,input wr,input integer delay);
integer k,j,t;
begin
  put(wr ? 8'ha2 : 8'ha1,0); put(a[23:16],0); put(a[15:8],0); put(a[7:0],0);
  put(n[15:8],0); put(n[7:0],!wr);
  fork
    begin
      if(wr) for(j=0;j<n;j=j+1) put(j*37+21,j==n-1);
    end
    begin
      for(k=0;k<(a[0]+n+1)/2;k=k+1) begin
        while(!(cyc && stb)) @(negedge clk);
        for(t=0;t<=delay;t=t+1) begin
          ack=(t==delay); #1;
          """ + OBS + """
          @(negedge clk);
        end
        ack=0;
      end
    end
  join
  repeat(24) @(negedge clk);
end endtask
initial begin repeat(5) @(negedge clk); rst=0;
"""
    expected = []
    for k, (address, length) in enumerate([(1, 1), (0, 1), (0xa5ff, 2), (0x10fffe, 5),
                                             (0xfffff9, 7), (0x400020, 16), (0x800101, 21)]):
        for wr in (0, 1):
            wait = [0, 1, 12, 7][(k+wr) % 4]
            bench += f'send({address},{length},{wr},{wait});\n'
            for base in range(address & ~1, address+length, 2):
                sel, data = 0, 0
                for lane in (0, 1):
                    pos = base+lane-address
                    if not wr or 0 <= pos < length:
                        sel |= 1 << lane
                        if wr:
                            data |= ((pos*37+21) & 255) << (lane*8)
                expected.extend([((24 | (wr << 2) | sel) << 40) | (base << 16) | data] * (wait+1))
    return 'axis_wb_master', ['wb_sel_o','wb_we_o','wb_adr_o','wb_dat_o','wb_cyc_o','wb_stb_o'], bench+TAIL, expected, 45


def sdram():
    bench = HEADER + """
reg rst=0,wr=0,rd=0; reg [20:0] x; reg [22:0] y;
wire [11:0] a; wire [10:0] b;
wire [1:0] ba,bb; wire ra,ca,wa,sa,rb,cb,wb,sb;
wire [34:0] obs={sa,ra,ca,wa,ba,a,sb,rb,cb,wb,bb,b};
sdram_controller #(.ROW_WIDTH(12),.COL_WIDTH(7),.CLK_FREQUENCY(200)) dut(
.clk(clk),.rst_n(rst),.wr_addr(wr ? x : ~x),.rd_addr(rd ? x : ~x),
.wr_data(16'h965a),.wr_enable(wr),.rd_enable(rd),.addr(a),.bank_addr(ba),
.ras_n(ra),.cas_n(ca),.we_n(wa),.cs_n(sa));
sdram_controller #(.ROW_WIDTH(11),.COL_WIDTH(10),.CLK_FREQUENCY(200)) wide(
.clk(clk),.rst_n(rst),.wr_addr(wr ? y : ~y),.rd_addr(rd ? y : ~y),
.wr_data(16'h5a69),.wr_enable(wr),.rd_enable(rd),.addr(b),.bank_addr(bb),
.ras_n(rb),.cas_n(cb),.we_n(wb),.cs_n(sb));
task cycle(input [20:0] p,input [22:0] q,input write,input integer idle); begin
  x=p; y=q; wr=write; rd=!write; @(negedge clk);
  """ + OBS + """
  wr=0; rd=0; x=0; y=0; repeat(3) @(negedge clk);
  """ + OBS + """
  repeat(idle) @(negedge clk);
end endtask
initial begin repeat(6) @(negedge clk); rst=1; repeat(65) @(negedge clk);
"""
    expected = []
    for bank in range(4):
        for r, c in [(0,0), (4095,1023), (2048,512), (1365,341), (2730,682)]:
            for wr in (0, 1):
                p = (bank << 19) | (r << 7) | (c & 127)
                q = ((3-bank) << 21) | ((r & 2047) << 10) | c
                bench += f'cycle({p},{q},{wr},{7+(bank+wr+c)%5});\n'
                for cmd, x, y in [(3,r,r & 2047), (5-wr,1024 | (c & 127),1024 | c)]:
                    left = (cmd << 14) | (bank << 12) | x
                    right = (cmd << 13) | ((3-bank) << 11) | y
                    expected.append((left << 17) | right)
    return 'sdram_controller', ['addr','bank_addr','ras_n','cas_n','we_n','cs_n'], bench+TAIL, expected, 35


GENERATORS = {'1':counter, '2':wishbone, '4':sdram}


PINS = {
    "1/bench.sv": "27e2a18907b3618f4aaf8257b2d4a7dd5c16c32f7adfb297da3216441dde9801",
    "1/case.json": "6f38ad23725ebf421446c1dc5e7425f0003e1c374f1a23e84f0d1698545d29ef",
    "2/bench.sv": "49c54728e0ee59233cc56b194c089691607638618e4da955cacb9c992cc64d3c",
    "2/case.json": "69ea22a4e12016f679fcea9254e0ace43a204b30dacce475dbff11a92277c53d",
    "4/bench.sv": "83576a89c6d8094acff111486aba9f897ad757995d1979682374357401118d09",
    "4/case.json": "bb8ae6db990612dda8d68f5d8f67307173681af9a71da3a849c3fc0f4c5c31bf"
}


def generate(out):
    out.mkdir(mode=0o700, parents=True)
    for i, fn in GENERATORS.items():
        task = out / i
        task.mkdir(mode=0o700)
        top, outputs, bench, expected, _ = fn()
        (task / 'bench.sv').write_text(bench)
        save(task / 'case.json', dict(files=[Path(p).name for p in CASES[int(i)-1][2]],
                                      top=top, observe=outputs[0], outputs=outputs, expected=expected))
    return {f'{i}/{f}':digest(out/i/f) for i in GENERATORS for f in ('bench.sv','case.json')}


def precheck(repos, out, pins):
    result = {}
    for i, fn in GENERATORS.items():
        repo, fix, paths = CASES[int(i)-1]
        _, _, _, expected, width = fn()
        def git(*args):
            return subprocess.check_output(['git','--no-replace-objects','-c','protocol.allow=never',
                                            '-C',str(repos/repo),*args])
        parent = git('rev-parse',fix+'^1').decode().strip()
        result[i] = {}
        for label, rev in [('original',parent), ('fixed',fix)]:
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)
                for p in paths:
                    (folder / Path(p).name).write_bytes(git('cat-file','blob',rev+':'+p))
                for name in ('bench.sv','case.json'):
                    (folder/name).write_bytes((out/i/name).read_bytes())
                    require(digest(folder/name)==pins[i+'/'+name], 'stimulus drift')
                values,w = measure(folder)
                mismatches = sum(a!=b for a,b in zip(values, expected, strict=True))
                require(w==width and (mismatches>0)==(label=='original'), 'bad control')
                result[i][label] = dict(checked=len(values),width=w,failures=mismatches,
                    tree=identity(folder),outcomes=sha256(encoded(values)).hexdigest())
    return result


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repos',type=Path)
    parser.add_argument('out',type=Path)
    args = parser.parse_args()
    pins = generate(args.out)
    require(pins == PINS, "stimulus drift")
    print(json.dumps(pins,sort_keys=True),flush=True)
    print(json.dumps(precheck(args.repos,args.out,pins),sort_keys=True))
