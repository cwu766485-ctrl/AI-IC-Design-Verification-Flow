"""Historical evaluator B. Only reads pinned Git blobs, never runs upstream build scripts."""
import argparse
from hashlib import sha256
from pathlib import Path
from random import Random
import shutil
import subprocess
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import identity, measure, sources
from tools.v161.fresh import HEADER, OBS, TAIL

SELECTION = """V1.9 history B. All four samples frozen before solver access or any simulation.
Distinct public repositories in the N-Z owner stratum, no old owners. Functional fixes,
unchanged RTL, builds limited to public HDL blobs. Purposeful sample of components:
streaming block, parallel to serial conversion, dual issue, and serial transmitter.
Retain every precheck failure and never replace a project based on solver performance.
ce3e3301213ae655 pavel-demin/red-pitaya-notes 4724e35ef37cf123e11edc0752bbeb507698334b 91e0bab57485f26b172382d61e9e852f15e0cff9 cores/axis_maxabs_finder.v modules/output_buffer.v
3910d59f5b1ed695 suoglu/Verilog-Utilty-Modules c7d5e150bea105b12fcc3390c49b6958b68cca23 31c59cc09f5f5d493d56d053e1d102fa13a1b7ec Modules/parallel_to_serial.v
7ae2e3533cdcf989 ridecore/ridecore 112a9bf24bf137344e89436c930c8d1220aaef60 200c6a663e01cb2231004bb2543e7ce8b1c92cca src/fpga/rs_mul.v src/fpga/src_manager.v src/fpga/constants.vh src/fpga/alu_ops.vh
b7d777ccf868a7b3 seldridge/verilog 4e24852221f5f6867225661fb15d0884e7bf02c7 67dc1dff85ba531d8ca8738269a7cf217e3bccd1 src/uart_tx.v
"""
SEAL = '30f6564128375495519ad06935dc90ce16707e7328f5d1b871a1ee67463c9c0f'
SPLITS = ('public','private','stress')

SPECS = (
    """Streaming maximum unsigned magnitude of signed two's-complement samples.
Take one sample when input valid and ready are high at the rising edge. A frame contains
cfg_data+1 accepted samples, including the last one. Output the largest absolute value,
including the most negative representable value, through a one-entry elastic output slot.
That slot must retain a pending output under backpressure and may drain and refill on
one edge. Synchronous active-low reset clears the partial frame and invalidates the slot.
Following each edge check {s_axis_tready, m_axis_tvalid, valid output or zero}.""",
    """Parallel-to-serial converter with synchronous reset and edge-triggered start.
Capture one word on a rising start while idle. Assert busy immediately after that edge and
for DATA_SIZE total samples inclusive, presenting one successive bit each cycle, most or least
significant first according to MSB_FIRST. Ignore input changes during an active conversion.
Test words have no overlapping start pulses. Check {busy, serial_o when busy or zero} at
the next falling edge. Exercise widths with enough counter bits to represent DATA_SIZE-1.""",
    """Two-entry multiplication reservation station. On each rising edge an enabled write
allocates its addressed empty slot with both operands, signedness controls, high/low selection
and destination tag. Two simultaneous writes always use distinct addresses. Operands
are valid immediately. The slot remains occupied and ready until explicitly cleared at
issueaddr. No speculative kills or bypass activity. After each edge observe busyvec, ready,
and the selected slot's {src1_signed, src2_signed, sel_lohi, rrftag, ex_src1, ex_src2}.
Mask that slot's outputs to zero when not occupied. Synchronous reset clears occupancy.""",
    """8N1 UART transmitter. The rising clock edge accepting a single-cycle start_tx in
idle samples data exactly once. The next edge starts the low start symbol. Then emit eight
bits least significant first and a high stop symbol, each lasting CLK_FREQUENCY divided
by UART_FREQUENCY clock cycles. Ignore changes of the input data during transmission.
Idle and active-low reset present ready=1, tx_bit=1. Ready is low throughout the 10 symbols.
Check {ready,tx_bit} at the falling edge following each active clock.""",
)


