"""Evaluator-only V1.7 paired circuits. No candidate, model or previous-answer imports."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import re
import shutil
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import measure, packet


# Each design has two independent fault scenarios. Within a scenario both
# substitutions are present, one in each interacting implementation module.
DESIGNS = {
    'elastic': (
        'One-slot queue. Bit 0 offers first, bit 1 consumes the current item. '
        'Support same-cycle replacement. Report ready in bit 9, full in bit 8 and data '
        'in bits 7:0. Empty slots store zero.',
        """wire full, ready, push, pop;
wire [7:0] data;
admission gate_u(cmd,full,ready,push,pop);
slot store_u(clk,rst,push,pop,first,second,full,data);
assign result = {6'b0,ready,full,data};""",
        """module admission(input [3:0] cmd, input full, output ready,push,pop);
assign ready = !full || cmd[1];
assign push = cmd[0] && ready;
assign pop = cmd[1] && full;
endmodule""",
        """module slot(input clk,rst,push,pop, input [7:0] first,second,
            output reg full, output reg [7:0] data);
always @(posedge clk)
  if (rst) begin full <= 0; data <= 0; end
  else begin
    if (push) full <= 1;
    else if (pop) full <= 0;
    if (push) data <= first;
    else if (pop) data <= 0;
  end
endmodule""",
        [(('!full || cmd[1]', '!full && cmd[1]'), ('data <= first;', 'data <= second;')),
         (('cmd[0] && ready', 'cmd[2] && ready'), ('if (pop) full', 'if (!pop) full'))]),
    'credits': (
        'Five initial credits. Bit 0 spends one if available. Bit 1 returns one '
        'if there is capacity after spending. Report the number of accepted spends '
        'modulo 256 in the high byte and the current balance in the low byte.',
        """wire [2:0] balance;
wire issue, give;
wire [7:0] accepted;
permit requests(cmd,balance,issue,give);
ledger tokens(clk,rst,issue,give,balance,accepted);
assign result = {accepted,5'd0,balance};""",
        """module permit(input [3:0] cmd, input [2:0] balance, output issue,give);
wire available = balance != 0;
assign issue = cmd[0] && available;
assign give = cmd[1] && (balance < 5 || issue);
endmodule""",
        """module ledger(input clk,rst,issue,give, output reg [2:0] balance, output reg [7:0] accepted);
always @(posedge clk)
  if (rst) begin balance <= 5; accepted <= 0; end
  else begin
    case ({issue,give})
      2'b10: balance <= balance - 1;
      2'b01: balance <= balance + 1;
      default: balance <= balance;
    endcase
    if (issue) accepted <= accepted + 1;
  end
endmodule""",
        [(('balance != 0', 'balance > 1'), ('accepted + 1', 'accepted - 1')),
         (('cmd[1] &&', 'cmd[3] &&'), ('balance - 1', 'balance - 2'))]),
    'packer': (
        'Build a byte from the high half of first and low half of second. '
        'Bit 1 swaps the nibbles. Bit 0 shifts that byte into the low end of a '
        'two-byte history. Bit 2 clears the history with priority over shifting.',
        """wire [7:0] assembled;
combine lanes(cmd,first,second,assembled);
history trail(clk,rst,cmd,assembled,result);""",
        """module combine(input [3:0] cmd, input [7:0] first,second, output [7:0] assembled);
wire [3:0] high_part = first[7:4];
wire [3:0] low_part = second[3:0];
assign assembled = cmd[1] ? {low_part,high_part} : {high_part,low_part};
endmodule""",
        """module history(input clk,rst, input [3:0] cmd, input [7:0] assembled, output reg [15:0] data);
always @(posedge clk)
  if (rst || cmd[2]) data <= 0;
  else if (cmd[0]) data <= {data[7:0],assembled};
endmodule""",
        [(('cmd[1] ?', '!cmd[1] ?'), ('data[7:0],assembled', 'data[15:8],assembled')),
         (('second[3:0]', 'first[3:0]'), ('rst || cmd[2]', 'rst || cmd[3]'))]),
    'integrator': (
        'On each bit 0 request, latch the unsigned product of both bytes. '
        'One cycle later add the product to the 16-bit accumulator, or subtract '
        'if bit 1 was set on the request. Bit 3 clears the accumulator in place '
        'of the retiring operation. New requests may overlap retirement.',
        """wire active,minus;
wire [15:0] product;
multiply intake(clk,rst,cmd,first,second,active,minus,product);
accumulate retire(clk,rst,cmd[3],active,minus,product,result);""",
        """module multiply(input clk,rst, input [3:0] cmd, input [7:0] first,second,
                output reg active,minus, output reg [15:0] product);
always @(posedge clk)
  if (rst) begin active <= 0; minus <= 0; product <= 0; end
  else begin
    active <= cmd[0];
    minus <= cmd[1];
    product <= first * second;
  end
endmodule""",
        """module accumulate(input clk,rst,flush,active,minus, input [15:0] product, output reg [15:0] total);
always @(posedge clk)
  if (rst || flush) total <= 0;
  else if (active) begin
    if (minus) total <= total - product;
    else total <= total + product;
  end
endmodule""",
        [(('first * second', 'first + second'), ('total - product', 'total + product')),
         (('minus <= cmd[1]', 'minus <= cmd[2]'), ('if (active)', 'if (!active)'))]),
    'scratchpad': (
        'Four byte registers. Bit 0 writes second to address first[1:0]. Bit 1 '
        'captures the previous contents of address first[3:2] in the low byte, '
        'and of the corresponding address in the opposite bank in the high byte. '
        'Bit 1 of a two-bit address is the bank. Hold read results when disabled.',
        """wire [1:0] wr,rd;
address indices(first,wr,rd);
banked bytes_u(clk,rst,cmd,wr,rd,second,result);""",
        """module address(input [7:0] first, output [1:0] wr,rd);
assign wr = first[1:0];
assign rd = first[3:2];
endmodule""",
        """module banked(input clk,rst, input [3:0] cmd, input [1:0] wr,rd,
              input [7:0] second, output reg [15:0] sample);
reg [7:0] mem [0:3];
always @(posedge clk)
  if (rst) begin
    mem[0] <= 0; mem[1] <= 0; mem[2] <= 0; mem[3] <= 0;
    sample <= 0;
  end else begin
    if (cmd[0]) mem[wr] <= second;
    if (cmd[1]) sample <= {mem[rd ^ 2'b10],mem[rd]};
  end
endmodule""",
        [(('first[1:0]', 'first[2:1]'), ("rd ^ 2'b10", "rd ^ 2'b01")),
         (('first[3:2]', 'first[5:4]'), ('if (cmd[0])', 'if (cmd[3])'))]),
    'roundrobin': (
        'Bits 0 and 1 request service from clients A and B respectively. Bit 2 '
        'accepts the grant. Start with A preferred, then prefer the opposite '
        'of the last accepted client. Report modulo-256 accepted counts for B '
        'and A in the upper and lower byte respectively.',
        """wire favor_b, grant_a, grant_b;
resolve winner(cmd,favor_b,grant_a,grant_b);
account counters(clk,rst,cmd[2],grant_a,grant_b,favor_b,result);""",
        """module resolve(input [3:0] cmd, input favor_b, output grant_a,grant_b);
assign grant_a = cmd[0] && (!cmd[1] || !favor_b);
assign grant_b = cmd[1] && (!cmd[0] || favor_b);
endmodule""",
        """module account(input clk,rst,accept,grant_a,grant_b, output reg favor_b, output [15:0] counts);
reg [7:0] served_a, served_b;
always @(posedge clk)
  if (rst) begin favor_b <= 0; served_a <= 0; served_b <= 0; end
  else if (accept) begin
    if (grant_a || grant_b) favor_b <= grant_a;
    if (grant_a) served_a <= served_a + 1;
    if (grant_b) served_b <= served_b + 1;
  end
assign counts = {served_b,served_a};
endmodule""",
        [(('!cmd[1] || !favor_b', '!cmd[1] && !favor_b'), ('if (accept)', 'if (!accept)')),
         (('cmd[1] && (!cmd[0]', 'cmd[3] && (!cmd[0]'), ('favor_b <= grant_a;', 'favor_b <= grant_b;'))]),
    'contrast': (
        'While bit 3 is low, register both input bytes in increasing order. '
        'Report their rounded-down arithmetic mean in the high byte and '
        'their absolute difference multiplied by four, saturated to 255, in the low byte.',
        """wire [7:0] low_value,high_value;
compare sorter(clk,rst,cmd,first,second,low_value,high_value);
display_level pixels(low_value,high_value,result);""",
        """module compare(input clk,rst, input [3:0] cmd, input [7:0] first,second,
               output reg [7:0] low_value,high_value);
always @(posedge clk)
  if (rst) begin low_value <= 0; high_value <= 0; end
  else if (!cmd[3]) begin
    low_value <= first < second ? first : second;
    high_value <= first < second ? second : first;
  end
endmodule""",
        """module display_level(input [7:0] low_value,high_value, output [15:0] pixels);
wire [7:0] difference = high_value - low_value;
wire [8:0] sum = high_value + low_value;
wire [7:0] scaled = difference >= 64 ? 8'hff : difference << 2;
assign pixels = {sum[8:1],scaled};
endmodule""",
        [(('first < second ? second', 'first > second ? second'), ('difference << 2', 'difference << 1')),
         (('!cmd[3]', 'cmd[3]'), ('sum[8:1]', 'sum[7:0]'))]),
    'watchdog': (
        'Bit 2 cancels the timeout. Otherwise bit 0 loads one plus the low '
        'nibble of first, or bit 1 ticks the active timer if not loading. '
        'The transition to zero raises an alarm and increments the high byte '
        'modulo 256. Bit 3 or cancellation clears the alarm unless there is '
        'a new expiry. Report alarm on bit 7 and remaining ticks on bits 4:0.',
        """wire [4:0] remaining;
wire expired, alarm;
wire [7:0] events;
countdown timer(clk,rst,cmd,first,remaining,expired);
interrupt notify_u(clk,rst,cmd,expired,events,alarm);
assign result = {events,alarm,2'b0,remaining};""",
        """module countdown(input clk,rst, input [3:0] cmd, input [7:0] first,
                 output reg [4:0] remaining, output expired);
assign expired = !cmd[2] && !cmd[0] && cmd[1] && remaining == 1;
always @(posedge clk)
  if (rst || cmd[2]) remaining <= 0;
  else if (cmd[0]) remaining <= first[3:0] + 1;
  else if (cmd[1] && remaining != 0) remaining <= remaining - 1;
endmodule""",
        """module interrupt(input clk,rst, input [3:0] cmd, input expired,
                 output reg [7:0] events, output reg alarm);
always @(posedge clk)
  if (rst) begin alarm <= 0; events <= 0; end
  else begin
    if (expired) events <= events + 1;
    if (expired) alarm <= 1;
    else if (cmd[2] || cmd[3]) alarm <= 0;
  end
endmodule""",
        [(('first[3:0] + 1', 'first[3:0] + 2'), ('events + 1', 'events + 2')),
         (('remaining == 1', 'remaining == 2'), ('cmd[2] || cmd[3]', 'cmd[2] && cmd[3]'))]),
}


