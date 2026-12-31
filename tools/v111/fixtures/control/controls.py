#!/usr/bin/env python3
"""Generate, freeze and qualify five independently specified synthetic RTL controls."""

import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import shutil
from tempfile import TemporaryDirectory
from textwrap import dedent
from typing import Callable

from tools.v14r5.packet import identity, measure

ROOT = Path(__file__).resolve().parent
SPLITS = ('public', 'private', 'stress')
SEEDS = (123091, 618277, 772079)


@dataclass(frozen=True)
class Fixture:
    top: str
    inputs: tuple[tuple[str, int], ...]
    outputs: tuple[tuple[str, int], ...]
    spec: str
    truth: str
    defects: tuple[tuple[str, str], ...]
    reference: Callable

    @property
    def width(self):
        return sum(width for _, width in self.outputs)

    @property
    def filename(self):
        return self.top + '.sv'

    def source(self, defects):
        source = dedent(self.truth).lstrip()
        for before, after in defects:
            if source.count(before) != 1:
                raise ValueError('defect must identify one RTL update')
            source = source.replace(before, after)
        return source


def mixer_reference(rng, split):
    result = None
    due = None
    for cycle in range((72, 153, 307)[split]):
        reset = int(cycle in (0, 37, 113, 218))
        send = rng.randrange(4) != 0
        take = rng.randrange(3) == 0
        left, right, subtract = rng.randrange(256), rng.randrange(256), rng.randrange(2)
        if cycle in (1, 2, 3):
            send, take, left, right, subtract = (1, 0, 9, 23, 1) if cycle == 1 else (1, 0, 116, 82, 0)
        if reset:
            result, due = None, None
        elif result is not None:
            if take:
                result = None
        elif due is not None:
            result, due = due, None
        elif send:
            due = (left - right if subtract else left + right) & 255
        yield (reset, int(send), int(take), left, right, subtract), (int(result is None and due is None), int(result is not None), result or 0)


MIXER = Fixture(
    'mix_response',
    (('reset', 1), ('send', 1), ('take', 1), ('left', 8), ('right', 8), ('subtract', 1)),
    (('ready', 1), ('valid', 1), ('data', 8)),
    '''
    On every rising edge with ready and send high, accept one request consisting
    of left, right and subtract. On the following rising edge become valid and
    present left plus right if subtract is low, left minus right otherwise. Use
    8-bit unsigned arithmetic modulo 256. Hold valid and data until a rising
    edge with valid and take high. The busy interval includes the acceptance
    edge. ready returns high on the edge consuming the response. The response
    data is zero while invalid. Synchronous active-high reset clears any request
    or response and restores ready. Observe {ready,valid,data} after each edge.
    ''',
    '''
    module mix_response (
        input wire clk, reset, send, take,
        input wire [7:0] left, right,
        input wire subtract,
        output wire ready, valid,
        output wire [7:0] data
    );
        localparam IDLE = 2'd0, MIX = 2'd1, RESP = 2'd2;
        reg [1:0] state;
        reg [7:0] left_q, right_q, result;
        reg subtract_q;

        assign ready = state == IDLE;
        assign valid = state == RESP;
        assign data = valid ? result : 8'b0;

        always @(posedge clk) begin
            if (reset) begin
                state <= IDLE;
                left_q <= 0;
                right_q <= 0;
                subtract_q <= 0;
                result <= 0;
            end else begin
                if (state == IDLE && send) begin
                    left_q <= left;
                    right_q <= right;
                end
                case (state)
                    IDLE: if (send) begin
                        subtract_q <= subtract;
                        state <= MIX;
                    end
                    MIX: begin
                        result <= subtract_q ? left_q - right_q : left_q + right_q;
                        state <= RESP;
                    end
                    RESP: if (take) state <= IDLE;
                    default: state <= IDLE;
                endcase
            end
        end
    endmodule
    ''',
    (
        ('if (state == IDLE && send) begin', 'if (state == MIX) begin'),
        ('result <= subtract_q ?', 'result <= subtract ?'),
    ),
    mixer_reference,
)


