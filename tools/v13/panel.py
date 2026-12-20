"""Evaluator-only transfer panel. Generate public packets only after simulation.

One site per marked line. The markers encode [correct, faulty] alternatives,
and are removed from both emitted designs. This module does not score predictions.
"""
import re
import sys
from hashlib import sha256
from pathlib import Path

from runtime.phase16 import digest
from tools.v12.offline import write
from tools.v12.transfer.packets import seal
from tools.v12.transfer.simulate import run_sv
from tools.v13.challenge import fixture


# Four distinct sites per family. The completion predicates are part of the DUT.
# Do not condition sampling, retention, or naming on localization results.
DESIGNS = {
    'euclid': """
reg [7:0] leftval, rightval;
always @(posedge clock) begin
    if (reset || start) begin
        leftval <= {35|34};
        rightval <= {15|14};
    end else if (leftval > rightval)
        leftval <= {leftval - rightval|leftval};
    else if (leftval < rightval)
        rightval <= {rightval - leftval|rightval};
end
assign finished = leftval == rightval && leftval == 5;
""",
    'decimal': """
reg [3:0] units, tens;
reg carryout;
always @(posedge clock) begin
    if (reset || start) begin
        units <= 8;
        tens <= {8|0};
        carryout <= 0;
    end else if (!finished) begin
        units <= units == 9 ? 0 : units + {1|0};
        if (units == 9)
            tens <= tens == 9 ? 0 : tens + {1|2};
        if (tens == 9 && units == 9)
            carryout <= {1|0};
    end
end
assign finished = carryout && tens == 0 && units == 2;
""",
    'toggle': """
reg toggle, meta, sample, echo;
always @(posedge clock) begin
    if (reset) begin
        toggle <= 0;
        meta <= 0;
        sample <= 0;
        echo <= 0;
    end else begin
        if (start) toggle <= {~toggle|toggle};
        meta <= {toggle|echo};
        sample <= {meta|sample};
        echo <= {sample|1'b0};
    end
end
assign finished = echo;
""",
    'relaxation': """
reg [7:0] estimate;
wire [7:0] level, delta, step;
assign level = {48|47};
assign delta = {level - estimate|estimate};
assign step = delta >> {1|2};
always @(posedge clock) begin
    if (reset || start) estimate <= 0;
    else estimate <= {estimate + step|step};
end
assign finished = estimate == 47;
""",
    'service': """
reg [7:0] outstanding;
wire [7:0] enabled, choose, residual;
assign enabled = outstanding & {8'hff|8'h7f};
assign choose = enabled & (~enabled + {1'b1|1'b0});
assign residual = outstanding {& ~choose|^ enabled & 8'h0f};
always @(posedge clock) begin
    if (reset || start) outstanding <= 8'had;
    else outstanding <= {residual|outstanding & enabled};
end
assign finished = outstanding == 0;
""",
    'saturation': """
reg signed [8:0] sample_a, sample_b;
wire signed [8:0] sum, ceiling;
always @(posedge clock) begin
    if (reset || start) begin
        sample_a <= {96|16};
        sample_b <= {52|-52};
    end
end
assign sum = sample_a {+|-} sample_b;
assign ceiling = sum > 127 ? {127|126} : sum;
assign finished = ceiling == 127;
""",
    'permutation': """
reg [7:0] dataword;
wire [7:0] swap4, swap2, swap1;
always @(posedge clock)
    if (reset || start) dataword <= {8'hb2|8'hb3};
assign swap4 = {dataword[3:0],dataword[7:4]};
assign swap2 = {swap4[5:4],swap4[7:6],swap4[1:0],swap4[3:2]};
assign swap1 = {swap2[6],swap2[7],swap2[4],swap2[5],swap2[2],swap2[3],swap2[0],swap2[1]};
wire [7:0] check4, check2, check1;
assign check4 = {swap4|dataword};
assign check2 = {swap2|swap4};
assign check1 = {swap1|swap2};
assign finished = check4 == 8'h2b && check2 == 8'h8e && check1 == 8'h4d;
""",
    'extrema': """
reg [7:0] north, east, west, south;
always @(posedge clock) begin
    if (reset || start) begin
        north <= 13;
        east <= 26;
        west <= 31;
        south <= 6;
    end
end
wire [7:0] lower_a, lower_b, upper_a, upper_b;
assign lower_a = north {<|>} east ? north : east;
assign lower_b = west {<|>} south ? west : south;
assign upper_a = north {>|<} east ? north : east;
assign upper_b = west {>|<} south ? west : south;
assign finished = lower_a + lower_b == 19 && upper_a + upper_b == 57;
""",
}

