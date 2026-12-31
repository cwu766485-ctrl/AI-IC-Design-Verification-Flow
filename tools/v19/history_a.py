"""Evaluator-only public history reconstruction. No solver or external command from a DUT."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import shutil
import subprocess
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, save, read
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import measure, identity, sources
from tools.v161.fresh import HEADER, TAIL, OBS

SELECTION = """V1.9 A fixed selection of three independently maintained public hardware components.
Functional history and first-parent diagnostics only. Select without solver or previous outcomes.
All members retained if blocked. No replacement. No old evaluation owner or known shared implementation.
Use three independent public/withheld/stress stimuli per case, with distinct parameters where supported.
Test reset, reconfiguration and simultaneous events where defined. Preserve standalone original blobs.
1964c2fb19294a6e analogdevicesinc/hdl db94628cc604c56bf456cf19e9847f67b7500bf2 15e9c65c834118a003ee5795572bb8a35dea55e8 library/common/util_pulse_gen.v
aa3fdbcf95350e71 efabless/EF_TMR32 a12e9a0a666f2e136ab8cc4b96d03f5fa3bf45f4 9b9c9c3e6761670a6609e21bda16bbef90624958 hdl/rtl/EF_TMR32.v verify/uvm-python/aucohl_rtl.vh verify/uvm-python/aucohl_lib.v
dffe274355a27564 Arlet/verilog-6502 ae653ab68868ba9454a05aa571a8c6c5c6aea418 a11631082b20e8a0746cd5cc4ae8bbe68bff79c4 cpu.v ALU.v
"""
SEAL = 'ef8295bfc80e564423203db73150297fc1ff415c02880da25a267c9cd502947b'
SPLITS = ('public','private','stress')
SPECS = (
    """A pulse generator with a free-running counter. Synchronous active-low reset restores the
configured period and width and clears pulse. The counter always reloads the active period at
zero, otherwise decrements. Zero period must behave as one, both for defaults and dynamic
configuration. On a nonreset edge, load_config stages the supplied width and period. The
previously staged settings become active when the prior count was one. Pulse is cleared at
count zero or reset and asserted at the active width. Observe {pulse,pulse_counter} after each edge.""",
    """A periodic timer with active-low reset and a zero prescaler. The enable rising edge initializes
a period, then count on every edge. Mode 1 counts down from reload to zero, mode 2 counts up
from zero to reload, mode 3 traverses both directions with no duplicate endpoint. Start restarts
the period, issued only on the up leg in mode 3. In up mode timeout means reload, in down mode
it means zero. PWM action codes 0/1/2/3 hold/clear/set/toggle enabled channels according to the
prior counter event (zero, X up, Y up, reload, Y down, X down in successive bit pairs from LSB).
Fault clears enabled PWM state and blocks both outputs until the ordered pair of configured clear
codes. With dead time disabled use the prior PWM register XOR inversion, gated by current enable
and no latched fault. Observe {tmr,matchx_flag,matchy_flag,timeout_flag,pwm0,pwm1} after each edge.""",
    """6502 with synchronous memory. Read data is available one accepted clock after the address.
RDY low suspends a bus transaction. Memory holds pending read data until resumption, while
the external DI bus may carry unrelated data during the pause. IRQ and NMI remain inactive.
A ROM program loads immediate values and stores to absolute addresses. Preserve the ordered
sequence of page 0x42 writes on ready edges. Observe {valid,address,data} on accepted stores.
Missing stores, writes with unknown payload, or failure to complete within the horizon fail.""",
)


def cohort():
    require(sha256(SELECTION.encode()).hexdigest() == SEAL, 'selection drift')
    result = {}
    for line in SELECTION.splitlines()[-3:]:
        key, repo, parent, fix, *paths = line.split()
        result[key] = dict(repo=repo, parent=parent, fix=fix, paths=paths, kind='natural')
    return result


def pulse(n):
    width, period, length, seed = ((2,5,62,1133),(1,0,105,8993),(4,11,214,23911))[n]
    bench = HEADER + f"""
