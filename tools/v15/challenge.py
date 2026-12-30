"""Evaluation only. Build paired RTL challenges without reading predictions or old cases.

Each device advances in parallel. The address selects which result is observed,
so all four devices are real dependencies. A separate activity monitor exercises
off-path logic. Oracle values come from the Python state transitions below.
"""
from hashlib import sha256
import json
from pathlib import Path
import random
import re
import string

SEED = 0x15A77
CYCLES = 192

# Each literal replacement has exactly one match and is applied to a fresh copy.
# No markers or reference internals appear in the generated inputs.
UNITS = {
    'arbiter': (
        'Round-robin requests cmd[3:0], starting at position zero. Grant the first '
        'request in increasing circular order. On cmd[4] accept, advance beyond '
        'the winner. Return the one-hot grant for the current position.',
        """reg [1:0] cursor;
reg [1:0] choice;
reg [3:0] grants;
integer step;
always @* begin
    grants = 0;
    choice = cursor;
    for (step=0; step<4; step=step+1) begin
        if (cmd[(cursor+step)%4] && grants==0) begin
            choice = (cursor+step)%4;
            grants[choice] = 1'b1;
        end
    end
end
always @(posedge tick) begin
    if (clear) cursor <= 0;
    else if (cmd[4] && |grants)
        cursor <= choice + 1'b1;
end
assign result = {4'b0, grants};""",
        [('grants==0', 'grants!=15'), ('cmd[4]', 'cmd[5]'), ('choice +', 'cursor +')]),
    'queue': (
        'Four-entry FIFO. cmd[0] pushes data_a, cmd[1] pops. Reject an empty pop. '
        'A simultaneous pop permits a push when full. Return the head or zero if empty.',
        """reg [7:0] entries [0:3];
reg [1:0] head, tail;
reg [2:0] count;
wire remove = cmd[1] && count!=0;
wire append = cmd[0] && (count<4 || remove);
integer slot;
always @(posedge tick) begin
    if (clear) begin
        count <= 0;
        head <= 0;
        tail <= 0;
        for (slot=0; slot<4; slot=slot+1) entries[slot] <= 0;
    end else begin
        if (remove) head <= head + 1'b1;
        if (append) begin
            entries[tail] <= data_a;
            tail <= tail + 1'b1;
        end
        case ({append,remove})
            2'b10: count <= count + 1'b1;
            2'b01: count <= count - 1'b1;
            default: count <= count;
        endcase
    end
end
assign result = count!=0 ? entries[head] : 8'h00;""",
        [('count<4 || remove', 'count<4'), ('entries[tail]', 'entries[head]'),
         ('head <= head +', 'head <= tail +')]),
    'scratch': (
        'Four byte registers with synchronous read-before-write. Read cmd[3:2], '
        'write cmd[1:0] from data_a. cmd[5] enables high nibble, cmd[4] low nibble. '
        'Return registered read data.',
        """reg [7:0] bank [0:3];
reg [7:0] latched;
wire [1:0] write_index = cmd[1:0];
wire [1:0] read_index = cmd[3:2];
integer lane;
always @(posedge tick) begin
    if (clear) begin
        latched <= 0;
        for (lane=0; lane<4; lane=lane+1) bank[lane] <= 0;
    end else begin
        latched <= bank[read_index];
        if (cmd[5]) bank[write_index][7:4] <= data_a[7:4];
        if (cmd[4]) bank[write_index][3:0] <= data_a[3:0];
    end
end
assign result = latched;""",
        [('cmd[3:2]', 'cmd[2:1]'), ('cmd[5]', 'cmd[4]'),
         ('<= data_a[3:0]', '<= data_a[7:4]')]),
    'framer': (
        'cmd[2] cancels the current frame. Otherwise on cmd[0] valid: cmd[1] '
        'delimits a frame. The first delimiter opens it, the next closes it and '
        'publishes its XOR checksum. Non-delimiters inside a frame contribute data_a. '
        'Hold the last published checksum until the next completed frame.',
        """reg active;
reg [7:0] running, published;
always @(posedge tick) begin
    if (clear) begin
        active <= 0;
        running <= 0;
        published <= 0;
    end else if (cmd[2]) begin
        active <= 0;
    end else if (cmd[0]) begin
        if (cmd[1]) begin
            active <= ~active;
            running <= 0;
            if (active) published <= running;
        end else if (active) begin
            running <= running ^ data_a;
        end
    end
end
assign result = published;""",
        [('else if (cmd[2])', 'else if (cmd[3])'), ('active <= ~active;', 'active <= active;'),
         ('running ^ data_a', 'running + data_a')]),
    'saturation': (
        'Combinational signed 8-bit add, or subtract when cmd[0] is high. '
        'Clamp the arithmetic result to the signed byte interval before encoding.',
        """wire signed [8:0] left_ext = {data_a[7], data_a};
wire signed [8:0] right_ext = {data_b[7], data_b};
wire signed [8:0] wide = cmd[0] ? left_ext-right_ext : left_ext+right_ext;
reg [7:0] clamped;
always @* begin
    if (wide > 9'sd127) clamped = 8'h7f;
    else if (wide < -9'sd128) clamped = 8'h80;
    else clamped = wide[7:0];
end
assign result = clamped;""",
        [('data_a[7]', "1'b0"), ('left_ext-right_ext', 'left_ext+right_ext'),
         ("8'h80", "8'h81")]),
    'funnel': (
        'Combinational funnel shift. Form {data_a,data_b}, swapping the bytes for '
        'cmd[3]. Right shift by cmd[2:0] and return the low byte.',
        """wire [15:0] ordered = cmd[3] ? {data_b,data_a} : {data_a,data_b};
wire [15:0] step_one = cmd[0] ? ordered >> 1 : ordered;
wire [15:0] step_two = cmd[1] ? step_one >> 2 : step_one;
wire [15:0] step_four = cmd[2] ? step_two >> 4 : step_two;
assign result = step_four[7:0];""",
        [('cmd[3]', 'cmd[4]'), ('>> 2', '>> 3'), ('step_four[7:0]', 'step_four[8:1]')]),
    'timer': (
        'cmd[0] loads data_a into both count and period. Otherwise cmd[1] ticks '
        'the down counter, which holds at zero unless cmd[2] enables synchronous '
        'reload on that tick. Return remaining count.',
        """reg [7:0] period, remaining;
always @(posedge tick) begin
    if (clear) begin
        period <= 0;
        remaining <= 0;
    end else if (cmd[0]) begin
        period <= data_a;
        remaining <= data_a;
    end else if (cmd[1]) begin
        if (remaining != 0)
            remaining <= remaining - 1'b1;
        else if (cmd[2])
            remaining <= period;
    end
end
assign result = remaining;""",
        [('period <= data_a', 'period <= data_b'), ('if (cmd[1])', 'if (cmd[3])'),
         ("remaining - 1'b1", "remaining - 2'd2")]),
    'pipeline': (
        'Two elastic registers. cmd[2] flushes both. cmd[0] offers data_a at the '
        'input, cmd[1] accepts the output. Empty stages are ready. Transfer at '
        'most one stage per edge. Return output data when valid or zero otherwise.',
        """reg [7:0] front, back;
reg has_front, has_back;
wire move = !has_back || cmd[1];
wire load = !has_front || move;
always @(posedge tick) begin
    if (clear || cmd[2]) begin
        has_front <= 0;
        has_back <= 0;
        front <= 0;
        back <= 0;
    end else begin
        if (move) begin
            has_back <= has_front;
            back <= front;
        end
        if (load) begin
            has_front <= cmd[0];
            front <= data_a;
        end
    end
end
assign result = has_back ? back : 8'd0;""",
        [('!has_back || cmd[1]', 'cmd[1]'), ('clear || cmd[2]', 'clear'),
         ('back <= front', 'back <= data_a')]),
}


