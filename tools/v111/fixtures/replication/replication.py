"""Generate and preflight four independently specified synthetic RTL packets."""
from argparse import ArgumentParser
from collections import deque
from hashlib import sha256
from itertools import product
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import json
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
SPLITS = ('public', 'private', 'stress')

# Each pair describes one isolated regression, starting from the standard RTL.
CASES = (
    dict(
        top='dock_meter',
        spec="""A reservation opens on a rising edge with open_slot asserted while phase is 0.
Phase 1 waits for clearance and alignment. The two conditions must be true on the
same rising edge in phase 1 to advance to phase 2 and capture the current bearing
and load. A half-handshake has no side effects, even if the other condition was
true last cycle. Phase 2 lasts one cycle and then returns to phase 0. No input is
accepted in phase 2. completed is high exactly in phase 2. Both stored data fields
remain visible and hold their last value until the next successful capture.
Active-low synchronous reset clears phase and both fields.""",
        inputs=(('rst_n', 1), ('open_slot', 1), ('clearance', 1), ('aligned', 1),
                ('bearing', 6), ('load', 8)),
        outputs=(('phase', 2), ('completed', 1), ('last_bearing', 6), ('last_load', 8)),
        body="""
assign completed = (phase == 2'd2);
always @(posedge clk) begin
    if (!rst_n)
        phase <= 2'd0;
    else case (phase)
        2'd0: if (open_slot) phase <= 2'd1;
        2'd1: if (clearance && aligned) phase <= 2'd2;
        2'd2: phase <= 2'd0;
        default: phase <= 2'd0;
    endcase
end
always @(posedge clk) begin
    if (!rst_n) begin
        last_bearing <= 0;
        last_load <= 0;
    end else if (phase == 2'd1 && clearance && aligned) begin
        last_bearing <= bearing;
        last_load <= load;
    end
end
""",
        mutations=(('if (clearance && aligned) phase', 'if (clearance) phase'),
                   ("phase == 2'd1 && clearance && aligned", "phase == 2'd1 && aligned")),
        lane_groups=((0, 1), (2, 3)),
    ),
    dict(
        top='mix_ticket',
        spec="""ready is high when no ticket is pending. On a rising edge with ready and offer
high, accept the request and capture material, pigment and blend. While a ticket
is pending, ignore offers and all changes on the request data inputs. On the first
subsequent rising edge with oven_hot high, execute the pending ticket, clear busy
and pulse emitted for one cycle. grade is the accepted 8-bit material plus the
zero-extended accepted blend bit modulo 256. shade is the accepted 7-bit pigment
bitwise XOR with 7'h53 when accepted blend is set, or the accepted pigment
unchanged otherwise. grade and shade hold their values on all other cycles.
Active-low synchronous reset clears busy, emitted and both visible data fields.""",
        inputs=(('rst_n', 1), ('offer', 1), ('oven_hot', 1), ('blend', 1),
                ('material', 8), ('pigment', 7)),
        outputs=(('ready', 1), ('busy', 1), ('emitted', 1), ('grade', 8), ('shade', 7)),
        body="""
reg [7:0] ticket_material;
reg [6:0] ticket_pigment;
reg ticket_blend;
assign ready = !busy;
always @(posedge clk) begin
    if (!rst_n) begin
        busy <= 0;
        emitted <= 0;
        grade <= 0;
        shade <= 0;
        ticket_material <= 0;
        ticket_pigment <= 0;
        ticket_blend <= 0;
    end else begin
        emitted <= 0;
        if (!busy && offer) begin
            busy <= 1;
            ticket_material <= material;
            ticket_pigment <= pigment;
            ticket_blend <= blend;
        end else if (busy && oven_hot) begin
            busy <= 0;
            emitted <= 1;
            grade <= ticket_material + {7'b0, ticket_blend};
            shade <= ticket_pigment ^ (ticket_blend ? 7'h53 : 7'h00);
        end
    end
end
""",
        mutations=(('grade <= ticket_material +', 'grade <= material +'),
                   ('shade <= ticket_pigment ^', 'shade <= pigment ^')),
        lane_groups=((3,), (4,)),
    ),
    dict(
        top='seal_conveyor',
        spec="""This is a two-position pipeline with shared movement control. When advance is
high on a rising edge, mark queued according to present. Capture recipe and lot
into the first position only when present is high. On the same edge, stamped
becomes the preceding value of queued. If the first position was occupied before
the edge, code receives that previous recipe plus 8'h37 modulo 256, and batch
receives that previous lot rotated left by one bit. If the first position was
empty, code and batch hold. When advance is low, hold every output and both
positions. Active-low synchronous reset clears all storage and both valid flags.
Recipes are eight bits and lots are six bits.""",
        inputs=(('rst_n', 1), ('advance', 1), ('present', 1), ('recipe', 8), ('lot', 6)),
        outputs=(('queued', 1), ('stamped', 1), ('code', 8), ('batch', 6)),
        body="""
reg [7:0] recipe_at_feed;
reg [5:0] lot_at_feed;
always @(posedge clk) begin
    if (!rst_n) begin
        recipe_at_feed <= 0;
        lot_at_feed <= 0;
        queued <= 0;
    end else if (advance) begin
        queued <= present;
        if (present) begin
            recipe_at_feed <= recipe;
            lot_at_feed <= lot;
        end
    end
end
always @(posedge clk) begin
    if (!rst_n) begin
        stamped <= 0;
        code <= 0;
        batch <= 0;
    end else if (advance) begin
        stamped <= queued;
        if (queued) begin
            code <= recipe_at_feed + 8'h37;
            batch <= {lot_at_feed[4:0], lot_at_feed[5]};
        end
    end
end
""",
        mutations=(('code <= recipe_at_feed +', 'code <= recipe +'),
                   ('{lot_at_feed[4:0], lot_at_feed[5]}', '{lot[4:0], lot[5]}')),
        lane_groups=((2,), (3,)),
    ),
    dict(
        top='manifest_join',
        spec="""A rising edge with start high and active low starts a transaction. A new
transaction ignores all responses on its start edge. Subsequently collect the
first north and south responses, in either order or together, when each
corresponding strobe is high. The north_seen and south_seen flags indicate
collection so far. Ignore duplicates. On the edge that collects the missing
response or responses, retire the transaction, clear active and both seen flags,
pulse published for one cycle, and write both collected values to north_out and
south_out. Responses accepted on the retirement edge count immediately. With
abort high, discard an active transaction, clearing active and both seen flags
without publication, even if that edge would otherwise retire it. Inactive abort
suppresses start. Published data remains visible and changes only on retirement
or active-low synchronous reset. Reset clears every visible field.""",
        inputs=(('rst_n', 1), ('start', 1), ('abort', 1), ('north_strobe', 1),
                ('south_strobe', 1), ('north_data', 8), ('south_data', 7)),
        outputs=(('active', 1), ('north_seen', 1), ('south_seen', 1), ('published', 1),
                 ('north_out', 8), ('south_out', 7)),
        body="""
reg [7:0] north_saved;
reg [6:0] south_saved;
wire north_arrived = north_seen || north_strobe;
wire south_arrived = south_seen || south_strobe;
wire gathered = north_arrived && south_arrived;
always @(posedge clk) begin
    if (!rst_n) begin
        active <= 0;
        north_seen <= 0;
        south_seen <= 0;
        published <= 0;
        north_saved <= 0;
        south_saved <= 0;
        north_out <= 0;
        south_out <= 0;
    end else begin
        published <= 0;
        if (abort) begin
            active <= 0;
            north_seen <= 0;
            south_seen <= 0;
        end else if (!active) begin
            if (start) active <= 1;
        end else if (gathered) begin
            active <= 0;
            north_seen <= 0;
            south_seen <= 0;
            published <= 1;
            north_out <= north_seen ? north_saved : north_data;
            south_out <= south_seen ? south_saved : south_data;
        end else begin
            if (!north_seen && north_strobe) begin
                north_seen <= 1;
                north_saved <= north_data;
            end
            if (!south_seen && south_strobe) begin
                south_seen <= 1;
                south_saved <= south_data;
            end
        end
    end
end
""",
        mutations=(('if (abort) begin', 'if (abort && !gathered) begin'),
                   ('north_seen ? north_saved : north_data', 'north_saved'),
                   ('south_seen ? south_saved : south_data', 'south_saved')),
        lane_groups=((0, 1, 2, 3), (4,), (5,)),
    ),
)


