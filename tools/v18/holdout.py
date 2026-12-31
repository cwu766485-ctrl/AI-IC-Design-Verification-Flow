"""Evaluator for the V1.8 independent holdout. Never expose this module to solvers."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from random import Random
import re
import shutil
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import measure, packet

PRESELECTION = '6e51a38067a12807badc4d59b5db478f520db119598fada71d4186deec6d128d'
SIZES = {'public':128, 'private':192, 'stress':320}
# The first three code strings are the top-level module body and its two dependencies.
# Scenario zero has one erroneous site. Scenario one links faults in separate files.
DESIGNS = {
    'stuffing': (
        'Take a serial bit from the low bit of the left byte when command bit 0 is high. '
        'After five accepted ones, transmit one inserted zero instead of accepting data, '
        'even during idle. A transmitted zero toggles the line. Report the current '
        'consecutive-one count in bits 4:2, input-ready in bit 1 and line level in bit 0.',
        """wire ready, flip;
wire [2:0] count;
wire level;
stuff_gate encode(clk,rst,mode[0],left[0],ready,flip,count);
line_driver transmit(clk,rst,flip,level);
assign result = {11'b0,count,ready,level};""",
        """module stuff_gate(input clk,rst,valid,serial, output ready,flip, output reg [2:0] run);
assign ready = run != 5;
assign flip = !ready || (valid && !serial);
always @(posedge clk)
  if (rst || !ready) run <= 0;
  else if (valid) run <= serial ? run + 1 : 0;
endmodule""",
        """module line_driver(input clk,rst,flip, output reg level);
always @(posedge clk)
  if (rst) level <= 0;
  else if (flip) level <= ~level;
endmodule""",
        [[(1, 'run != 5', 'run != 4')],
         [(1, 'run + 1 : 0', 'run + 1 : run'), (2, 'if (flip)', 'if (!flip)')]]),
    'priority': (
        'Select the most significant one in the left byte, masking it bitwise '
        'with the right byte when command bit 1 is high. Return the selected one-hot '
        'bit in the high byte and the other eligible bits in the low byte.',
        """wire [7:0] filtered, chosen;
leading_bit decoder(mode[1],left,right,filtered,chosen);
residue split_u(filtered,chosen,result);""",
        """module leading_bit(input masked, input [7:0] vector,mask, output [7:0] filtered,chosen);
wire [7:0] lanes = vector;
assign filtered = masked ? lanes & mask : lanes;
wire [7:0] s1 = filtered | (filtered >> 1);
wire [7:0] s2 = s1 | (s1 >> 2);
wire [7:0] s3 = s2 | (s2 >> 4);
assign chosen = s3 ^ (s3 >> 1);
endmodule""",
        """module residue(input [7:0] filtered,chosen, output [15:0] data);
wire [7:0] remainder = filtered & ~chosen;
assign data = {chosen,remainder};
endmodule""",
        [[(1, 's3 ^ (s3 >> 1)', "filtered & (~filtered + 8'd1)")],
         [(1, 'lanes = vector;', 'lanes = {vector[3:0],vector[7:4]};'),
          (2, 'filtered & ~chosen', 'filtered & ~(chosen >> 1)')]]),
    'butterfly': (
        'Command bit 3 captures a permuted left byte. Each input bit at index i '
        'goes to index i XOR the low three command bits. Output the captured byte '
        'in the low byte and its bitwise complement in the high byte.',
        """wire [7:0] middle;
fine_shuffle first_stage(left,mode[1:0],middle);
coarse_shuffle second_stage(clk,rst,mode[3],mode[2],middle,result);""",
        """module fine_shuffle(input [7:0] value, input [1:0] select_bits, output [7:0] shuffled);
wire [7:0] pairs = ((value & 8'h55) << 1) | ((value & 8'haa) >> 1);
wire [7:0] first_pass = select_bits[0] ? pairs : value;
wire [7:0] quads = {first_pass[5:4],first_pass[7:6],first_pass[1:0],first_pass[3:2]};
assign shuffled = select_bits[1] ? quads : first_pass;
endmodule""",
        """module coarse_shuffle(input clk,rst,load,swap, input [7:0] middle, output [15:0] data);
reg [7:0] captured;
always @(posedge clk)
  if (rst) captured <= 0;
  else if (load) captured <= swap ? {middle[3:0],middle[7:4]} : middle;
assign data = {~captured,captured};
endmodule""",
        [[(1,'select_bits[0] ? pairs', 'select_bits[1] ? pairs')],
         [(1,'select_bits[1] ? quads', 'select_bits[0] ? quads'),
          (2,'swap ? {middle', '!swap ? {middle')]]),
    'decimal': (
        'Add both bytes as two unsigned packed decimal numbers with a carry-in on '
        'command bit 0. Each input digit lies between zero and nine. Return the '
        'three decimal digits of the sum as packed nibbles with zero extension.',
        """wire ripple, overflow;
wire [3:0] units,tens;
low_digit digit_a(left[3:0],right[3:0],mode[0],units,ripple);
high_digit digit_b(left[7:4],right[7:4],ripple,tens,overflow);
assign result = {7'd0,overflow,tens,units};""",
        """module low_digit(input [3:0] x,y, input carry, output [3:0] digit, output ripple);
wire [4:0] partial = x + y + carry;
assign ripple = partial >= 10;
assign digit = ripple ? partial - 10 : partial;
endmodule""",
        """module high_digit(input [3:0] a,b, input ripple, output [3:0] digit, output overflow);
wire [4:0] total = a + b + ripple;
assign overflow = total >= 10;
assign digit = overflow ? total - 10 : total;
endmodule""",
        [[(2, 'total >= 10', 'total > 10')],
         [(1,'partial >= 10','partial >= 9'), (2,'total - 10','total - 9')]]),
    'burst': (
        'When idle, command bit 0 starts a transfer at the left byte address with '
        'the right byte length. Present the maximal next chunk that does not cross '
        'a 16-byte page. Bit 1 accepts the chunk. Bit 2 cancels and clears state '
        'with highest priority. No same-edge restart on the last accepted chunk. '
        'Report the modulo-256 cursor in the high byte and the chunk length in '
        'the low byte. Retain the final cursor until another request or cancellation.',
        """wire [7:0] cursor,remaining;
wire [4:0] amount;
page_limit boundary(cursor,remaining,amount);
burst_state progress(clk,rst,mode,left,right,amount,cursor,remaining);
assign result = {cursor,3'b0,amount};""",
        """module page_limit(input [7:0] cursor,remaining, output [4:0] amount);
wire [4:0] capacity = 16 - cursor[3:0];
assign amount = remaining < capacity ? remaining[4:0] : capacity;
endmodule""",
        """module burst_state(input clk,rst, input [3:0] mode, input [7:0] addr,length,
                   input [4:0] amount, output reg [7:0] cursor,remaining);
always @(posedge clk)
  if (rst || mode[2]) begin cursor <= 0; remaining <= 0; end
  else if (remaining == 0) begin
    if (mode[0]) begin cursor <= addr; remaining <= length; end
  end else if (mode[1]) begin
    cursor <= cursor + amount;
    remaining <= remaining - amount;
  end
endmodule""",
        [[(2, 'else if (mode[1])', 'else if (!mode[1])')],
         [(1,'16 - cursor', '15 - cursor'), (2,'remaining - amount', 'remaining + amount')]]),
    'pending': (
        'Command bit 0 sets the pending bits selected by the left byte. '
        'Bit 1 clears the pending bits selected by the right byte. A simultaneous '
        'set wins. Bit 2 replaces the interrupt mask with the right byte. Report '
        'pending in the low byte. The high byte gives the unmasked pending bits '
        '(one in mask enables); when bit 3 is set reduce this byte to a nonzero flag.',
        """wire [7:0] pending;
pending_map store(clk,rst,mode,left,right,pending);
mask_port notify(clk,rst,mode,right,pending,result);""",
        """module pending_map(input clk,rst, input [3:0] mode, input [7:0] left,right,
                   output reg [7:0] pending);
wire [7:0] events = mode[0] ? left : 0;
wire [7:0] cleared = mode[1] ? right : 0;
always @(posedge clk)
  if (rst) pending <= 0;
  else pending <= (pending & ~cleared) | events;
endmodule""",
        """module mask_port(input clk,rst, input [3:0] mode, input [7:0] right,pending, output [15:0] result);
reg [7:0] mask;
always @(posedge clk)
  if (rst) mask <= 0;
  else if (mode[2]) mask <= right;
wire [7:0] active_bits = pending & mask;
wire [7:0] visible = mode[3] ? {7'd0,|active_bits} : active_bits;
assign result = {visible,pending};
endmodule""",
        [[(1, '(pending & ~cleared) | events', '(pending | events) & ~cleared')],
         [(1, 'mode[1] ? right', 'mode[1] ? left'), (2, 'pending & mask;', 'pending & ~mask;')]]),
}


