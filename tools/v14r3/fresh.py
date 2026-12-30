"""Evaluation-only collection of original RTL and external behavioral contracts.

A marker records the intended and faulty text on a single source line.
Only the rendered faulty program and public stimulus belong in a tool packet.
"""
from dataclasses import dataclass
from hashlib import sha256
from itertools import groupby
from random import Random
import re

from pyslang import syntax


@dataclass(frozen=True)
class Core:
    name: str
    input_bits: int
    output_bits: int
    clocked: bool
    text: str
    directed: tuple
    model: object


def _carrier(words):
    # Count enabled ticks only since the most recent synchronization command.
    start = max((i+1 for i,w in enumerate(words) if w & 16), default=0)
    tick = sum(bool(w & 32) for w in words[start:]) % 6
    return int((tick < (words[-1] & 7)) != bool(words[-1] & 8))


def _debounce(words):
    samples = [w & 1 for w in words if w & 2]
    result = 0
    for bit, run in groupby(samples):
        if len(list(run)) >= 3:
            result = bit
    return result


def _shadow(words):
    active = [0,0]
    pending = {}
    for word in words:
        if word & 2048:
            pending.clear()
        elif word & 1024:
            for lane, data in pending.items():
                active[lane] = data
            pending.clear()
        else:
            for lane in range(2):
                if word & (256 << lane):
                    pending[lane] = (word >> (4*lane)) & 15
    return active[0] + 16*active[1]


def _display(words):
    val = words[0]
    # Segments from most to least significant: a, b, c, d, e, f, g.
    digits = ('abcdef','bc','abdeg','abcdg','bcfg','acdfg','acdefg','abc',
              'abcdefg','abcdfg','abcefg','cdefg','adef','bcdeg','adefg','aefg')
    segments = digits[val & 15] if val & 16 else ''
    return sum(1 << (6-i) for i,s in enumerate('abcdefg')
               if (s in segments) != bool(val & 32))


def _pixel_distance(words):
    values = [(words[0] >> shift) & 15 for shift in range(0,32,4)]
    return sum(abs(a-b) for a,b in zip(values[:4], values[4:]))


def _byte_mask(words):
    word = words[0]
    size = (1,2,4,8)[(word >> 3) & 3]
    start = word & 7
    if word & 32 == 0:
        return 0
    return sum(2 ** i for i in range(start, start + size))