def qualify_reference(rng, split):
    bias = None
    response = None
    for cycle in range((94, 179, 337)[split]):
        reset = int(cycle in (0, 57, 143, 229))
        start, take, sample_valid, permit = (rng.randrange(2) for _ in range(4))
        adjust, sample_value = rng.randrange(128), rng.randrange(128)
        if cycle in (1, 2, 3, 4, 5):
            start, take, sample_valid, permit, adjust, sample_value = (
                (1, 0, 1, 1, 4, 100), (0, 0, 1, 0, 11, 2), (0, 0, 1, 1, 127, 60),
                (1, 0, 1, 0, 18, 9), (1, 1, 1, 1, 73, 122)
            )[cycle - 1]
        if reset:
            bias, response = None, None
        elif response is not None:
            if take:
                bias, response = None, None
        elif bias is not None:
            if sample_valid and permit:
                response = sample_value ^ bias
        elif start:
            bias = adjust
        yield (reset, start, take, sample_valid, permit, adjust, sample_value), (int(bias is None), int(response is not None), response or 0)


QUALIFY = Fixture(
    'gated_sample',
    (('reset', 1), ('start', 1), ('take', 1), ('sample_valid', 1), ('permit', 1), ('adjust', 7), ('sample_value', 7)),
    (('ready', 1), ('valid', 1), ('data', 7)),
    '''
    When ready and start are high on a rising edge, accept the request and its
    7-bit adjust input and enter the sample wait state. Beginning with the next
    edge, accept the first sample for which sample_valid and permit are both
    high. Present sample_value XOR the request's adjust value after that edge
    and assert valid. Keep that sample result until a rising edge with valid and
    take high returns the circuit to ready. While invalid, data is zero. A
    synchronous active-high reset clears pending work and makes ready high.
    Observe {ready,valid,data} after each edge.
    ''',
    '''
    module gated_sample (
        input wire clk, reset, start, take, sample_valid, permit,
        input wire [6:0] adjust, sample_value,
        output wire ready, valid,
        output wire [6:0] data
    );
        localparam WAIT_START=2'd0, WAIT_SAMPLE=2'd1, HAVE_SAMPLE=2'd2;
        reg [1:0] phase;
        reg [6:0] adjust_q, sample_q;
        wire accept_sample = phase == WAIT_SAMPLE && sample_valid && permit;

        assign ready = phase == WAIT_START;
        assign valid = phase == HAVE_SAMPLE;
        assign data = valid ? sample_q ^ adjust_q : 7'b0;

        always @(posedge clk) begin
            if (reset) begin
                phase <= WAIT_START;
                adjust_q <= 0;
                sample_q <= 0;
            end else begin
                if (accept_sample) sample_q <= sample_value;
                case (phase)
                    WAIT_START: if (start) begin
                        adjust_q <= adjust;
                        phase <= WAIT_SAMPLE;
                    end
                    WAIT_SAMPLE: if (accept_sample) phase <= HAVE_SAMPLE;
                    HAVE_SAMPLE: if (take) phase <= WAIT_START;
                    default: phase <= WAIT_START;
                endcase
            end
        end
    endmodule
    ''',
    (
        ('if (accept_sample) sample_q <= sample_value;', 'if (sample_valid) sample_q <= sample_value;'),
        ('sample_q ^ adjust_q', 'sample_q ^ adjust'),
    ),
    qualify_reference,
)


def stream_reference(rng, split):
    due = {}
    for cycle in range((90, 181, 351)[split]):
        reset = int(cycle in (0, 31, 84, 207, 276))
        valid = int(rng.randrange(5) >= 2)
        lane_a, lane_b, trim, cookie, select_b = rng.randrange(128), rng.randrange(128), rng.randrange(32), rng.randrange(8), rng.randrange(2)
        if cycle in (1, 2, 3, 4):
            valid, lane_a, lane_b, trim, cookie, select_b = (
                (1, 74, 11, 9, 7, 1), (1, 27, 61, 18, 3, 0), (0, 40, 19, 1, 5, 1), (1, 91, 6, 4, 6, 0)
            )[cycle - 1]
        if reset:
            due.clear()
        elif valid:
            value = (lane_b + trim) ^ cookie if select_b else (lane_a ^ trim) + cookie
            due[cycle + 2] = (value & 127, cookie)
        result = due.pop(cycle, None)
        yield (reset, valid, lane_a, lane_b, trim, cookie, select_b), (0, 0, 0) if result is None else (1, *result)