def reference(kind, state, clear, cmd, a, b):
    """One parallel device, sampled after rising-edge nonblocking assignments."""
    if clear:
        state.clear()
    if kind == 'arbiter':
        def grant():
            order = [(state.get('cursor', 0) + n) % 4 for n in range(4)]
            return next((1 << n for n in order if cmd & (1 << n)), 0)
        if not clear and cmd & 16 and grant():
            state['cursor'] = grant().bit_length() % 4
        return grant()
    if kind == 'queue':
        fifo = state.setdefault('contents', [])
        if not clear:
            if cmd & 2 and fifo:
                fifo.pop(0)
            if cmd & 1 and len(fifo) < 4:
                fifo.append(a)
        return fifo[0] if fifo else 0
    if kind == 'scratch':
        words = state.setdefault('words', [0] * 4)
        old = words[(cmd >> 2) & 3]
        mask = (240 if cmd & 32 else 0) | (15 if cmd & 16 else 0)
        if not clear:
            words[cmd & 3] = (words[cmd & 3] & ~mask) | (a & mask)
        return old
    if kind == 'framer':
        if not clear:
            if cmd & 4:
                state.pop('partial', None)
            elif cmd & 1:
                if cmd & 2:
                    if 'partial' in state:
                        state['out'] = state.pop('partial')
                    else:
                        state['partial'] = 0
                elif 'partial' in state:
                    state['partial'] ^= a
        return state.get('out', 0)
    if kind == 'saturation':
        x, y = [(v ^ 128) - 128 for v in (a, b)]
        return max(-128, min(127, x - y if cmd & 1 else x + y)) & 255
    if kind == 'funnel':
        window = [a, b] if cmd & 8 else [b, a]
        return (int.from_bytes(window, 'little') >> (cmd & 7)) & 255
    if kind == 'timer':
        if not clear:
            if cmd & 1:
                state.update(period=a, count=a)
            elif cmd & 2:
                if state.get('count', 0):
                    state['count'] -= 1
                elif cmd & 4:
                    state['count'] = state.get('period', 0)
        return state.get('count', 0)
    if kind == 'pipeline':
        if not clear:
            if cmd & 4:
                state.clear()
            else:
                if cmd & 2:
                    state.pop('back', None)
                if 'back' not in state and 'front' in state:
                    state['back'] = state.pop('front')
                if cmd & 1 and 'front' not in state:
                    state['front'] = a
        return state.get('back', 0)
    raise ValueError(kind)