def bcd(n):
    return (n//100)*256 + ((n//10)%10)*16 + n%10


def stimuli(family, side):
    rng = Random('new-design-18/' + family + '/' + side)
    rows = [(0,rng.randrange(16),rng.randrange(256),rng.randrange(256)) for _ in range(SIZES[side])]
    # Stimulus groups have distinct random portions, with directed corners
    # chosen for each functional specification. Stress also pulses reset.
    if side == 'stress':
        for i in range(112):
            rows[i] = (int(i%41==0), i%16,
                       (0,255,1,128,170,85,15)[i//16], (255,1,0,128,85,170)[i%6])
    step = {'public':35,'private':29,'stress':23}[side]
    for n, offset in enumerate(range(2, len(rows)-20, step)):
        burst = []
        if family=='stuffing':
            burst = [(1,1,0)]*8 + [(1,0,0), (0,1,0)] + [(1,1,0)]*5 + [(0,0,0)]
        elif family=='priority':
            burst = [(c, (1<<b)|1, 0x55|1<<b) for b in range(8) for c in (0,2)]
        elif family=='butterfly':
            burst = [(8+i, 1<<((n+i)%8), 0) for i in range(8)] + [(0,255,0)]
        elif family=='decimal':
            burst = [(1,49,50),(0,40,69),(0,99,99),(0,90,9),(1,99,0)]
        elif family=='burst':
            start = (13, 16, 255, 127, 0)[n%5]
            burst = [(4,0,0),(1,start,41)] + [(cmd,0,0) for cmd in (0,2,0,0,2,2,2,2,0)]
        elif family=='pending':
            burst = [(4,0,255),(3,127,127),(2,1,72),(11,9,1),(7,255,42),(2,0,255)]
        else:
            raise ValueError('unknown design')
        for j,item in enumerate(burst):
            rows[offset+j] = (0,*item)
    if family=='decimal':
        rows = [(r,c,bcd(x%100),bcd(y%100)) for r,c,x,y in rows]
    return rows


def oracle(family, rows):
    """Cycle semantics independent of the injected RTL and the solver."""
    require(family in DESIGNS,'unknown family')
    data = []
    a = b = 0
    for reset, command, left, right in rows:
        p,q,r,s = (bool(command & (1<<i)) for i in range(4))
        if reset:
            a = b = 0
        if family=='stuffing':
            if not reset:
                if a==5 or (p and not left%2):
                    a, b = 0, 1-b
                elif p:
                    a += 1
            answer = a*4 + int(a!=5)*2 + b
        elif family=='priority':
            bitmap = left & right if q else left
            high = (1 << (bitmap.bit_length()-1)) if bitmap else 0
            answer = high*256 + (bitmap-high)
        elif family=='butterfly':
            if not reset and s:
                a = sum(((left>>i)&1) << (i ^ (command%8)) for i in range(8))
            answer = (255-a)*256 + a
        elif family=='decimal':
            decimal = sum(10*(v//16) + v%16 for v in (left,right)) + p
            answer = bcd(decimal)
        elif family=='burst':
            if reset or r:
                a = b = 0
            elif not b:
                if p:
                    a, b = left, right
            elif q:
                length = min(b, 16 - a%16)
                a, b = (a+length)%256, b-length
            answer = a*256 + min(b, 16 - a%16)
        else:
            if not reset:
                if q:
                    a &= ~right
                if p:
                    a |= left
                if r:
                    b = right
            interrupts = (a & b)
            answer = a + 256*(int(bool(interrupts)) if s else interrupts)
        data.append(answer)
    return data


KEYWORDS = frozenset('module endmodule wire input output reg always posedge if else begin end assign'.split())
TOKEN = re.compile(r"(?<![A-Za-z0-9_'])[A-Za-z_][A-Za-z_0-9]*")


def sources(family, scenario):
    require(type(scenario) is int and scenario in (0,1),'invalid scenario')
    _, body, upstream, downstream, mutations = DESIGNS[family]
    header = (f'module {family}_device(input clk,rst, input [3:0] mode, '
              'input [7:0] left,right, output [15:0] result);')
    clean = [header+'\n'+body+'\nendmodule\n', upstream+'\n', downstream+'\n']
    faulty = clean.copy()
    edits = mutations[scenario]
    require(len({e[0] for e in edits})==len(edits)==scenario+1,'wrong mutation scope')
    for i, old, new in edits:
        require(clean[i].count(old)==1 and old!=new,'ambiguous mutation')
        faulty[i] = clean[i].replace(old,new)
    return clean, faulty


def aliases(family):
    clean = sources(family,0)[0]
    names = sorted(set(TOKEN.findall('\n'.join(clean))) - KEYWORDS)
    ids = list(range(len(names)))
    Random('aliases18/'+family).shuffle(ids)
    return dict(zip(names,(f'm{k:04}' for k in ids),strict=True))


def rename(text, mapping):
    return TOKEN.sub(lambda m:mapping.get(m[0],m[0]),text)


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
    pair = sha256(f'complex18/{family}/{scenario}'.encode()).hexdigest()[:12]
    uid = sha256((pair+variant).encode()).hexdigest()[:16]
    home = out / uid
    public = home / 'public'
    fixed = home / 'private/rtl'
    for folder in (public, fixed, home/'stress'):
        folder.mkdir(parents=True,mode=0o700)
    names = (['t04.sv','t72.sv','t18.sv'] if anonymous else
             [source.split()[1].split('(')[0]+'.sv' for source in clean])
    for i,name in enumerate(names):
        (public/name).write_text(rename(faulty[i],mapping))
        (fixed/name).write_text(rename(clean[i],mapping))
    top = rename(family+'_device',mapping)
    for side in SIZES:
        rows = stimuli(family,side)
        save(home/side/'case.json', dict(files=names, top=top, observe=rename('result',mapping),
                                         expected=oracle(family,rows)))
        (home/side/'bench.sv').write_text(bench(top,rows))
    spec = ('Ports in order are clock, active-high synchronous reset, 4-bit command, '
            'left byte, right byte and 16-bit result. State starts at zero and resets to zero. '
            'Sample after each rising edge. Zero extend all unsigned results. '+DESIGNS[family][0]+'\n')
    (home/'spec.md').write_text(spec)
    return dict(id=uid,pair=pair,family=family,variant=variant,scenario=scenario,
                sites=scenario+1,modules_changed=scenario+1,
                hashes={str(f.relative_to(home)):digest(f) for f in sorted(home.rglob('*')) if f.is_file()})


def inspect(root, sites):
    original = packet(root/'public')
    files = read(root/'public/case.json')['files']
    revisions = [('fault',{1,2}), ('clean',set())]
    if sites==2:
        revisions += [('only_a',{1}), ('only_b',{2})]
    checks = {}
    for side in SIZES:
        expected = read(root/side/'case.json')['expected']
        checked = {}
        for label, changed in revisions:
            with TemporaryDirectory() as tmp:
                path = Path(tmp)
                for f in ('bench.sv','case.json'):
                    shutil.copyfile(root/side/f,path/f)
                for i,name in enumerate(files):
                    source = root/'public' if i in changed else root/'private/rtl'
                    shutil.copyfile(source/name,path/name)
                measured,width = measure(path)
                bad = sum(a!=b for a,b in zip(measured,expected,strict=True))
                checked[label] = dict(width=width,errors=bad,observations=len(expected),
                                      digest=sha256(encoded(measured)).hexdigest())
        checks[side] = checked
    require(packet(root/'public')==original,'input drift')
    return checks


def lock(out):
    out.mkdir(parents=True,mode=0o700)
    rows = [create(out,family,i,anon) for family in DESIGNS for i in (0,1) for anon in (False,True)]
    require(len({r['id'] for r in rows})==24,'identity collision')
    save(out/'ids.json',sorted(r['id'] for r in rows))
    save(out/'lock.json',dict(preselection=PRESELECTION,generator=digest(Path(__file__)),rows=rows))
    print('sealed before simulation',digest(out/'lock.json'),flush=True)


def validate(checks):
    masked = []
    for side,size in SIZES.items():
        test = checks[side]
        if len({v['digest'] for v in test.values()}) < len(test):
            masked.append(side)
        for label,item in test.items():
            require(item['width']==16 and item['observations']==size and (item['errors']==0)==(label=='clean'),
                    'ineffective control stimulus')
    return masked


def precheck(out, pin, jobs):
    require(digest(out/'lock.json')==pin,'wrong manifest')
    locked = read(out/'lock.json')
    require(locked['generator']==digest(Path(__file__)) and locked['preselection']==PRESELECTION,
            'generator changed')
    rows = locked['rows']
    require(read(out/'ids.json')==sorted(r['id'] for r in rows),'ID set changed')
    def check(row):
        home = out/row['id']
        require(all(digest(home/f)==h for f,h in row['hashes'].items()),'fixture drift')
        return inspect(home,row['sites'])
    with ThreadPoolExecutor(max_workers=jobs) as workers:
        for row,result in zip(rows, workers.map(check,rows), strict=True):
            row['checked'] = result
    save(out/'manifest.json',rows)
    masked = {}
    for a,b in zip(rows[::2],rows[1::2],strict=True):
        require(a['pair']==b['pair'] and a['checked']==b['checked'],'rename drift')
        sides = validate(a['checked'])
        if sides:
            masked[a['pair']] = sides
    print('checked',len(rows),digest(out/'manifest.json'),'masked pairs',masked,flush=True)


if __name__=='__main__':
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