STREAM = Fixture(
    'lane_filter',
    (('reset', 1), ('in_valid', 1), ('lane_a', 7), ('lane_b', 7), ('trim', 5), ('cookie', 3), ('select_b', 1)),
    (('out_valid', 1), ('out_value', 7), ('out_cookie', 3)),
    '''
    Accept every tuple presented on a rising edge with in_valid high. A tuple
    contains lane_a, lane_b, trim, cookie and select_b. Present one output
    exactly two rising edges later with the same cookie and valid asserted.
    For select_b=0 the value is (lane_a XOR trim) + cookie. For select_b=1 it
    is (lane_b + trim) XOR cookie. Pad trim and cookie with zeros, and perform
    arithmetic modulo 128. After an input bubble propagate an output bubble
    with both data outputs zero. Synchronous active-high reset discards every
    in-flight tuple and suppresses output. Observe {out_valid,out_value,out_cookie}.
    ''',
    '''
    module lane_filter (
        input wire clk, reset, in_valid,
        input wire [6:0] lane_a, lane_b,
        input wire [4:0] trim,
        input wire [2:0] cookie,
        input wire select_b,
        output reg out_valid,
        output reg [6:0] out_value,
        output reg [2:0] out_cookie
    );
        reg v1, v2, select_q;
        reg [6:0] path_a, path_b, combined;
        reg [2:0] cookie_q, cookie_2;

        always @(posedge clk) begin
            if (reset) begin
                v1 <= 0;
                v2 <= 0;
                select_q <= 0;
                path_a <= 0;
                path_b <= 0;
                combined <= 0;
                cookie_q <= 0;
                cookie_2 <= 0;
                out_valid <= 0;
                out_value <= 0;
                out_cookie <= 0;
            end else begin
                v1 <= in_valid;
                v2 <= v1;
                out_valid <= v2;
                if (in_valid) begin
                    path_a <= lane_a ^ {2'b0, trim};
                    path_b <= lane_b + {2'b0, trim};
                    select_q <= select_b;
                end
                if (in_valid) cookie_q <= cookie;
                if (v1) begin
                    combined <= select_q ? path_b ^ {4'b0, cookie_q} : path_a + {4'b0, cookie_q};
                    cookie_2 <= cookie_q;
                end
                out_value <= v2 ? combined : 7'b0;
                out_cookie <= v2 ? cookie_2 : 3'b0;
            end
        end
    endmodule
    ''',
    (
        ('if (in_valid) cookie_q <= cookie;', 'if (v1) cookie_q <= cookie;'),
        ('combined <= select_q ?', 'combined <= select_b ?'),
    ),
    stream_reference,
)


def queue_reference(rng, split):
    items = deque()
    for cycle in range((105, 191, 365)[split]):
        reset = int(cycle in (0, 43, 95, 241))
        offer, consume = int(rng.randrange(5) != 0), int(rng.randrange(5) < 2)
        code, route = rng.randrange(64), rng.randrange(4)
        if cycle in (1, 2, 3, 4, 5, 6):
            offer, consume, code, route = (
                (1, 0, 7, 2), (1, 0, 25, 3), (1, 0, 41, 0),
                (0, 0, 17, 1), (1, 1, 51, 2), (0, 1, 0, 0)
            )[cycle - 1]
        if reset:
            items.clear()
        else:
            if consume and items:
                items.popleft()
            if offer and len(items) < 2:
                items.append((code, route))
        ready = len(items) < 2 or consume
        yield (reset, offer, consume, code, route), (int(ready), int(bool(items)), *(items[0] if items else (0, 0)))


QUEUE = Fixture(
    'event_queue',
    (('reset', 1), ('offer', 1), ('consume', 1), ('code', 6), ('route', 2)),
    (('ready', 1), ('valid', 1), ('head_code', 6), ('head_route', 2)),
    '''
    A two-entry FIFO stores {code,route} together on a rising edge with offer
    and ready high. It removes the oldest item on any rising edge with both
    consume and valid high. A full FIFO accepts a new entry on the same edge
    that removes an old entry, so ready is high when space exists or consume is
    high. An empty FIFO accepts an offer but does not consume it until a later
    edge. valid means the FIFO is nonempty. Show the complete item at the head,
    or zero for both data outputs when empty. Synchronous active-high reset
    empties the FIFO. Observe {ready,valid,head_code,head_route} after each edge
    with consume held at its sampled value.
    ''',
    '''
    module event_queue (
        input wire clk, reset, offer, consume,
        input wire [5:0] code,
        input wire [1:0] route,
        output wire ready, valid,
        output wire [5:0] head_code,
        output wire [1:0] head_route
    );
        reg [1:0] used;
        reg read_ptr, write_ptr;
        reg [7:0] data [0:1];
        wire push = offer && ready;
        wire pop = consume && valid;

        assign ready = used < 2 || consume;
        assign valid = used != 0;
        assign head_code = valid ? data[read_ptr][7:2] : 6'b0;
        assign head_route = valid ? data[read_ptr][1:0] : 2'b0;

        always @(posedge clk) begin
            if (reset) begin
                read_ptr <= 0;
                write_ptr <= 0;
                used <= 0;
                data[0] <= 0;
                data[1] <= 0;
            end else begin
                if (push) data[write_ptr] <= {code, route};
                if (push) write_ptr <= !write_ptr;
                if (pop) read_ptr <= !read_ptr;
                case ({push, pop})
                    2'b10: used <= used + 1'b1;
                    2'b01: used <= used - 1'b1;
                    default: used <= used;
                endcase
            end
        end
    endmodule
    ''',
    (
        ('if (push) data[write_ptr]', 'if (offer) data[write_ptr]'),
        ('valid ? data[read_ptr][1:0]', 'valid ? route'),
    ),
    queue_reference,
)


