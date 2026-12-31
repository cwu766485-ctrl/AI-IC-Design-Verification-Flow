"""Isolated evaluation fixtures for transfer stress. Never import during inference."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import re
import shutil
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import packet, measure
from tools.v14r5.brief import bind

# Each pair of strings is one independently mutated source line.
DESIGNS = {
    'debouncer': (
        'On enabled edges integrate the low input bit by one, saturating the count at 0 and 7. '
        'Set a latch at 7, clear it at 0, otherwise hold. Report latch in bit 3 and count in bits 2:0.',
        [
            'reg [2:0] level;',
            'reg filtered;',
            ('wire rise = payload[0];', 'wire rise = payload[1];'),
            ('wire [2:0] higher = level == 7 ? level : level + 1;', 'wire [2:0] higher = level == 6 ? level : level + 1;'),
            ('wire [2:0] lower = level == 0 ? level : level - 1;', 'wire [2:0] lower = level == 0 ? level : level + 1;'),
            'wire [2:0] adjusted = rise ? higher : lower;',
            'always @(posedge tick)',
            '  if (clear) begin level <= 0; filtered <= 0; end',
            '  else if (enable) begin',
            '    level <= adjusted;',
            ('    if (adjusted == 7) filtered <= 1;', '    if (level == 7) filtered <= 1;'),
            '    else if (adjusted == 0) filtered <= 0;',
            '  end',
            'assign result = {filtered,level};',
        ]),
    'raster': (
        'An enabled edge advances one pixel in a 5-column by 7-row raster. Row stride is 13 bytes. '
        'Wrap to pixel zero at the end of a frame. Report the current byte offset.',
        [
            'reg [2:0] column, scanline;',
            ('wire edge_x = column == 4;', 'wire edge_x = column == 5;'),
            ('wire edge_y = scanline == 6;', 'wire edge_y = scanline == 5;'),
            'always @(posedge tick)',
            '  if (clear) begin column <= 0; scanline <= 0; end',
            '  else if (enable) begin',
            '    column <= edge_x ? 0 : column + 1;',
            ('    if (edge_x) scanline <= edge_y ? 0 : scanline + 1;',
             '    if (!edge_x) scanline <= edge_y ? 0 : scanline + 1;'),
            '  end',
            ('wire [7:0] base = 13 * scanline;', 'wire [7:0] base = 12 * scanline;'),
            'assign result = base + column;',
        ]),
    'event_capture': (
        'Tick a free-running modulo-256 timestamp from zero. On each enabled rising edge of the low '
        'data bit, capture the timestamp from before the increment. Track the previous level even when disabled.',
        [
            'reg [7:0] stamp, saved;',
            'reg previous;',
            ('wire fire = enable && payload[0] && !previous;', 'wire fire = enable && payload[0] && previous;'),
            'always @(posedge tick)',
            '  if (clear) begin stamp <= 0; saved <= 0; previous <= 0; end',
            '  else begin',
            ('    stamp <= stamp + 1;', '    stamp <= stamp + 2;'),
            ('    previous <= payload[0];', '    if (enable) previous <= payload[0];'),
            ('    if (fire) saved <= stamp;', '    if (fire) saved <= stamp + 1;'),
            '  end',
            'assign result = saved;',
        ]),
    'pwm': (
        'Each enabled edge advances a modulo-16 carrier. When it wraps, load the duty setting from the '
        'upper nibble of data. Report whether the current carrier is strictly below the setting.',
        [
            'reg [3:0] carrier, duty;',
            ('wire reload = carrier == 15;', 'wire reload = carrier == 14;'),
            'always @(posedge tick)',
            '  if (clear) begin carrier <= 0; duty <= 0; end',
            '  else if (enable) begin',
            ('    carrier <= carrier + 1;', '    carrier <= carrier + 2;'),
            ('    if (reload) duty <= payload[7:4];', '    if (reload) duty <= payload[3:0];'),
            '  end',
            ('assign result = carrier < duty;', 'assign result = carrier <= duty;'),
        ]),
    'gray_position': (
        'Decode the entire eight-bit reflected Gray position to unsigned binary. Capture it on enabled '
        'edges and hold the last reading otherwise.',
        [
            ('wire [7:0] half = payload ^ (payload >> 4);', 'wire [7:0] half = payload ^ (payload >> 3);'),
            ('wire [7:0] quarter = half ^ (half >> 2);', 'wire [7:0] quarter = half | (half >> 2);'),
            ('wire [7:0] decoded = quarter ^ (quarter >> 1);', 'wire [7:0] decoded = quarter ^ (quarter << 1);'),
            'reg [7:0] reading;',
            'always @(posedge tick)',
            '  if (clear) reading <= 0;',
            ('  else if (enable) reading <= decoded;', '  else if (!enable) reading <= decoded;'),
            'assign result = reading;',
        ]),
    'commutator': (
        'Enabled steps cycle through coil patterns 3, 6, 12, 9, starting at 3. Input bit 7 requests '
        'reverse stepping. Report the current pattern in the low nibble.',
        [
            'reg [1:0] phase;',
            ('wire backwards = payload[7];', 'wire backwards = payload[6];'),
            'always @(posedge tick)',
            '  if (clear) phase <= 0;',
            ('  else if (enable) phase <= backwards ? phase - 1 : phase + 1;',
             '  else if (enable) phase <= backwards ? phase - 1 : phase + 2;'),
            'reg [3:0] drive;',
            'always @* case (phase)',
            "  0: drive = 4'h3;",
            ("  1: drive = 4'h6;", "  1: drive = 4'h5;"),
            "  2: drive = 4'hc;",
            ("  default: drive = 4'h9;", "  default: drive = 4'h8;"),
            'endcase',
            'assign result = drive;',
        ])
}


def inputs(family, extra):
    rng = Random('independent-161/'+family+('/second' if extra else '/first'))
    rows = [(rng.randrange(4)!=0, rng.randrange(256)) for _ in range(160)]
    if family=='debouncer':
        for i in range(12 if extra else 7, 130, 25):
            for k in range(9):
                rows[i+k]=(True,rows[i+k][1] | 1)
    return [(int(e),d) for e,d in rows]


def expected(family, rows):
    a=b=0
    result=[]
    for i,(en,d) in enumerate(rows):
        if family=='debouncer':
            if en:
                a=max(0,min(7,a+(1 if d&1 else -1)))
                if a in (0,7):
                    b=int(a==7)
            y=a+8*b
        elif family=='raster':
            a=(a+en)%35
            y=13*(a//5)+a%5
        elif family=='event_capture':
            if en and d&1 and not a:
                b=i%256
            a=d&1
            y=b
        elif family=='pwm':
            if en:
                a=(a+1)%16
                if not a:
                    b=d//16
            y=int(a<b)
        elif family=='gray_position':
            if en:
                a=0
                while d:
                    a ^= d
                    d >>= 1
            y=a
        elif family=='commutator':
            a=(a+en*(-1 if d&128 else 1))%4
            y=(3,6,12,9)[a]
        else:
            raise ValueError('unknown design')
        result.append(y)
    return result


TOP = """module assembly(input tick, clear, enable, input [7:0] payload,
                output [7:0] reading_out, output [15:0] diagnostic);