SIDES = ('public', 'private', 'stress')
KEYWORDS = frozenset('module endmodule wire input output reg always posedge if else begin end case endcase default assign'.split())
TOKEN = re.compile(r"(?<![A-Za-z0-9_'])[A-Za-z_][A-Za-z_0-9]*")


def stimuli(family, side):
    require(family in DESIGNS and side in SIDES, 'unknown case')
    rng = Random('transfer17/' + family + '/' + side)
    count = dict(public=144, private=192, stress=320)[side]
    # All fixtures exercise draining/refilling, ties, holds and consecutive updates.
    # Command and byte patterns between these runs use unrelated random seeds.
    rows = [(0, rng.randrange(16), rng.randrange(256), rng.randrange(256)) for _ in range(count)]
    for offset in range(1 + SIDES.index(side)*3, count-36, 53):
        commands = [1]*7 + [2]*9 + [3,7,7,7,4,5,6,0,1,2,2,2,8,1,2,0,4,3]
        for j, command in enumerate(commands):
            u = [1, 63, 64, 255, 15, 0, 128, 3][j % 8]
            rows[offset+j] = (0, command, u, rng.randrange(256))
    if side == 'stress':
        for j in range(160):
            rows[j] = (int(j % 79 == 0), (j//5) % 16, [0,255,1,64,128][j%5],
                       [255,0,65,1,127][j%5])
        for j in (201, 255, 312):
            rows[j] = (1, 15, 255, 255)
    return rows


def oracle(family, rows):
    """Independent arithmetic/transaction model sampled after every rising edge."""
    require(family in DESIGNS, 'unknown family')
    a = b = c = 0
    memory = [0] * 4
    if family == 'credits':
        a = 5
    values = []
    for reset, command, x, y in rows:
        p, q, r, s = [bool(command & (1 << i)) for i in range(4)]
        if reset:
            a, b, c = (5 if family == 'credits' else 0), 0, 0
            memory = [0] * 4
            value = {'credits': 5, 'elastic': 512}.get(family, 0)
        elif family == 'elastic':
            if q:
                a = b = 0
            if p and not a:
                a, b = 1, x
            value = (int(not a or q) << 9) | (a << 8) | b
        elif family == 'credits':
            if p and a:
                a, b = a-1, (b+1) % 256
            a = min(5, a+int(q))
            value = b*256 + a
        elif family == 'packer':
            if r:
                a = 0
            elif p:
                byte = (y % 16)*16 + x//16 if q else (x//16)*16 + y % 16
                a = 256*(a % 256) + byte
            value = a
        elif family == 'integrator':
            a = 0 if s else (a+b) % 65536
            b = x*y*(-1 if q else 1) if p else 0
            value = a
        elif family == 'scratchpad':
            if q:
                rd = (x//4) % 4
                a = memory[rd] + 256*memory[(rd+2) % 4]
            if p:
                memory[x % 4] = y
            value = a
        elif family == 'roundrobin':
            if r and (p or q):
                if p and (not q or not c):
                    a, c = (a+1) % 256, 1
                else:
                    b, c = (b+1) % 256, 0
            value = a + b*256
        elif family == 'contrast':
            if not s:
                a = ((x+y)//2)*256 + min(255, 4*abs(x-y))
            value = a
        elif family == 'watchdog':
            if r or s:
                b = 0
            if r:
                a = 0
            elif p:
                a = x % 16 + 1
            elif q and a:
                a -= 1
                if not a:
                    b, c = 1, (c+1) % 256
            value = c*256 + b*128 + a
        values.append(value)
    return values


def sources(family, scenario):
    spec, body, upstream, downstream, mutations = DESIGNS[family]
    header = f'module {family}_top(input clk,rst, input [3:0] cmd, input [7:0] first,second, output [15:0] result);'
    clean = [header + '\n' + body + '\nendmodule\n', upstream+'\n', downstream+'\n']
    faulty = clean.copy()
    for i, (old,new) in enumerate(mutations[scenario], 1):
        require(clean[i].count(old)==1 and old != new, 'ambiguous mutation')
        faulty[i] = clean[i].replace(old,new)
    return clean, faulty


def aliases(family):
    clean = sources(family, 0)[0]
    names = sorted(set(TOKEN.findall('\n'.join(clean))) - KEYWORDS)
    ids = list(range(len(names)))
    Random('rename17/' + family).shuffle(ids)
    return dict(zip(names, (f'z{k:04}' for k in ids), strict=True))


def rename(text, mapping):
    return TOKEN.sub(lambda m: mapping.get(m[0],m[0]), text)


def bench(top, rows):
    code = ['module tb;', 'reg clk=0,r=1; reg [3:0] ctrl; reg [7:0] a,b; wire [15:0] z; integer i;',
            f'{top} dut(clk,r,ctrl,a,b,z);', 'initial begin ctrl=0; a=0; b=0; i=0; #2 clk=1; #2 clk=0;']
    for rst,cmd,x,y in rows:
        code.append(f'r={rst}; ctrl={cmd}; a={x}; b={y}; #2 clk=1; #2 $display("OBS %0d %b",i,z); clk=0; i=i+1;')
    return '\n'.join(code + ['end','endmodule',''])


def create(out, family, scenario, anonymous):
    clean, faulty = sources(family, scenario)
    mapping = aliases(family) if anonymous else {}
    variant = 'anonymous' if anonymous else 'named'
    pair = sha256(f'complex17/{family}/{scenario}'.encode()).hexdigest()[:12]
    uid = sha256((pair + variant).encode()).hexdigest()[:16]
    home = out / uid
    public = home / 'public'
    fixed = home / 'private/rtl'
    for folder in (public, fixed, home/'stress'):
        folder.mkdir(parents=True, mode=0o700)
    names = (['z7.sv','z3.sv','z1.sv'] if anonymous else
             [source.split()[1].split('(')[0]+'.sv' for source in clean])
    for i,name in enumerate(names):
        (public/name).write_text(rename(faulty[i], mapping))
        (fixed/name).write_text(rename(clean[i], mapping))
    top = rename(family+'_top', mapping)
    for side in SIDES:
        rows = stimuli(family, side)
        save(home/side/'case.json', dict(files=names, top=top, observe=rename('result',mapping),
                                         expected=oracle(family, rows)))
        (home/side/'bench.sv').write_text(bench(top,rows))
    spec = ('Port order is clock, synchronous high reset, 4-bit command, first and second '
            'unsigned bytes and unsigned 16-bit result. Begin with a reset. Sample after '
            'each rising edge. State resets to zero unless specified. '+DESIGNS[family][0]+'\n')
    (home/'spec.md').write_text(spec)
    return dict(id=uid, pair=pair, family=family, variant=variant, scenario=scenario, sites=2,
                modules_changed=2, hashes={str(f.relative_to(home)):digest(f)
                                           for f in sorted(home.rglob('*')) if f.is_file()})


def inspect(root):
    original = packet(root/'public')
    files = read(root/'public/case.json')['files']
    checks = {}
    for side in SIDES:
        expected = read(root/side/'case.json')['expected']
        checked = {}
        for label, changed in [('fault',{1,2}), ('clean',set()), ('only_a',{1}), ('only_b',{2})]:
            with TemporaryDirectory() as tmp:
                path = Path(tmp)
                for f in ('bench.sv','case.json'):
                    shutil.copyfile(root/side/f,path/f)
                for i, name in enumerate(files):
                    source = root/'public' if i in changed else root/'private/rtl'
                    shutil.copyfile(source/name,path/name)
                measured, width = measure(path)
                bad = sum(a!=b for a,b in zip(measured,expected,strict=True))
                checked[label] = dict(width=width, errors=bad, observations=len(expected),
                                      digest=sha256(encoded(measured)).hexdigest())
        checks[side] = checked
    require(packet(root/'public') == original, 'input drift')
    return checks


def lock(out):
    out.mkdir(parents=True,mode=0o700)
    rows = [create(out,family,i,anon) for family in DESIGNS for i in (0,1) for anon in (False,True)]
    require(len({r['id'] for r in rows})==32, 'identity collision')
    save(out/'ids.json', sorted(r['id'] for r in rows))
    save(out/'lock.json', dict(generator=digest(Path(__file__)), rows=rows))
    print('sealed before simulation', digest(out/'lock.json'), flush=True)


def validate(checks):
    for side in SIDES:
        test = checks[side]
        require(len({v['digest'] for v in test.values()}) == 4, 'indistinguishable faults')
        for label in ('clean','fault','only_a','only_b'):
            item = test[label]
            require(item['width']==16 and (item['errors']==0)==(label=='clean'), 'ineffective stimulus')


def precheck(out, pin, jobs):
    require(digest(out/'lock.json')==pin, 'wrong manifest')
    locked = read(out/'lock.json')
    require(locked['generator']==digest(Path(__file__)), 'generator changed')
    rows = locked['rows']
    require(read(out/'ids.json')==sorted(r['id'] for r in rows), 'ID set changed')
    def check(row):
        home = out/row['id']
        require(all(digest(home/f)==h for f,h in row['hashes'].items()), 'fixture drift')
        return inspect(home)
    with ThreadPoolExecutor(max_workers=jobs) as workers:
        for row, result in zip(rows, workers.map(check,rows), strict=True):
            row['checked'] = result
    save(out/'manifest.json', rows)
    for a,b in zip(rows[::2],rows[1::2],strict=True):
        require(a['pair']==b['pair'] and a['checked']==b['checked'], 'rename drift')
        validate(a['checked'])
    print('checked',len(rows),digest(out/'manifest.json'),flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=['lock','precheck'])
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--pin')
    parser.add_argument('--jobs',type=int,choices=range(1,9),default=4)
    args=parser.parse_args()
    if args.stage=='lock':
        lock(args.out)
    else:
        precheck(args.out,args.pin,args.jobs)