CORES = (
    Core('carrier', 6, 1, True, """module carrier(input clk, input rst, input [5:0] command, output light);
reg [2:0] phase;
wire enable = command[5];
wire sync = command[4];
wire invert = command[3];
wire [2:0] duty = command[2:0];
always @(posedge clk) begin
    if (rst || «sync¦!sync»)
        phase <= 0;
    else if («enable¦!enable») begin
        if (phase == «3'd5¦3'd6»)
            phase <= 0;
        else
            phase <= phase + «3'd1¦3'd2»;
    end
end
wire gate = phase «<¦<=» duty;
assign light = gate «^¦|» invert;
endmodule
""", ((0,), (9,), (33,), (35,17), (35,1), (34,)*6, (33,)*6,
      (32,32,32,32,32,32,1), (33,35,16,35), (40,41,42,43,44)), _carrier),
    Core('debounce', 2, 1, True, """module debounce(input clk, input rst, input [1:0] pin, output reg stable);
reg [1:0] streak;
wire sample = pin[0];
always @(posedge clk) begin
    if (rst) begin
        stable <= 0;
        streak <= 0;
    end else if («pin[1]¦pin[0]») begin
        if (sample «==¦!=» stable)
            streak <= «0¦1»;
        else if (streak == «2¦1») begin
            stable <= «sample¦stable»;
            streak <= 0;
        end else
            streak <= streak + «1¦2»;
    end
end
endmodule
""", ((3,), (3,3), (3,3,3), (2,3,3), (3,0,3,3), (3,2,3,3),
      (3,3,3,2,2), (3,3,3,2,2,2), (1,1,1,3), (3,3,3,2,3,2,2)), _debounce),
    Core('shadow', 12, 8, True, """module shadow(input clk, input rst, input [11:0] bus, output reg [7:0] visible);
reg [7:0] draft;
always @(posedge clk) begin
    if (rst) begin
        draft <= 0;
        visible <= 0;
    end else if («bus[11]¦bus[10]»)
        draft <= «visible¦0»;
    else if (bus[10])
        visible <= «draft¦bus[7:0]»;
    else begin
        if («bus[9]¦bus[8]»)
            draft[7:4] <= bus«[7:4]¦[3:0]»;
        if (bus[8])
            draft[3:0] <= «bus[3:0]¦draft[3:0]»;
    end
end
endmodule
""", ((0,), (0x32d,), (0x112,0x400), (0x230,0x400),
      (0x319,0x400,0x333,0x800,0x400), (0x336,0x801,0x400),
      (0x31b,0xc00,0x411), (0x1a3,0x2f0,0x400), (0x302,0x400,0x400)), _shadow),
    Core('display', 6, 7, False, """module display(input [5:0] mode, output [6:0] segments);
reg [6:0] glyph;
always @* begin
    case (mode[3:0])
        0: glyph = 7'h7e;
        1: glyph = «7'h30¦7'h70»;
        2: glyph = 7'h6d;
        3: glyph = 7'h79;
        4: glyph = 7'h33;
        5: glyph = 7'h5b;
        6: glyph = «7'h5f¦7'h5b»;
        7: glyph = 7'h70;
        8: glyph = 7'h7f;
        9: glyph = 7'h7b;
        10: glyph = 7'h77;
        11: glyph = 7'h1f;
        12: glyph = «7'h4e¦7'h4f»;
        13: glyph = 7'h3d;
        14: glyph = 7'h4f;
        default: glyph = «7'h47¦7'h07»;
    endcase
end
wire [6:0] enabled = mode«[4]¦[3]» ? glyph : 7'b0;
assign segments = mode[5] ? «~enabled¦~glyph» : enabled;
endmodule
""", tuple((i,) for i in range(16,48)), _display),
    Core('pixel_distance', 32, 6, False, """module magnitude(input [3:0] x, input [3:0] y, output [3:0] mag);
wire smaller = x «<¦>» y;
wire [3:0] forward = x «-¦+» y;
wire [3:0] backward = «y - x¦y»;
assign mag = smaller ? backward : forward;
endmodule

module pixel_distance(input [31:0] pixels, output [5:0] distance);
wire [3:0] d0,d1,d2,d3;
magnitude p0(pixels[3:0],pixels[19:16],d0);
magnitude p1(pixels[7:4],pixels«[23:20]¦[19:16]»,d1);
magnitude p2(pixels[11:8],pixels[27:24],d2);
magnitude p3(pixels[15:12],pixels[31:28],d3);
wire [4:0] left = d0 + «d1¦d2»;
wire [4:0] right = d2 + d3;
assign distance = left «+¦-» right;
endmodule
""", ((0,), (0xffffffff,), (0x0000ffff,), (0xf0000000,), (0x82828282,),
      (0x12341014,), (0x200054af,), (0x00000001,), (0x10000000,)), _pixel_distance),
    Core('byte_mask', 6, 16, False, """module byte_mask(input [5:0] request, output [15:0] lanes);
reg [7:0] template_bits;
always @* begin
    case (request[4:3])
        0: template_bits = «8'h01¦8'h03»;
        1: template_bits = «8'h03¦8'h01»;
        2: template_bits = «8'h0f¦8'hf0»;
        default: template_bits = «8'hff¦8'h7f»;
    endcase
end
wire [15:0] expanded = {8'b0,template_bits};
wire [15:0] shifted = expanded << «request[2:0]¦request[1:0]»;
assign lanes = «request[5]¦request[4]» ? shifted : 16'b0;
endmodule
""", tuple((i,) for i in range(0,64,2)), _byte_mask),
)

_SITE = re.compile(r'«([^¦»\n]+)¦([^«¦»\n]+)»')
SEED = 141303
VARIANTS = ('plain', 'renamed')