def join_reference(rng, split):
    pending = None
    response = None
    for cycle in range((117, 211, 389)[split]):
        reset = int(cycle in (0, 33, 85, 197, 319))
        start, take, step_l, step_r = (rng.randrange(2) for _ in range(4))
        origin_l, origin_r = rng.randrange(64), rng.randrange(64)
        rate_l, rate_r = rng.randrange(16), rng.randrange(16)
        swap = rng.randrange(2)
        if cycle in (1, 2, 3, 4, 5, 6, 7):
            start, take, step_l, step_r, origin_l, origin_r, rate_l, rate_r, swap = (
                (1, 0, 1, 1, 61, 49, 9, 12, 1), (1, 0, 0, 1, 3, 4, 3, 1, 0),
                (0, 0, 0, 1, 22, 17, 5, 11, 0), (1, 0, 1, 1, 19, 9, 1, 2, 0),
                (0, 0, 0, 1, 1, 62, 12, 9, 0), (1, 0, 1, 1, 11, 31, 7, 8, 0),
                (0, 0, 1, 0, 15, 21, 5, 6, 0)
            )[cycle - 1]
        if reset:
            pending, response = None, None
        elif response is not None:
            if take:
                pending, response = None, None
        elif pending is not None:
            start_l, start_r, stride_l, stride_r, reverse, n_l, n_r = pending
            n_l = min(n_l + step_l, 2)
            n_r = min(n_r + step_r, 3)
            pending = (start_l, start_r, stride_l, stride_r, reverse, n_l, n_r)
            if n_l == 2 and n_r == 3:
                pair = ((start_l + 2 * stride_l) & 63, (start_r + 3 * stride_r) & 63)
                response = pair[::-1] if reverse else pair
        elif start:
            pending = (origin_l, origin_r, rate_l, rate_r, swap, 0, 0)
        yield (reset, start, take, step_l, step_r, origin_l, origin_r, rate_l, rate_r, swap), (int(pending is None), int(response is not None), *(response or (0, 0)))


