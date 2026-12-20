"""Evaluator-only synthetic fixtures. One distinct mutation site per pair."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import re,sys
from runtime.phase16 import digest
from tools.v12.offline import write
from tools.v12.transfer.packets import seal
from tools.v12.transfer.simulate import run_sv

FAMILIES=('prefix','reduction','ripple','ring','sticky','shiftout','mask','dualrail')


def fixture(f,j,anon,stress=0):
    width=12
    s=['module engine(input logic clock,reset,start,output logic pending,telemetry);',
       'reg active;', 'always @(posedge clock) if(reset) active<=0; else if(start) active<=1;',
       'wire [11:0] stage;']
    if f in ('ring','shiftout','sticky'):
        s+=['reg [11:0] state;',"always @(posedge clock) if(reset) state<=0; else if(start) state<=1; else state<=stage;"]
    if f=='ripple':
        s+=['wire [12:0] carry;','assign carry[0]=active;']
    for i in range(width):
        prev=f'stage[{i-1}]' if i else 'active'
        rhs={'prefix':f'{prev} & active',
             'reduction':f'active ^ 1\'b0',
             'ripple':f'carry[{i}] & active',
             'ring':f'state[{(i-1)%width}]',
             'sticky':f'state[{i}] | '+(f'state[{i-1}]' if i else 'active'),
             'shiftout':f'state[{i-1}]' if i else "1'b0",
             'mask':f'active ? (12\'hfff >> {i}) & 1 : 0',
             'dualrail':f'~{prev}'}[f]
        if i==j:
            target=len(s)+1
        s.append(f'assign stage[{i}] = {rhs};')
        if f=='ripple':
            s.append(f'assign carry[{i+1}]=stage[{i}] | ~active;')
    if f=='ring':
        s+=['reg wrapped;', 'always @(posedge clock) if(reset || start) wrapped<=0; else if(stage[0]) wrapped<=1;']
    done={'prefix':'stage[11]','reduction':'&stage','ripple':'carry[12]',
          'ring':'wrapped','sticky':'&state','shiftout':'~|state','mask':'stage==4095','dualrail':'stage[11]'}[f]
    s+=['reg armed;','always @(posedge clock) if(reset || start) armed<=0; else armed<=active;',
        f'assign pending=active && (!armed || !({done}));']
    count=stress+16
    for i in range(count):
        s.append(f'wire sample{i} = active ^ clock;')
    s+=['assign telemetry=^{' + ','.join('sample'+str(i) for i in range(count))+'};','endmodule']
    fixed='\n'.join(s)+'\n'
    s[target-1]=s[target-1].replace(' = ',' = ~(')[:-1]+');'
    if f in ('ring','sticky','shiftout'):
        stuck=int(f=='shiftout')
        s[target-1]=f"assign stage[{j}] = 1'b{stuck};"
    mutant='\n'.join(s)+'\n'
    body=("while(count<40 && busy===1'b1) begin @(negedge clk); count=count+1; end"
          if j%2 else "repeat(40) @(negedge clk);")
    tb=f"""module tb;
reg clk=0,rst=1,req=0; wire busy,aux; integer count=0;
engine dut(.clock(clk),.reset(rst),.start(req),.pending(busy),.telemetry(aux));
always #5 clk=~clk;
initial begin
repeat(2) @(negedge clk);
rst=0; req=1; @(negedge clk); req=0;
if(busy!==1'b1) $fatal(1);
{body}
if(busy===1'b1) begin
$error("WAIT_EXPIRED"); $finish; end
if(busy!==1'b0) $fatal(1);
$display("EXIT"); $finish; end endmodule
"""
    names='engine clock reset start pending telemetry active stage state carry wrapped armed'.split()+['sample'+str(i) for i in range(count)]
    mapping={x:'p'+sha256(f'{f}-{j}-{x}'.encode()).hexdigest()[:12] for x in names} if anon else {}
    def rename(s):
        return re.sub(r'\b[A-Za-z_]\w*\b',lambda m:mapping.get(m[0],m[0]),s)
    return rename(mutant),rename(fixed),rename(tb),target,rename('engine'),rename('telemetry')


def make(job):
    root,f,j,anon,size=job
    pair=f'{f}-{j}-{size}'
    n=sha256(f'v13-{pair}-{anon}'.encode()).hexdigest()[:24]
    rtl,fixed,tb,t,top,seed=fixture(f,j,anon,size)
    oracle=root/'oracle'/n
    line=next(i for i,x in enumerate(tb.splitlines(),1) if '$error' in x)
    for tag,src in [('mutant',rtl),('corrected',fixed)]:
        result=run_sv(src,tb,oracle/tag)
        log=result['stdout'].splitlines()
        expected=f'ERROR: bench.sv:{line}: WAIT_EXPIRED' if tag=='mutant' else 'EXIT'
        if not result['ok'] or not log or log[0]!=expected:
            raise ValueError((pair,tag,log,result['error']))
    seal(root/'public'/n,rtl,top,seed,f'UVM_ERROR monitor.sv({line}) @ 430 ns: env [TIMEOUT] WAIT_EXPIRED',checker=tb)
    return n,dict(pair=pair,family=f,variant='renamed' if anon else 'plain',target=t,
                  set=f'stress{size}' if size else 'fresh',version=result['version'],
                  corrected=digest(oracle/'corrected/design.sv'),stimulus=digest(oracle/'mutant/bench.sv'))


if __name__=='__main__':
    root=Path(sys.argv[1])
    root.mkdir()
    jobs=[(root,f,j,a,0) for f in FAMILIES for j in range(12) for a in [False,True]]
    jobs.extend((root,'prefix',4,a,k) for k in [200,500,1000] for a in [False,True])
    with ThreadPoolExecutor(6) as pool:
        truth=dict(pool.map(make,jobs))
    write(root/'truth.json',truth)
    write(root/'public/public.json',{n:digest(root/'public'/n/'challenge.json') for n in truth})