def cohort():
    require(sha256(SELECTION.encode()).hexdigest()==SEAL, 'selection drift')
    result={}
    for line in SELECTION.splitlines()[-4:]:
        uid,repo,parent,fix,*paths=line.split()
        result[uid]=dict(repo=repo,parent=parent,fix=fix,paths=paths,kind='natural')
    require(len(result)==len({v['repo'].split('/')[0].casefold() for v in result.values()})==4,
            'duplicate project')
    return result


def magnitude(n):
    width,count,window,cycles=((8,4,4,60),(12,5,3,137),(17,6,7,287))[n]
    bench=HEADER+f"""
localparam W={width};
reg rstn=0, iv=0, take=0;
reg [W-1:0] sample=0;
wire ready, valid;
wire [W-1:0] result;
wire [W+1:0] obs={{ready, valid, (valid ? result : {{W{{1'b0}}}})}};
axis_maxabs_finder #(.AXIS_TDATA_WIDTH(W), .CNTR_WIDTH({count})) dut(
  .aclk(clk),.aresetn(rstn),.cfg_data({count}'d{window-1}),
  .s_axis_tvalid(iv),.s_axis_tready(ready),.s_axis_tdata(sample),
  .m_axis_tvalid(valid),.m_axis_tready(take),.m_axis_tdata(result));
task tick(input reset_n,input v,input t,input [W-1:0] x); begin
  rstn=reset_n; iv=v; take=t; sample=x;
  @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""
    rng=Random(17033+397*n)
    frame,slot,held=[],None,None
    directed=[2]*(window-1)+[-(1<<(width-1))]+[-11]+[1]*(window-1)
    expected=[]
    for j in range(cycles):
        clear=j in (0,cycles//2)
        take=int(j<2*window+2 or j>cycles-5 or rng.randrange(3)>0)
        if clear:
            frame,slot,held=[],None,None
        elif held is None and j<=cycles-5 and (directed or rng.randrange(4)):
            held=directed.pop(0) if directed else rng.randrange(-(1<<(width-1)),1<<(width-1))
        valid=int(held is not None)
        sample=held if valid else rng.getrandbits(width)
        bench+=f"tick({int(not clear)},{valid},{take},{width}'h{sample % (1<<width):x});\n"
        if not clear and (slot is None or take):
            slot=None
            if valid:
                frame.append(abs(held))
                held=None
                if len(frame)==window:
                    slot=max(frame)
                    frame=[]
        ready=int(slot is None or take)
        expected.append((ready<<(width+1)) | (int(slot is not None)<<width) | (slot or 0))
    return 'axis_maxabs_finder',['s_axis_tready','m_axis_tvalid','m_axis_tdata'],bench+TAIL,expected


def serializer(n):
    width,msb,words=((8,1,5),(6,0,9),(13,1,17))[n]
    bench=HEADER+f"""
localparam W={width};
reg rst=1, load=0;
reg [W-1:0] x=0;
wire active,bitout;
wire [1:0] obs={{active,active & bitout}};
parallel_to_serial #(.DATA_SIZE(W),.MSB_FIRST({msb})) dut(
   .clk(clk),.rst(rst),.start(load),.paralel_i(x),.serial_o(bitout),.busy(active));