JOIN = Fixture(
    'paired_total',
    (('reset', 1), ('start', 1), ('take', 1), ('step_l', 1), ('step_r', 1), ('origin_l', 6), ('origin_r', 6), ('rate_l', 4), ('rate_r', 4), ('swap', 1)),
    (('ready', 1), ('valid', 1), ('first', 6), ('second', 6)),
    '''
    Accept start on a rising edge with ready high. This request supplies both
    6-bit origins, both 4-bit rates and swap. Starting on subsequent edges,
    increment each running total by its corresponding accepted rate whenever
    its step input is high. Each total starts at its accepted origin. The left
    path stops after two steps and the right path stops after three. A stopped
    path ignores further steps. Assert valid on the same edge that finishes
    the last outstanding step. Show the completed left total on first and right
    total on second, reversing their order when the accepted swap is high.
    Arithmetic wraps modulo 64. Hold the response until take is sampled high
    with valid high. Synchronous active-high reset clears all work and makes
    ready high. Both data outputs are zero while invalid. Observe
    {ready,valid,first,second} after each edge.
    ''',
    '''
    module paired_total (
        input wire clk, reset, start, take, step_l, step_r,
        input wire [5:0] origin_l, origin_r,
        input wire [3:0] rate_l, rate_r,
        input wire swap,
        output wire ready, valid,
        output wire [5:0] first, second
    );
        localparam OPEN=2'd0, WORK=2'd1, RESPONSE=2'd2;
        reg [1:0] phase, remain_l, remain_r;
        reg [3:0] rate_l_q, rate_r_q;
        reg [5:0] total_l, total_r;
        reg swap_q;
        wire advance_l = phase == WORK && step_l && remain_l != 0;
        wire advance_r = phase == WORK && step_r && remain_r != 0;
        wire finish_l = remain_l == 0 || (remain_l == 1 && advance_l);
        wire finish_r = remain_r == 0 || (remain_r == 1 && advance_r);

        assign ready = phase == OPEN;
        assign valid = phase == RESPONSE;
        assign first = valid ? (swap_q ? total_r : total_l) : 6'b0;
        assign second = valid ? (swap_q ? total_l : total_r) : 6'b0;

        always @(posedge clk) begin
            if (reset) begin
                phase <= OPEN;
                remain_l <= 0;
                remain_r <= 0;
                rate_l_q <= 0;
                rate_r_q <= 0;
                total_l <= 0;
                total_r <= 0;
                swap_q <= 0;
            end else begin
                case (phase)
                    OPEN: if (start) begin
                        phase <= WORK;
                        remain_l <= 2;
                        remain_r <= 3;
                        total_l <= origin_l;
                        total_r <= origin_r;
                        rate_l_q <= rate_l;
                        rate_r_q <= rate_r;
                        swap_q <= swap;
                    end
                    WORK: begin
                        if (advance_l) begin
                            remain_l <= remain_l - 1'b1;
                            total_l <= total_l + rate_l_q;
                        end
                        if (advance_r) remain_r <= remain_r - 1'b1;
                        if (advance_r) total_r <= total_r + rate_r_q;
                        if (finish_l && finish_r) phase <= RESPONSE;
                    end
                    RESPONSE: if (take) phase <= OPEN;
                    default: phase <= OPEN;
                endcase
            end
        end
    endmodule
    ''',
    (
        ('total_l + rate_l_q', 'total_l + rate_l'),
        ('if (advance_r) total_r', 'if (step_r) total_r'),
        ('swap_q <= swap;', 'swap_q <= 0;'),
    ),
    join_reference,
)


FIXTURES = (MIXER, QUALIFY, STREAM, QUEUE, JOIN)


def save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def inventory():
    return {
        sha256(f'v111-independent-controls-{index}'.encode()).hexdigest()[:16]: fixture
        for index, fixture in enumerate(FIXTURES, 1)
    }


def bitrange(width):
    return '' if width == 1 else f'[{width - 1}:0] '


def bench_for(fixture, split, seed):
    lines = [
        'module tb;', 'integer i = 0;', 'reg clk = 0;', 'always #5 clk = ~clk;',
        *(f'reg {bitrange(width)}{name} = {int(name == "reset")};' for name, width in fixture.inputs),
        *(f'wire {bitrange(width)}{name};' for name, width in fixture.outputs),
    ]
    outputs = ', '.join(name for name, _ in fixture.outputs)
    lines.append(f'wire {bitrange(fixture.width)}obs = {{{outputs}}};')
    ports = ', '.join(f'.{name}({name})' for name, _ in (*fixture.inputs, *fixture.outputs))
    lines.append(f'{fixture.top} dut(.clk(clk), {ports});')
    args = ', '.join(f'input {bitrange(width)}value_{name}' for name, width in fixture.inputs)
    lines.append(f'task tick({args}); begin')
    lines.extend(f'    {name} = value_{name};' for name, _ in fixture.inputs)
    lines.extend([
        '    @(negedge clk);', '    $display("OBS %0d %b", i, obs); i = i + 1;',
        'end endtask', 'initial begin @(negedge clk);',
    ])
    expected = []
    for inputs, outputs in fixture.reference(Random(seed), split):
        args = ', '.join(f"{width}'d{value}" for value, (_, width) in zip(inputs, fixture.inputs, strict=True))
        lines.append(f'    tick({args});')
        packed = 0
        for value, (_, width) in zip(outputs, fixture.outputs, strict=True):
            if not 0 <= value < 1 << width:
                raise ValueError('reference output out of range')
            packed = (packed << width) | value
        expected.append(packed)
    lines.extend(['    $finish(0);', 'end', 'initial #2000000 $fatal(1, "timeout");', 'endmodule', ''])
    case = dict(files=[fixture.filename], headers=[], top=fixture.top,
                observe=fixture.outputs[0][0], outputs=[name for name, _ in fixture.outputs], expected=expected)
    return '\n'.join(lines), case