wire [7:0] raw_result;
engine path_u(tick,clear,enable,payload,raw_result);
assign reading_out = raw_result;
histogram stats_u(tick,clear,enable,payload,diagnostic);
endmodule
"""
HEAD = """module engine(input tick, clear, enable, input [7:0] payload, output [7:0] result);
"""


def histogram(n):
    lines=['module histogram(input tick, clear, enable, input [7:0] payload, output reg [15:0] count);']
    for j in range(n):
        lines += [f'reg [15:0] bin_{j};',
                  'always @(posedge tick)',
                  f'  if (clear) bin_{j} <= 0;',
                  f"  else if (enable && payload == 8'd{j}) bin_{j} <= bin_{j} + 1;"]
    lines += ['always @* case (payload)']
    lines += [f"  8'd{j}: count = bin_{j};" for j in range(n)]
    return '\n'.join(lines+['  default: count = 0;', 'endcase','endmodule',''])


def rtl(family, site):
    body=DESIGNS[family][1]
    positions=[i for i,s in enumerate(body) if isinstance(s,tuple)]
    require(len(positions)==4 and site in range(4),'invalid site')
    def make(rev):
        return HEAD+'\n'.join((s[1] if rev and i==positions[site] else s[0])
                                 if isinstance(s,tuple) else s for i,s in enumerate(body))+'\nendmodule\n'
    bank=histogram(144 if list(DESIGNS).index(family)%2 else 8)
    return [TOP,make(False),bank],[TOP,make(True),bank],positions[site]+2


WORDS=set('module input wire reg output assign always posedge if else begin end case endcase default endmodule'.split())
TOKEN=re.compile(r"(?<![A-Za-z0-9_'])[A-Za-z_][A-Za-z_0-9]*")


def aliases(text, family):
    symbols=sorted(set(TOKEN.findall(text))-WORDS)
    ids=list(range(len(symbols)))
    Random('alias-161/'+family).shuffle(ids)
    return dict(zip(symbols,(f'n{i:04}' for i in ids),strict=True))


def rename(text,mapping):
    return TOKEN.sub(lambda match:mapping.get(match[0],match[0]),text)


def testbench(top,rows):
    lines=['module tb;', 'reg c=0,r=1,en; reg [7:0] d; wire [7:0] y; wire [15:0] diag; integer i;',
           f'{top} dut(c,r,en,d,y,diag);', 'initial begin en=0; d=0; #2 c=1; #2 c=0; r=0; i=0;']
    for en,d in rows:
        lines.append(f'  en={en}; d={d}; #2 c=1; #2 $display("OBS %0d %b",i,y); c=0; i=i+1;')
    return '\n'.join(lines+['  end','endmodule',''])


def create(out, family, site, anon):
    versions=rtl(family,site)
    pair=sha256(f'mechanisms/v1/{family}/{site}'.encode()).hexdigest()[:12]
    variant='anonymous' if anon else 'named'
    uid=sha256((variant+pair).encode()).hexdigest()[:16]
    root=out/uid
    mapping=aliases(''.join(versions[0]),family) if anon else {}
    filenames=['u2.sv','u0.sv','u1.sv'] if anon else ['assembly.sv','engine.sv','histogram.sv']
    top,observe=[mapping.get(k,k) for k in ('assembly','reading_out')]
    for side in ('public','private'):
        extra=side=='private'
        folder=root/side
        dest=folder/'rtl' if extra else folder
        dest.mkdir(mode=0o700,parents=True)
        for file,source in zip(filenames, versions[0 if extra else 1],strict=True):
            (dest/file).write_text(rename(source,mapping))
        rows=inputs(family,extra)
        save(folder/'case.json',dict(top=top,files=filenames,observe=observe,expected=expected(family,rows)))
        (folder/'bench.sv').write_text(testbench(top,rows))
    spec=('Ports in order are clock, active-high synchronous reset, enable, eight-bit input, '
          'eight-bit result and independent sixteen-bit diagnostic readout. After reset all internal '
          'state starts at zero. Sample after each rising edge. Zero extend unsigned results. '
          'Do not change the diagnostic histogram. '+DESIGNS[family][0]+'\n')
    (root/'spec.md').write_text(spec)
    return dict(id=uid,pair=pair,family=family,variant=variant,file=filenames[1],line=versions[2],
                rtl_bytes=sum((root/'public'/n).stat().st_size for n in filenames))


def inspect(root):
    source=root/'public'
    original=packet(source)
    bind(source.resolve(),read(source/'case.json'))
    checked={}
    for group in ('public','private'):
        multiple={}
        expected_values=read(root/group/'case.json')['expected']
        for clean in (False,True):
            with TemporaryDirectory() as tmp:
                path=Path(tmp)/'copy'
                path.mkdir()
                for n in ('bench.sv','case.json'):
                    shutil.copyfile(root/group/n,path/n)
                for n in read(path/'case.json')['files']:
                    shutil.copyfile((root/'private/rtl' if clean else source)/n,path/n)
                values,width=measure(path)
                bad=sum(a!=b for a,b in zip(expected_values,values,strict=True))
                require(width==8 and (bad==0)==clean, 'non-discriminating stimuli')
                multiple['clean' if clean else 'fault']=dict(
                    observations=len(values), errors=bad, digest=sha256(encoded(values)).hexdigest())
        checked[group]=multiple
    require(original==packet(source),'input drift')
    return checked


def generate(out,jobs=4):
    out.mkdir(mode=0o700,parents=True)
    rows=[create(out,fam,k,anon) for fam in DESIGNS for k in range(4) for anon in (False,True)]
    with ThreadPoolExecutor(max_workers=jobs) as executor:
        results=list(executor.map(inspect,[out/r['id'] for r in rows]))
    for r,checked in zip(rows,results,strict=True):
        r['checked']=checked
    for a,b in zip(rows[::2],rows[1::2],strict=True):
        require(a['pair']==b['pair'] and a['checked']==b['checked'],'non-equivalent pair')
    require(len({r['id'] for r in rows})==48,'ID collision')
    save(out/'manifest.json',rows)
    save(out/'ids.json',sorted(r['id'] for r in rows))
    print(json.dumps(dict(samples=len(rows),large=sum(r['rtl_bytes']>18000 for r in rows),
                          seal=sha256((out/'manifest.json').read_bytes()).hexdigest())))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--jobs',type=int,default=4,choices=range(1,9))
    args=parser.parse_args()
    generate(args.out,args.jobs)