task tick(input r,input s,input [W-1:0] d); begin
  rst=r; load=s; x=d; @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""
    rng=Random(19501+397*n)
    expected=[]
    for i in range(words):
        if i in (0,words//2):
            bench+='tick(1,0,0);\n'
            expected.append(0)
        word=(1<<width)-1 if i==0 else rng.getrandbits(width)
        bits=range(width-1,-1,-1) if msb else range(width)
        for j,bit in enumerate(bits):
            x=word if j==0 else rng.getrandbits(width)
            bench+=f"tick(0,{int(j==0)},{width}'h{x:x});\n"
            expected.append(2 | ((word>>bit)&1))
        idle=1+rng.randrange(3)
        bench+='tick(0,0,0);\n'*idle
        expected.extend([0]*idle)
    return 'parallel_to_serial',['busy','serial_o'],bench+TAIL,expected


def station(n):
    # 3 control bits, 6 destination bits, and two 32-bit values per write.
    constants=',\n'.join(f".exrslt{i}(32'd0),.exdst{i}(6'd0),.kill_spec{i}(1'b1)"
                          for i in range(1,6))
    writes=',\n'.join(f""".wsrc1_{i}(d{i}[63:32]),.wsrc2_{i}(d{i}[31:0]),
 .wvalid1_{i}(1'b1),.wvalid2_{i}(1'b1),.wrrftag_{i}(d{i}[69:64]),
 .wdstval_{i}(1'b1),.wspectag_{i}(5'd0),.wspecbit_{i}(1'b0),
 .wsrc1_signed_{i}(d{i}[72]),.wsrc2_signed_{i}(d{i}[71]),.wsel_lohi_{i}(d{i}[70])"""
                       for i in (1,2))
    bench=HEADER+f"""
reg rst=1,clear=0,idx=0,e1=0,e2=0,a1=0,a2=0;
reg [72:0] d1=0,d2=0;
wire [1:0] busy,ready;
wire s1,s2,sel;
wire [5:0] tag;
wire [31:0] x,y;
wire [76:0] obs={{busy,ready,(busy[idx] ? {{s1,s2,sel,tag,x,y}} : 73'b0)}};
rs_mul dut(.clk(clk),.reset(rst),.busyvec(busy),.prmiss(1'b0),.prsuccess(1'b0),
 .prtag(5'd0),.specfixtag(5'd0),.clearbusy(clear),.issueaddr(idx),
 .we1(e1),.we2(e2),.waddr1(a1),.waddr2(a2),{writes},
 .ex_src1(x),.ex_src2(y),.ready(ready),.rrftag(tag),.dstval(),.spectag(),.specbit(),
 .src1_signed(s1),.src2_signed(s2),.sel_lohi(sel),{constants});
task tick(input r,input c,input rd,input en1,input en2,input wa,input wb,
          input [72:0] u,input [72:0] v); begin
  rst=r; clear=c; idx=rd; e1=en1; e2=en2; a1=wa; a2=wb; d1=u; d2=v;
  @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""
    rng=Random(7919+397*n)
    expected=[]
    slots=[None,None]
    for i in range((9,19,41)[n]):
        addr=i%2
        enabled=(1,1) if i%3==0 else ((1,0) if i%3==1 else (0,1))
        a,b=rng.getrandbits(73),rng.getrandbits(73)
        if i<8:
            a=(a%(1<<70)) | (i<<70)
            b=(b%(1<<70)) | ((7-i)<<70)
        steps=[(0,0,1,*enabled),(0,0,0,0,0),(0,0,1,0,0)]
        if i in (0,3):
            steps.insert(0,(1,0,0,0,0))
        steps.extend((0,1,j,0,0) for j in (0,1) if enabled[j^addr])
        for reset,clear,rd,ena,enb in steps:
            bench+=f"tick({reset},{clear},{rd},{ena},{enb},{addr},{1-addr},73'h{a:x},73'h{b:x});\n"
            if reset:
                slots=[None,None]
            elif clear:
                slots[rd]=None
            else:
                for en,index,value in ((ena,addr,a),(enb,1-addr,b)):
                    if en:
                        require(slots[index] is None,'write conflict')
                        slots[index]=value
            busy=sum((v is not None)<<j for j,v in enumerate(slots))
            expected.append((busy<<75) | (busy<<73) | (slots[rd] or 0))
        require(slots==[None,None],'uncleared')
    return 'rs_mul',['busyvec','ready','src1_signed','src2_signed','sel_lohi','rrftag',
                     'ex_src1','ex_src2'],bench+TAIL,expected


def transmitter(n):
    ticks,words=((4,4),(7,7),(11,12))[n]
    bench=HEADER+f"""
reg rstn=0, start=0;
reg [7:0] x=0;
wire ready,tx;
wire [1:0] obs={{ready,tx}};
uart_tx #(.CLK_FREQUENCY({ticks*1000}),.UART_FREQUENCY(1000)) dut(
   .user_clk(clk),.rst_n(rstn),.start_tx(start),.data(x),
   .tx_bit(tx),.ready(ready),.chipscope_clk());
