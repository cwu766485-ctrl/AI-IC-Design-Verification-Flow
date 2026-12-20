"""Post-freeze mechanism checks. Never imported by the prediction sandbox."""
import re
import sys
from hashlib import sha256
from pathlib import Path

from runtime.phase16 import digest
from tools.v12.offline import write
from tools.v12.transfer.packets import seal
from tools.v12.transfer.simulate import run_sv
from tools.v13.challenge import fixture


def circuit(kind, anon):
    tb = fixture('prefix', int(kind == 'guard'), False)[2]
    rtl = ['module engine(input logic clock,reset,start,output logic pending,telemetry);',
           'wire permit;']
    if kind == 'child':
        rtl.append('cell_a u(permit);')
    elif kind == 'packed':
        rtl.extend(['wire [1:0] cfg;', 'assign cfg[1]=start;', 'assign permit=cfg[0];',
                    "assign cfg[0]=1'b@;"])
    else:
        rtl.append("assign permit=1'b@;")
    if kind == 'guard':
        rtl.extend(['always @(posedge clock) begin', 'if(reset) pending<=0;',
                    'else if(start) pending<=1;', 'else if(permit)', 'pending<=0;', 'end'])
    else:
        rtl.extend(['reg latched;', 'always @(posedge clock) if(reset) latched<=0; else latched<=start;',
                    'assign pending=latched || !permit;'])
    taps = ['tap'+str(i) for i in range(24)]
    rtl.extend(f'wire {t}=clock ^ start;' for t in taps)
    rtl.extend(['assign telemetry=^{' + ','.join(taps) + '};', 'endmodule'])
    if kind == 'child':
        rtl.extend(['module cell_a(output logic out);', "assign out=1'b@;", 'endmodule'])
    target = next(i for i,s in enumerate(rtl,1) if "1'b@" in s)
    names = ('engine start clock reset pending telemetry permit cell_a u out latched cfg '
             'clk req busy aux count rst dut').split() + taps
    aliases = {k:'v'+sha256((kind+k).encode()).hexdigest()[:10] for k in names} if anon else {}

    def rename(text):
        return re.sub(r'\b[A-Za-z_]\w*\b', lambda m: aliases.get(m[0],m[0]), text)

    body = rename('\n'.join(rtl)+'\n')
    return (body.replace("1'b@", "1'b0"), body.replace("1'b@", "1'b1"), rename(tb),
            target, rename('engine'), rename('telemetry'))


def generate(root):
    root.mkdir()
    truth = {}
    for kind in ('leaf', 'guard', 'child', 'packed'):
        for variant in ('plain','renamed'):
            n = sha256((kind+variant).encode()).hexdigest()[:24]
            rtl, fixed, tb, target, top, seed = circuit(kind,variant=='renamed')
            oracle = root/'oracle'/n
            for tag, design in [('mutant',rtl),('corrected',fixed)]:
                sim = run_sv(design,tb,oracle/tag)
                expected = 'EXIT' if tag=='corrected' else 'ERROR: bench.sv:11: WAIT_EXPIRED'
                if not sim['ok'] or sim['stdout'].splitlines()[:1] != [expected]:
                    raise ValueError((kind,variant,tag,sim))
            seal(root/'public'/n,rtl,top,seed,
                 'UVM_ERROR monitor.sv(11) @ 430 ns: env [TIMEOUT] WAIT_EXPIRED',checker=tb)
            truth[n] = dict(pair=kind,variant=variant,target=target,set='mechanism',
                            corrected=digest(oracle/'corrected/design.sv'),
                            stimulus=digest(oracle/'mutant/bench.sv'))
    write(root/'truth.json',truth)
    write(root/'public/public.json',{n:digest(root/'public'/n/'challenge.json') for n in truth})


if __name__ == '__main__':
    generate(Path(sys.argv[1]))