def seal(data):
    return {str(file.relative_to(data)): digest(file) for file in sorted(data.rglob('*')) if file.is_file()}


def generate(data, freeze):
    if data.exists() or freeze.exists():
        raise FileExistsError('choose a fresh data and freeze path')
    data.mkdir(mode=0o700, parents=True)
    projects = {}
    seeds = {}
    for index, (uid, fixture) in enumerate(inventory().items(), 1):
        root = data / uid
        seeds[uid] = {key: seed + 7919 * index for key, seed in zip(SPLITS, SEEDS, strict=True)}
        projects[uid] = dict(repo=f'control-{index}/design', kind='synthetic')
        for location, defects in [('public', fixture.defects), ('private/rtl', ())]:
            target = root / location
            target.mkdir(mode=0o700, parents=True)
            (target / fixture.filename).write_text(fixture.source(defects), encoding='utf-8')
        (root / 'spec.md').write_text(dedent(fixture.spec).strip() + '\n', encoding='utf-8')
        for split, key in enumerate(SPLITS):
            target = root / key
            target.mkdir(mode=0o700, exist_ok=True)
            bench, case = bench_for(fixture, split, seeds[uid][key])
            (target / 'bench.sv').write_text(bench, encoding='utf-8')
            save(target / 'case.json', case)
    save(data / 'ids.json', list(projects))
    (data / 'export').mkdir(mode=0o700)
    save(data / 'export' / 'projects.json', projects)
    save(freeze, dict(recipe=digest(Path(__file__)), files=seal(data), seeds=seeds))


def check_packet(test):
    uid, fixture, root, split, variant, defect = test
    try:
        with TemporaryDirectory(prefix='packet-', dir=ROOT) as tmp:
            target = Path(tmp)
            for name in ('bench.sv', 'case.json'):
                shutil.copyfile(root / split / name, target / name)
            name = fixture.filename
            if variant == 'original':
                shutil.copyfile(root / 'public' / name, target / name)
            elif variant == 'fixed':
                shutil.copyfile(root / 'private' / 'rtl' / name, target / name)
            else:
                (target / name).write_text(fixture.source((defect,)), encoding='utf-8')
            case = load(target / 'case.json')
            observed, width = measure(target)
            mismatches = sum(a != b for a, b in zip(observed, case['expected'], strict=True))
            row = dict(points=len(observed), errors=mismatches, width=width, tree=identity(target),
                       sha256=sha256(json.dumps(observed).encode()).hexdigest())
            if width != fixture.width or (mismatches != 0) != (variant != 'fixed'):
                row['failure'] = 'control failed to discriminate'
    except Exception as error:
        stderr = getattr(error, 'stderr', b'')
        info = stderr.decode(errors='replace').strip() if stderr else str(error)
        row = dict(failure=f'{type(error).__name__}: {info[-600:]}')
    return uid, split, variant, row


def verify(data, freeze, report, jobs):
    frozen = load(freeze)
    if digest(Path(__file__)) != frozen['recipe'] or seal(data) != frozen['files']:
        raise ValueError('frozen synthetic controls changed')
    tests = []
    for uid, fixture in inventory().items():
        variants = [('original', None), ('fixed', None)]
        variants.extend((f'fixed_except_{i}', defect) for i, defect in enumerate(fixture.defects, 1))
        tests.extend((uid, fixture, data / uid, split, variant, defect)
                     for split in SPLITS for variant, defect in variants)
    evidence = {}
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for uid, split, variant, row in pool.map(check_packet, tests):
            evidence.setdefault(uid, {})[f'{split}_{variant}'] = row
    if seal(data) != frozen['files']:
        raise ValueError('frozen synthetic controls changed during simulation')
    save(report, evidence)
    rows = [row for result in evidence.values() for row in result.values()]
    failures = sum('failure' in row for row in rows)
    print(f'{len(evidence)} fixtures, {len(rows)} isolated simulations, {failures} qualification failures')
    return int(failures != 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('generate', 'verify'))
    parser.add_argument('--data', type=Path, default=ROOT / 'data')
    parser.add_argument('--freeze', type=Path, default=ROOT / 'freeze.json')
    parser.add_argument('--report', type=Path, default=ROOT / 'checks.json')
    parser.add_argument('--jobs', type=int, default=6)
    args = parser.parse_args()
    if args.action == 'generate':
        generate(args.data, args.freeze)
        return 0
    return verify(args.data, args.freeze, args.report, args.jobs)


if __name__ == '__main__':
    raise SystemExit(main())