def _windows(core):
    """Two disjoint sets of complete stimulus windows, shared across sites."""
    used = set(core.directed)
    if len(used) != len(core.directed):
        raise ValueError('duplicate directed case')
    split = []
    for label in ('public', 'hidden'):
        windows = list(core.directed) if label == 'public' else []
        rng = Random(f'{SEED}:{core.name}:{label}')
        if core.name in ('byte_mask', 'display') and label == 'hidden':
            windows = [(i,) for i in range(64) if (i,) not in used]
        else:
            while len(windows) < 32:
                length = rng.randint(4,12) if core.clocked else 1
                words = tuple(rng.randrange(1 << core.input_bits) for _ in range(length))
                if words not in used:
                    windows.append(words)
                    used.add(words)
        split.append(tuple(windows))
    if set.intersection(*map(set, split)):
        raise ValueError('overlapping windows')
    return tuple(split)


def _identifiers(text):
    parsed = syntax.SyntaxTree.fromText(text)
    if parsed.diagnostics:
        raise ValueError('invalid template syntax')
    result = []

    def collect(token):
        if token.kind.name == 'Identifier' and token.rawText != 'tb':
            result.append((token.location.offset, token.rawText))

    parsed.root.visit(collect)
    return sorted(result, reverse=True)


def _alias(core, name):
    return 'n' + sha256(f'{SEED}/{core.name}/{name}'.encode()).hexdigest()[:12]


def _rename(core, source):
    for offset, name in _identifiers(source):
        source = source[:offset]+_alias(core,name)+source[offset+len(name):]
    return source


def _bench(core, windows):
    wires = 'clk, rst, word, answer' if core.clocked else 'word, answer'
    lines = ['module tb;', f'reg [{core.input_bits-1}:0] word;',
             f'wire [{core.output_bits-1}:0] answer;']
    if core.clocked:
        lines.append('reg clk=0, rst=0;')
    lines += [f'{core.name} dut({wires});', 'initial begin']
    for i, commands in enumerate(windows):
        if core.clocked:
            lines.append('rst=1; word=0; #5; clk=1; #5; clk=0; rst=0;')
        for word in commands:
            if not 0 <= word < (1 << core.input_bits):
                raise ValueError('input overflow')
            lines.append(f"word={core.input_bits}'d{word}; #5;")
            if core.clocked:
                lines.append('clk=1; #5; clk=0;')
        lines.append(f'$display("OBS %0d %b", {i}, answer);')
    lines += ['$finish(0);', 'end', 'endmodule']
    return '\n'.join(lines)+'\n'


def _renderings(core):
    """Prepare reference and stimuli without building any faulty program."""
    clean = _SITE.sub(r'\1',core.text)
    scenarios = _windows(core)
    benches = [_bench(core, windows) for windows in scenarios]
    expected = [[core.model(words) for words in windows] for windows in scenarios]
    output = clean.split('module '+core.name+'(',1)[1].split(');',1)[0].split()[-1]
    identifiers = {word for text in [clean,*benches] for _,word in _identifiers(text)}
    if len({_alias(core,word) for word in identifiers}) != len(identifiers):
        raise ValueError('identifier collision')
    for variant in VARIANTS:
        rewrite = (lambda text: _rename(core,text)) if variant == 'renamed' else (lambda text:text)
        rename = (lambda symbol: _alias(core,symbol)) if variant == 'renamed' else (lambda symbol:symbol)
        yield dict(family=core.name, variant=variant, top=rename(core.name), observe=rename(output),
                   clean=rewrite(clean), bench=rewrite(benches[0]), hidden_bench=rewrite(benches[1]),
                   expected=expected[0], hidden_expected=expected[1])


def cases():
    """Yield every registered position and rendering with evaluator-only metadata."""
    for core in CORES:
        lines = core.text.splitlines()
        marked = [i for i, line in enumerate(lines) if _SITE.search(line)]
        if len(marked) != len(_SITE.findall(core.text)) or len(marked) != 6:
            raise ValueError('expected six single-line sites')
        renderings = list(_renderings(core))
        for number, target in enumerate(marked):
            source = _SITE.sub(r'\1',core.text).splitlines()
            source[target] = _SITE.sub(r'\2',lines[target])
            mutant = '\n'.join(source)+'\n'
            for base in renderings:
                rtl = _rename(core,mutant) if base['variant']=='renamed' else mutant
                if [i for i,(a,b) in enumerate(zip(base['clean'].splitlines(),rtl.splitlines(),
                                                    strict=True)) if a!=b] != [target]:
                    raise ValueError('fault not confined to one line')
                yield dict(**base, pair=f'{core.name}-{number}', target=target+1, rtl=rtl)