reg nr=0, load=0;
reg [31:0] pw=0, p=0;
wire pulse;
wire [31:0] value;
wire [32:0] obs={{pulse,value}};
util_pulse_gen #(.PULSE_WIDTH({width}),.PULSE_PERIOD({period})) dut(
 .clk(clk),.rstn(nr),.load_config(load),.pulse_width(pw),.pulse_period(p),
 .pulse(pulse),.pulse_counter(value));
task step(input r, input en, input [31:0] w, input [31:0] v); begin
 nr=r; load=en; pw=w; p=v; @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""
    rng = Random(seed)
    active = staged = (width,max(1,period))
    count = level = 0
    expected = []
    for j in range(length):
        reset = j != 0 and j in (length//2, length-4)
        load = j in (0, 2, 13, 24, length//2+1, length-2) or rng.randrange(5)==0
        v = 0 if j in (2,13,length//2+1) else rng.randrange(1,14)
        w = rng.randrange(1,max(1,v)+1)
        bench += f"step({int(not reset)},{int(load)},{w},{v});\n"
        prev = count
        count = active[1] if not prev else prev-1
        if not prev or reset:
            level = 0
        elif prev == active[0]:
            level = 1
        if reset:
            active = staged = (width,max(1,period))
        else:
            if prev == 1:
                active = staged
            if load:
                staged = (w,max(1,v))
        expected.append((level<<32) | count)
    return 'util_pulse_gen', ['pulse','pulse_counter'], bench + TAIL, expected


def timer(n):
    width, top, length, key0, key1, seed = (
        (4, 7, 32, 0xa539, 0xa953, 71231),
        (9, 13, 61, 0x9531, 0x1359, 71237),
        (12, 15, 96, 0x5533, 0xaa55, 71243))[n]
    bench = HEADER + f"""
reg nr=0, en=0, start=0, en0=0, en1=0, fault=0, inv0=0, inv1=0;
reg [1:0] mode=0;
reg [15:0] key=0;
reg [11:0] cfg0=0,cfg1=0;
wire [31:0] value;
wire mx,my,to,o0,o1;
wire [36:0] obs={{value,mx,my,to,o0,o1}};
EF_TMR32 #(.PRW({width}),.PWM_FAULT_CLR_C0(16'h{key0:x}),.PWM_FAULT_CLR_C1(16'h{key1:x})) dut(
 .clk(clk),.rst_n(nr),.tmr_en(en),.tmr_start(start),.pwm0_en(en0),.pwm1_en(en1),
 .tmr_reload({top}),.cmpx(2),.cmpy({top-2}),.prescaler({width}'d0),.tmr_cfg({{1'b1,mode}}),
 .pwm0_cfg(cfg0),.pwm1_cfg(cfg1),.pwm0_inv(inv0),.pwm1_inv(inv1),.pwm_dt(8'd0),
 .pwm_fault_clr(key),.pwm_dt_en(1'b0),.tmr(value),.matchx_flag(mx),.matchy_flag(my),
 .timeout_flag(to),.pwm_fault(fault),.pwm0(o0),.pwm1(o1));
task tick(input run, input reload, input [1:0] enables, input [1:0] inverts,
          input fault_bit, input [15:0] tag, input [11:0] x, input [11:0] y);
 begin
  en=run; start=reload; {{en1,en0}}=enables; {{inv1,inv0}}=inverts;
  fault=fault_bit; key=tag; cfg0=x; cfg1=y;
  @(negedge clk); {OBS}
 end
endtask
initial begin
"""
    expected = []
    rng = Random(seed)
    for mode in (3,1,2):
        bench += f"nr=0; en=0; en0=0; en1=0; fault=0; key=0; start=0; mode={mode}; repeat(2) @(negedge clk); nr=1; repeat(2) @(negedge clk);\n"
        high = True
        counter = 0
        q = [0,0]
        blocked = armed = False
        for j in range(length):
            enables = (0,3,1,2)[j] if j<4 else rng.randrange(4)
            inverts = 3 if j<2 else rng.randrange(4)
            start = j==3 or (mode!=3 and j==length//2)
            fault = j in (7,length-8)
            tag = {9:key0,10:key1,length-6:key0,length-4:key1}.get(j,0)
            cfg = (rng.randrange(4096),rng.randrange(4096))
            bench += (f"tick(1,{int(start)},{enables},{inverts},{int(fault)},"
                      f"16'h{tag:x},12'h{cfg[0]:x},12'h{cfg[1]:x});\n")
            blocked = fault or (blocked and not(armed and tag==key1))
            armed = tag==key0 or (armed and tag!=key1)
            event = {0:0,2:1 if high else 5,top-2:2 if high else 4,top:3}.get(counter)
            pwm = 0
            for lane in (0,1):
                enabled = (enables>>lane)&1
                if enabled and not blocked:
                    pwm |= (q[lane]^((inverts>>lane)&1))<<(1-lane)
                if enabled:
                    action = 1 if fault else (0 if event is None else (cfg[lane]>>(event*2))&3)
                    q[lane] = (q[lane],0,1,q[lane]^1)[action]
            if j==0 or start:
                counter = top if mode==1 else 0
                high = mode!=1
            elif mode==3:
                counter += 1 if high else -1
                if counter in (0,top):
                    high = counter==0
            else:
                counter = (counter+(1 if high else -1))%(top+1)
            timeout = counter==(top if high else 0)
            flags = ((counter==2)<<4) | ((counter==top-2)<<3) | (timeout<<2)
            expected.append((counter<<5) | flags | pwm)
    return 'EF_TMR32',['tmr','matchx_flag','matchy_flag','timeout_flag','pwm0','pwm1'],bench+TAIL,expected


def cpu(n):
    count, seed = ((16,314), (26,1184), (48,7821))[n]
    rng = Random(seed)
    base = 0x8000 + n*0x1000
    code = []
    expected = []
    for j in range(count):
        value, offset = rng.randrange(256), (j*17+11*n)%256
        load, store = ((0xa9,0x8d),(0xa2,0x8e),(0xa0,0x8c))[j%3 if n else 0]
        code += [load,value,store,offset,0x42]
        expected.append(0x1420000 | (offset<<8) | value)
    end = base+len(code)
    code.extend([0x4c,end&255,end>>8])
    bank = {0xfffc:base&255,0xfffd:base>>8,**{base+i:v for i,v in enumerate(code)}}
    rom = ''.join(f"  16'h{k:x}: rom=8'h{v:x};\n" for k,v in sorted(bank.items()))
    bench = HEADER + f"""
reg reset=1, ready=1;
wire [15:0] addr;
wire [7:0] written;
wire we;
reg [7:0] response=8'hea, noise=0;
wire [7:0] di=ready ? response : noise;
reg [24:0] obs;
cpu dut(.clk(clk),.reset(reset),.AB(addr),.DI(di),.DO(written),.WE(we),
        .IRQ(1'b0),.NMI(1'b0),.RDY(ready));
function automatic [7:0] rom(input [15:0] address);
 begin case(address)
{rom}
  default: rom=8'hea;
 endcase end
endfunction
always @(posedge clk) if (ready) response <= rom(addr);
task tick(input run, input [7:0] other); begin
 ready=run; noise=other; #1;
 if (ready && we===1'b1 && addr[15:8]===8'h42 && i<{count}) begin
  obs=(^{{addr,written}} === 1'bx) ? 25'd0 : {{1'b1,addr,written}};
  {OBS}
 end
 @(negedge clk);
end endtask
initial begin
 repeat(5) @(negedge clk); reset=0;
"""
    for j in range(8+count*7+12):
        if j>=10 and (j==10 or rng.randrange(3)==0):
            stalls = rng.randint(1,n+1)
            for _ in range(stalls):
                bench += f"tick(0,8'h{rng.randrange(256):x});\n"
        bench += "tick(1,8'h00);\n"
    bench += f"while (i<{count}) begin obs=0; {OBS} end\n"
    return 'cpu',['WE','AB','DO'],bench+TAIL,expected


def generate(repos, out):
    inventory = cohort()
    out.mkdir(mode=0o700, parents=True)
    for (key, p), fn, spec in zip(inventory.items(), (pulse, timer, cpu), SPECS, strict=True):
        def obj(*args):
            return subprocess.check_output(['git','--no-replace-objects','-c','protocol.allow=never',
                                            '-C',str(repos/p['repo']),*args])
        require(obj('rev-parse',p['fix']+'^1').decode().strip() == p['parent'], 'wrong parent')
        root = out / key
        for path, rev in [('public','parent'), ('private/rtl','fix')]:
            folder = root / path
            folder.mkdir(mode=0o700, parents=True)
            for source in p['paths']:
                (folder/Path(source).name).write_bytes(obj('cat-file','blob',p[rev]+':'+source))
        (root/'spec.md').write_text(spec+'\n')
        for n, side in enumerate(SPLITS):
            top, outputs, bench, expected = fn(n)
            target = root / side
            target.mkdir(mode=0o700, exist_ok=True)
            (target/'bench.sv').write_text(bench)
            names = [Path(x).name for x in p['paths']]
            headers = [x for x in names if x in ('aucohl_rtl.vh','aucohl_lib.v')]
            save(target/'case.json', dict(files=[x for x in names if x not in headers],
                                          headers=headers, top=top, observe=outputs[0],
                                          outputs=outputs, expected=expected))
    save(out/'ids.json',list(inventory))
    (out/'export').mkdir()
    save(out/'export/projects.json',inventory)


def stress_check(out):
    results = {}
    for key in cohort():
        root = out / key
        result = {}
        for side in ('original','fixed'):
            with TemporaryDirectory() as tmp:
                target = Path(tmp) / 'packet'
                shutil.copytree(root/'public',target)
                for filename in ('case.json','bench.sv'):
                    shutil.copyfile(root/'stress'/filename,target/filename)
                if side == 'fixed':
                    for name in sources(read(target/'case.json')):
                        shutil.copyfile(root/'private'/'rtl'/name,target/name)
                observed, width = measure(target)
                bad = sum(a != b for a,b in zip(observed, read(target/'case.json')['expected'], strict=True))
                require((bad > 0) == (side == 'original'), 'non-discriminating pressure test')
                result[side] = dict(checked=len(observed), failures=bad, width=width, tree=identity(target),
                                    outcomes=sha256(encoded(observed)).hexdigest())
        require(result['original']['width']==result['fixed']['width'], 'inconsistent widths')
        results[key] = dict(checks=result, manifest={name:digest(root/'stress'/name)
                                                for name in ('case.json','bench.sv')})
    return results


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('repos',type=Path)
    p.add_argument('out',type=Path)
    args = p.parse_args()
    generate(args.repos, args.out)
    print(SEAL, flush=True)
    print(json.dumps(stress_check(args.out), sort_keys=True))


def cpu_controls(out):
    """Isolate stall semantics using the same ROMs and the original public bounds."""
    root=out/list(cohort())[2]
    result={}
    for suite in SPLITS:
        for mode in ('no_stall','held_response'):
            for side in ('parent','fix'):
                with TemporaryDirectory() as td:
                    d=Path(td)/'dut'
                    shutil.copytree(root/'public',d)
                    shutil.copyfile(root/suite/'case.json',d/'case.json')
                    case=read(d/'case.json')
                    if side=='fix':
                        for f in sources(case):
                            shutil.copyfile(root/'private/rtl'/f,d/f)
                    bench=(root/suite/'bench.sv').read_text()
                    if mode=='no_stall':
                        bench=''.join(s for s in bench.splitlines(keepends=True) if not s.startswith('tick(0,'))
                    else:
                        bench=bench.replace('ready ? response : noise','response')
                    require(bench!=(root/suite/'bench.sv').read_text(),'unchanged control')
                    (d/'bench.sv').write_text(bench)
                    outputs,width=measure(d)
                    errors=sum(a!=b for a,b in zip(outputs,case['expected'],strict=True))
                    result[suite+'_'+mode+'_'+side]=dict(checked=len(outputs),errors=errors,width=width,
                        outcomes=sha256(encoded(outputs)).hexdigest(),bench=digest(d/'bench.sv'))
    return result