def dock_reference(rows):
    phase = bearing = weight = 0
    for rst, offer, permit, valid, incoming_bearing, incoming_weight in rows:
        if not rst:
            phase = bearing = weight = 0
        elif phase == 2:
            phase = 0
        elif phase == 1 and permit and valid:
            phase = 2
            bearing, weight = incoming_bearing, incoming_weight
        elif phase == 0 and offer:
            phase = 1
        yield phase, int(phase == 2), bearing, weight


def ticket_reference(rows):
    queue = deque(maxlen=1)
    grade = shade = 0
    for rst, offer, enabled, blend, ingredient, color in rows:
        pulse = 0
        if not rst:
            queue.clear()
            grade = shade = 0
        elif queue:
            if enabled:
                ingredient, color, blend = queue.popleft()
                grade = (ingredient + blend) % 256
                shade = color ^ (83 * blend)
                pulse = 1
        elif offer:
            queue.append((ingredient, color, blend))
        yield int(not queue), int(bool(queue)), pulse, grade, shade


def conveyor_reference(rows):
    previous = None
    stamped = code = batch = 0
    for rst, advance, present, recipe, lot in rows:
        if not rst:
            previous, stamped, code, batch = None, 0, 0, 0
        elif advance:
            stamped = int(previous is not None)
            if stamped:
                code, batch = previous
            encoded_lot = ((lot * 2) % 64) + (lot // 32)
            previous = ((recipe + 55) % 256, encoded_lot) if present else None
        yield int(previous is not None), stamped, code, batch


def join_reference(rows):
    pieces = None
    output = (0, 0)
    for rst, start, cancel, north_valid, south_valid, north, south in rows:
        published = 0
        if not rst:
            pieces, output = None, (0, 0)
        elif cancel:
            pieces = None
        elif pieces is None:
            if start:
                pieces = {}
        else:
            for lane, valid, value in ((0, north_valid, north), (1, south_valid, south)):
                if valid:
                    pieces.setdefault(lane, value)
            if len(pieces) == 2:
                output = pieces[0], pieces[1]
                pieces = None
                published = 1
        yield int(pieces is not None), int(pieces is not None and 0 in pieces), \
            int(pieces is not None and 1 in pieces), published, *output


MODELS = (dock_reference, ticket_reference, conveyor_reference, join_reference)

# Directed prefixes guarantee each temporal condition occurs before unrestricted independent draws.
PREFIXES = (
    ((1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 1, 1), (1, 1, 1), (1, 1, 1),
     (0, 0, 1), (0, 1, 1), (0, 0, 0)),
    ((1, 1, 1), (1, 0, 0), (1, 1, 0), (1, 0, 0), (0, 1, 1), (0, 1, 0),
     (0, 1, 0), (1, 1, 1), (0, 0, 0)),
    ((1, 1), (0, 1), (1, 1), (1, 0), (0, 1), (0, 0), (1, 0), (1, 1), (1, 0)),
    ((1, 0, 1, 1), (0, 0, 1, 0), (1, 0, 1, 0), (0, 0, 1, 1), (1, 0, 0, 0),
     (0, 1, 1, 1), (1, 0, 0, 0), (0, 0, 0, 1), (0, 0, 1, 1), (1, 0, 0, 0),
     (0, 0, 1, 1), (1, 1, 1, 1), (0, 0, 0, 0)),
)


def stimulus(which, split, fields):
    rng = Random((129371, 710149, 951161)[split] + 107843 * which)
    controls = len(PREFIXES[which][0])
    data_widths = [width for _, width in fields[controls + 1:]]
    for index in range((8, 12, 16)[split]):
        yield (0, *[rng.getrandbits(width) for _, width in fields[1:]])
        for selection in PREFIXES[which]:
            yield (1, *selection, *(rng.getrandbits(width) for width in data_widths))
        for _ in range(9 + (index + split) % 6):
            yield (1, *[rng.getrandbits(width) for _, width in fields[1:]])


def vector(width):
    return f'[{width - 1}:0] ' if width > 1 else ''


def bit_pattern(fields, sample):
    value = 0
    for (_, width), sample_value in zip(fields, sample, strict=True):
        assert 0 <= sample_value < (1 << width)
        value = (value << width) | sample_value
    return value


def design(case, faults):
    body = case['body']
    for index in faults:
        good, bad = case['mutations'][index]
        assert body.count(good) == 1
        body = body.replace(good, bad, 1)
    inputs, outputs = case['inputs'], case['outputs']
    ports = ['input wire clk']
    ports += [f'input wire {vector(width)}{name}' for name, width in inputs]
    ports += [f"output {'wire' if name in ('ready', 'completed') else 'reg'} {vector(width)}{name}"
              for name, width in outputs]
    return f"module {case['top']}(\n    " + ',\n    '.join(ports) + '\n);\n' + body + 'endmodule\n'


def bench(case, rows):
    inputs, outputs = case['inputs'], case['outputs']
    fields = (*inputs, *outputs)
    declarations = ['module tb;', 'integer i=0; reg clk=0; always #5 clk=~clk;']
    declarations += [f'reg {vector(width)}{name}=0;' for name, width in inputs]
    declarations += [f'wire {vector(width)}{name};' for name, width in outputs]
    ports = ','.join(f'.{name}({name})' for name in ['clk', *(name for name, _ in fields)])
    declarations.append(f"{case['top']} dut({ports});")
    observed = ','.join(name for name, _ in outputs)
    declarations.append(f"wire {vector(sum(width for _, width in outputs))}obs={{{observed}}};")
    args = ', '.join(f'input {vector(width)}stim_{name}' for name, width in inputs)
    declarations.append(f'task tick({args}); begin')
    declarations.extend(f'    {name}=stim_{name};' for name, _ in inputs)
    declarations += ['    @(negedge clk); $display("OBS %0d %b",i,obs); i=i+1;',
                     'end endtask', 'initial begin repeat (2) @(negedge clk);']
    for row in rows:
        values = ','.join(f"{width}'h{value:x}" for (_, width), value in zip(inputs, row, strict=True))
        declarations.append(f'    tick({values});')
    declarations += ['$finish(0); end', 'initial #2000000 $fatal(1,"timeout");',
                     'endmodule', '']
    return '\n'.join(declarations)


def write_json(path, value):
    with path.open('x') as output:
        json.dump(value, output, sort_keys=True, indent=2)
        output.write('\n')


def case_ids():
    return [sha256(('independent-2026-synchronous:' + case['top']).encode()).hexdigest()[:16]
            for case in CASES]


def generate():
    DATA.mkdir(mode=0o700)
    projects = {}
    for which, (uid, case, reference) in enumerate(zip(case_ids(), CASES, MODELS, strict=True)):
        projects[uid] = {'repo': f'replication-{which + 1}/design', 'kind': 'synthetic'}
        root = DATA / uid
        (root / 'private/rtl').mkdir(parents=True)
        (root / 'public').mkdir()
        (root / 'stress').mkdir()
        (root / 'spec.md').write_text(case['spec'] + '\n')
        (root / 'public/unit.sv').write_text(design(case, range(len(case['mutations']))))
        (root / 'private/rtl/unit.sv').write_text(design(case, ()))
        for index, split in enumerate(SPLITS):
            rows = list(stimulus(which, index, case['inputs']))
            outputs = [name for name, _ in case['outputs']]
            expected = [bit_pattern(case['outputs'], output) for output in reference(rows)]
            write_json(root / split / 'case.json', dict(files=['unit.sv'], headers=[],
                       top=case['top'], observe=outputs[0], outputs=outputs, expected=expected))
            (root / split / 'bench.sv').write_text(bench(case, rows))
    (DATA / 'export').mkdir()
    write_json(DATA / 'ids.json', case_ids())
    write_json(DATA / 'export/projects.json', projects)


def frozen_files():
    return [ROOT / 'replication.py', *sorted(path for path in DATA.rglob('*') if path.is_file())]


def seal():
    return ''.join(f'{sha256(path.read_bytes()).hexdigest()}  {path.relative_to(ROOT)}\n'
                   for path in frozen_files())


def positions(case):
    offset = sum(width for _, width in case['outputs'])
    for _, width in case['outputs']:
        offset -= width
        yield ((1 << width) - 1) << offset


def preflight():
    from tools.v14r5.packet import identity, measure
    from tools.v14r2.isolation import read

    assert (ROOT / 'FROZEN.sha256').read_text() == seal(), 'freeze drift'
    report = {}
    simulation = shutil.which('iverilog')
    versions = subprocess.run([simulation, '-V'], capture_output=True, text=True, check=True)
    for uid, case in zip(case_ids(), CASES, strict=True):
        root = DATA / uid
        report[uid] = {}
        variants = [('original', tuple(range(len(case['mutations']))), None), ('fixed', (), None)]
        variants.extend((f'isolated_{i + 1}', (i,), lanes) for i, lanes in enumerate(case['lane_groups']))
        for split, (label, faults, lanes) in product(SPLITS, variants):
            with TemporaryDirectory() as td:
                packet = Path(td) / 'packet'
                packet.mkdir()
                for name in ('case.json', 'bench.sv'):
                    shutil.copyfile(root / split / name, packet / name)
                if label in ('original', 'fixed'):
                    location = 'public' if label == 'original' else 'private/rtl'
                    shutil.copyfile(root / location / 'unit.sv', packet / 'unit.sv')
                else:
                    (packet / 'unit.sv').write_text(design(case, faults))
                expected = read(packet / 'case.json')['expected']
                observed, width = measure(packet)
                assert width == sum(field_width for _, field_width in case['outputs'])
                diffs = [actual ^ target for actual, target in zip(observed, expected, strict=True)]
                errors = sum(bool(diff) for diff in diffs)
                by_output = [sum(bool(diff & mask) for diff in diffs) for mask in positions(case)]
                report[uid][f'{split}_{label}'] = dict(points=len(diffs), errors=errors, width=width,
                    tree=identity(packet), by_output=by_output)
                assert bool(errors) == (label != 'fixed'), (uid, split, label)
                if lanes is not None:
                    assert any(by_output[lane] for lane in lanes), (uid, split, label, by_output)
    assert (ROOT / 'FROZEN.sha256').read_text() == seal(), 'freeze drift'
    write_json(ROOT / 'preflight.json', {'iverilog': versions.stdout.splitlines()[0],
        'isolation': 'repository packet.measure, bwrap network and process namespaces',
        'freeze': sha256((ROOT / 'FROZEN.sha256').read_bytes()).hexdigest(), 'cases': report})


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('generate', 'preflight'))
    if parser.parse_args().action == 'generate':
        generate()
        with (ROOT / 'FROZEN.sha256').open('x') as output:
            output.write(seal())
    else:
        preflight()