SITE = re.compile(r'\{([^{}|\n]+)\|([^{}|\n]+)\}')
IDENT = re.compile(r"(?<!')\b[A-Za-z_]\w*\b")
RESERVED = set('module endmodule input output logic reg wire signed always posedge if else '
               'begin end assign'.split())
CHECKER = set('clk rst req busy aux count dut'.split())
LOADS = (6, 13, 27, 45)


def _render(lines, site):
    changes = [i for i, line in enumerate(lines) if SITE.search(line)]
    if len(changes) != 4 or any(len(SITE.findall(lines[i])) != 1 for i in changes):
        raise ValueError('one marked site required on each of four distinct lines')
    target = changes[site]
    fixed = [SITE.sub(r'\1', s) for s in lines]
    mutant = fixed.copy()
    mutant[target] = SITE.sub(r'\2', lines[target])
    return '\n'.join(mutant)+'\n', '\n'.join(fixed)+'\n', target+1


def circuit(family, site, anon):
    """Cross two checker protocols with connected and disconnected telemetry."""
    family_index = list(DESIGNS).index(family)
    cell = (site + family_index) % 4
    loop = cell % 2
    connected = cell >= 2
    fanout = LOADS[(site + 2*family_index) % 4]
    tb = fixture('prefix', loop, False)[2]
    lines = [
        'module engine(input logic clock,reset,start,output logic pending,telemetry);',
        'wire finished;',
        *DESIGNS[family].strip().splitlines(),
        'reg launched;',
        'always @(posedge clock) launched <= start;',
        'assign pending = launched || !finished;',
    ]
    taps = [f'observe{i}' for i in range(fanout)]
    for i, tap in enumerate(taps):
        src = 'pending' if connected and i % 3 == 0 else 'start'
        lines.append(f'wire {tap} = {src} ^ clock;')
    lines += ['assign telemetry = ^{' + ','.join(taps) + '};', 'endmodule']
    mutant, fixed, target = _render(lines, site)
    # Include identifiers from both versions so either side has the same bijection.
    names = (set(IDENT.findall(mutant + fixed)) - RESERVED) | CHECKER
    aliases = {}
    if anon:
        for name in sorted(names):
            aliases[name] = 'q' + sha256(f'panel/{family}/{site}/{name}'.encode()).hexdigest()[:12]
        if len(set(aliases.values())) != len(names):
            raise ValueError('alias collision')

    def rename(text):
        return IDENT.sub(lambda m: aliases.get(m[0], m[0]), text)

    return (rename(mutant), rename(fixed), rename(tb), target,
            rename('engine'), rename('telemetry'))


def generate(root):
    root.mkdir(mode=0o700)
    truth = {}
    for family in DESIGNS:
        for site in range(4):
            pair = f'{family}-{site}'
            for variant in ('plain', 'renamed'):
                n = sha256(f'panel/{pair}/{variant}'.encode()).hexdigest()[:24]
                rtl, fixed, tb, target, top, seed = circuit(family, site, variant == 'renamed')
                oracle = root/'oracle'/n
                for tag, design in [('mutant', rtl), ('corrected', fixed)]:
                    sim = run_sv(design, tb, oracle/tag)
                    log = sim['stdout'].splitlines()
                    expected = 'EXIT' if tag == 'corrected' else 'ERROR: bench.sv:11: WAIT_EXPIRED'
                    if (not sim['ok'] or log[:1] != [expected] or
                            (tag == 'mutant' and (len(log) < 2 or 'Time: 430 ' not in log[1]))):
                        raise ValueError((pair, variant, tag, sim))
                seal(root/'public'/n, rtl, top, seed,
                     'UVM_ERROR monitor.sv(11) @ 430 ns: env [TIMEOUT] WAIT_EXPIRED', checker=tb)
                truth[n] = dict(pair=pair, family=family, variant=variant, target=target,
                                set='panel', version=sim['version'],
                                corrected=digest(oracle/'corrected/design.sv'),
                                stimulus=digest(oracle/'mutant/bench.sv'))
    write(root/'truth.json', truth)
    write(root/'public/public.json', {n: digest(root/'public'/n/'challenge.json') for n in truth})


if __name__ == '__main__':
    generate(Path(sys.argv[1]))