def stimuli(seed):
    rng = random.Random(seed)
    # Repeated common corner sequences for fill/drain, frame boundaries and reload.
    # Their operands and the independent random suffix vary across stimulus seeds.
    ops = [1, 1, 1, 1, 3, 2, 2, 2, 2, 0,
           4, 3, 1, 1, 3, 0, 0, 0, 0,
           1, 6, 6, 6, 6, 0, 0, 0, 0,
           3, 1, 4, 3, 1, 1, 3, 0, 0, 0, 0]
    for i in range(CYCLES):
        clear = int(i in (0, CYCLES // 2))
        page = (i + seed) % 4 if i <= len(ops) else rng.randrange(4)
        cmd = ops[i-1] if 0 < i <= len(ops) else rng.randrange(64)
        a = 1 if i == 20 else rng.randrange(256)
        yield clear, page, cmd, a, rng.randrange(256)


def design(group):
    rtl = {}
    for slot, kind in enumerate(group):
        rtl[f'leaf{slot}.sv'] = (
            f'module {kind}(input tick, clear, input [5:0] cmd,\n'
            '    input [7:0] data_a, data_b, output [7:0] result);\n'
            + UNITS[kind][1] + '\nendmodule\n')
    rtl['activity.sv'] = """module activity(input tick, clear, input [7:0] stream, output [15:0] stats);
reg [7:0] previous;
reg [7:0] changes;
reg [7:0] distance;
wire [7:0] toggled = previous ^ stream;
integer bit_index;
reg [3:0] weight;
always @* begin
    weight = 0;
    for (bit_index=0; bit_index<8; bit_index=bit_index+1)
        weight = weight + toggled[bit_index];
end
always @(posedge tick) begin
    if (clear) begin
        previous <= 0;
        changes <= 0;
        distance <= 0;
    end else begin
        previous <= stream;
        if (|toggled) changes <= changes + 1;
        distance <= distance + weight;
    end
end
assign stats = {changes,distance};
endmodule
"""
    instances = '\n'.join(
        f'{kind} device{slot}(tick,clear,cmd,data_a,data_b,value{slot});'
        for slot, kind in enumerate(group))
    rtl['fabric.sv'] = """module fabric(input tick, clear, input [1:0] page, input [5:0] cmd,
    input [7:0] data_a, data_b, output reg [7:0] result, output [15:0] stats);
wire [7:0] value0, value1, value2, value3;
""" + instances + """
always @* begin
    case (page)
        2'd0: result = value0;
        2'd1: result = value1;
        2'd2: result = value2;
        default: result = value3;
    endcase
end
activity monitor(tick,clear,result,stats);
endmodule
"""
    return rtl


def bench(group, seed):
    state = [{} for _ in group]
    lines, expected = [], []
    for clear, page, cmd, a, b in stimuli(seed):
        outputs = [reference(kind, s, clear, cmd, a, b)
                   for kind, s in zip(group, state, strict=True)]
        expected.append(outputs[page])
        lines.append(f'    drive({clear},{page},{cmd},{a},{b});')
    source = """module tb;
reg tick, clear;
reg [1:0] page;
reg [5:0] cmd;
reg [7:0] data_a, data_b;
wire [7:0] sample;
wire [15:0] stats;
integer index;
fabric dut(tick,clear,page,cmd,data_a,data_b,sample,stats);
task drive(input reset_arg, input [1:0] addr, input [5:0] ctrl,
           input [7:0] operand_a, operand_b);
begin
    clear=reset_arg; page=addr; cmd=ctrl; data_a=operand_a; data_b=operand_b;
    #1 tick=1;
    #1 $display("OBS %0d %b",index,sample);
    tick=0;
    index=index+1;
end
endtask
initial begin
    tick=0;
    index=0;
""" + '\n'.join(lines) + """
end
endmodule
"""
    return source, expected


# Preserve byte lengths, physical lines and source order. Change identifiers only,
# including public port names in the contract. The tb top is fixed by the harness.
IDENTIFIER = re.compile(r"(?<![\w'])\b[A-Za-z_]\w*\b")
RESERVED = set("""
module input output integer wire reg signed always begin end if else case endcase
default endmodule for posedge or assign
""".split())


def aliases(rtl):
    names = set(IDENTIFIER.findall('\n'.join(rtl.values()))) - RESERVED
    rng = random.Random(SEED)
    result = {}
    for name in sorted(names):
        while True:
            replacement = 'z' + ''.join(rng.choices(string.ascii_lowercase, k=len(name)-1))
            if replacement not in names and replacement not in result.values():
                result[name] = replacement
                break
    return result


def generate(root: Path, seed: int = SEED) -> list[dict]:
    """Build a fresh evaluator directory. Only buggy/ and spec.md go to the locator."""
    root = Path(root)
    root.mkdir(parents=True, mode=0o700)
    rows = []
    for number, family in enumerate(UNITS):
        rng = random.Random(SEED + number)
        group = [family, *rng.sample([u for u in UNITS if u != family], 3)]
        rng.shuffle(group)
        rtl = design(group)
        filename = f'leaf{group.index(family)}.sv'
        clean = rtl[filename]
        stimulus, expected = bench(group, seed)
        spec = ('Four devices advance in parallel on rising tick. Synchronous active-high '
                'clear resets state to zero and has priority. Sample result after the edge '
                'from the device selected by page. Other devices still advance.\n'
                + ''.join(f'Page {n}. {UNITS[k][0]}\n' for n, k in enumerate(group)))
        for variant, (before, after) in enumerate(UNITS[family][2]):
            if clean.count(before) != 1 or '\n' in before + after:
                raise ValueError('ambiguous mutation')
            mutated = clean.replace(before, after)
            line = clean[:clean.index(before)].count('\n') + 1
            fault = f'{family}-{variant}'
            for anonymous in (False, True):
                names = aliases(rtl) if anonymous else {}

                def rename(text):
                    return IDENTIFIER.sub(lambda m: names.get(m[0], m[0]), text)

                ident = sha256(f'{SEED}:{fault}:{anonymous}'.encode()).hexdigest()[:16]
                folder = root/ident
                folder.mkdir()
                (folder/'spec.md').write_text(rename(spec))
                info = dict(top=rename('fabric'), observe=rename('result'),
                            expected=expected, files=list(rtl))
                for side in ('buggy', 'fixed'):
                    packet = folder/side
                    packet.mkdir()
                    (packet/'case.json').write_text(json.dumps(info) + '\n')
                    (packet/'bench.sv').write_text(rename(stimulus))
                    for path, text in rtl.items():
                        if path == filename and side == 'buggy':
                            text = mutated
                        (packet/path).write_text(rename(text))
                rows.append(dict(id=ident, family=family, fault=fault, anonymous=anonymous,
                                 file=filename, line=line))
    (root/'truth.json').write_text(json.dumps(rows, indent=2) + '\n')
    return rows