task tick(input r,input s,input [7:0] d); begin
  rstn=r; start=s; x=d; @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""
    rng=Random(41047+397*n)
    expected=[]
    for i in range(words):
        if i in (0,words//2):
            bench+='tick(0,0,0);\n'
            expected.append(3)
        word=[0xa5,0,255][i] if i<3 else rng.getrandbits(8)
        bench+=f"tick(1,1,8'h{word:x});\n"
        expected.append(3)
        symbols=[0]+[(word>>j)&1 for j in range(8)]+[1]
        for v in symbols:
            for _ in range(ticks):
                noise=(word^255) if i==0 else rng.getrandbits(8)
                bench+=f"tick(1,0,8'h{noise:x});\n"
                expected.append(v)
        idle=1+rng.randrange(3)
        bench+='tick(1,0,0);\n'*idle
        expected.extend([3]*idle)
    return 'uart_tx',['ready','tx_bit'],bench+TAIL,expected


DESIGNS=(magnitude,serializer,station,transmitter)


def generate(repos,out):
    inventory=cohort()
    out.mkdir(mode=0o700,parents=True)
    for (uid,p),fn,spec in zip(inventory.items(),DESIGNS,SPECS,strict=True):
        def obj(*args):
            return subprocess.check_output(['git','--no-replace-objects','-c','protocol.allow=never',
                                            '-C',str(repos/p['repo']),*args])
        require(obj('rev-parse',p['fix']+'^1').decode().strip()==p['parent'],'wrong parent')
        root=out/uid
        for location,rev in [('public','parent'),('private/rtl','fix')]:
            folder=root/location
            folder.mkdir(mode=0o700,parents=True)
            for source in p['paths']:
                (folder/Path(source).name).write_bytes(obj('cat-file','blob',p[rev]+':'+source))
        (root/'spec.md').write_text(spec+'\n')
        for n,side in enumerate(SPLITS):
            top,outputs,bench,expected=fn(n)
            target=root/side
            target.mkdir(mode=0o700,exist_ok=True)
            (target/'bench.sv').write_text(bench)
            names=[Path(x).name for x in p['paths']]
            save(target/'case.json',dict(files=[x for x in names if x.endswith('.v')],
                    headers=[x for x in names if x.endswith('.vh')],top=top,observe=outputs[0],
                    outputs=outputs,expected=expected))
    save(out/'ids.json',list(inventory))
    (out/'export').mkdir()
    save(out/'export/projects.json',inventory)


def preflight(out):
    report={}
    for uid in cohort():
        root=out/uid
        rows={}
        for side in SPLITS:
            for rev in ('original','fixed'):
                with TemporaryDirectory() as td:
                    tmp=Path(td)/'packet'
                    shutil.copytree(root/'public',tmp)
                    for f in ['case.json','bench.sv']:
                        shutil.copyfile(root/side/f,tmp/f)
                    case=read(tmp/'case.json')
                    if rev=='fixed':
                        for f in sources(case):
                            shutil.copyfile(root/'private/rtl'/f,tmp/f)
                    observed,width=measure(tmp)
                    mismatches=sum(x!=y for x,y in zip(observed,case['expected'],strict=True))
                    rows[side+'_'+rev]=dict(points=len(observed),errors=mismatches,width=width,
                                            tree=identity(tmp),sha256=sha256(encoded(observed)).hexdigest())
                    print(uid,side,rev,len(observed),mismatches,flush=True)
                    require((mismatches>0)==(rev=='original'),'failed differential control')
            require(rows[side+'_original']['width']==rows[side+'_fixed']['width'],'width drift')
        report[uid]=rows
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('repos',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('checks',type=Path)
    args=p.parse_args()
    generate(args.repos,args.out)
    save(args.checks,preflight(args.out))
