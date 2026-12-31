"""Build and qualify a frozen set of independently authored register-bank controls."""
from argparse import ArgumentParser
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import re
import shutil
from tempfile import TemporaryDirectory

from tools.v112.fixtures.common import read_selection, verify_data

SPLITS = ("public", "private", "stress")
VARIANTS = ("named", "anonymous")


@dataclass(frozen=True)
class Design:
    name: str
    inputs: tuple
    outputs: tuple
    logic: str
    faults: tuple
    spec: str
    witness: tuple
    oracle: object
    asynchronous: bool = False


def overlay_oracle(vectors):
    groups = [0, 0, 0, 0]
    for reset, low, high, base, overlay in vectors:
        if reset:
            groups[:] = [0] * 4
        else:
            if low:
                groups[:3] = [(base // (8 ** i)) % 8 for i in range(3)]
            if high:
                groups[1:] = [(overlay // (8 ** i)) % 8 for i in range(3)]
        yield groups[3] * 8 + groups[2], groups[1] * 8 + groups[0]


OVERLAY = Design(
    "mosaic_lanes",
    (("clear", 1), ("paint_low", 1), ("paint_high", 1), ("underlay", 9), ("overlay", 9)),
    (("upper", 6), ("lower", 6)),
    """
always @(posedge tick) begin
    if (clear) begin
        {upper, lower} <= 12'b0;
    end else begin
        if (paint_low) lower[2:0] <= underlay[2:0];
        if (paint_high) begin
            upper <= overlay[8:3];
        end else if (paint_low) begin
            upper[2:0] <= underlay[8:6];
        end
        if (paint_high) lower[5:3] <= overlay[2:0];
        else if (paint_low) lower[5:3] <= underlay[5:3];
    end
end
""",
    (("upper <= overlay[8:3];", "upper <= {overlay[8:6],underlay[8:6]};"),
     ("if (paint_high) lower[5:3] <= overlay[2:0];",
      "if (paint_high) lower[5:3] <= overlay[5:3];")),
    """The bank consists of four three-bit lanes. From least to most significant, the lanes sit in lower[2:0], lower[5:3], upper[2:0], and upper[5:3]. On a rising edge paint_low writes lanes 0, 1 and 2 from underlay in ascending order. The same edge can also assert paint_high, which writes lanes 1, 2 and 3 from overlay in ascending order and takes priority on the two overlapping lanes. An unselected lane holds its previous value. Synchronous clear has priority and zeroes the bank.""",
    ((0, 0, 0x070, 0x138), (1, 0, 0x195, 0x021), (0, 1, 0x1F0, 0x159),
     (1, 1, 0x003, 0x112), (0, 0, 0x1F8, 0x1FF)),
    overlay_oracle,
)


def refraction_oracle(vectors):
    scheduled = {}
    result = (0, 0)
    for cycle, (reset, valid, pixel) in enumerate(vectors):
        fresh = 0
        if reset:
            scheduled.clear()
            result = (0, 0)
        else:
            if cycle in scheduled:
                fresh, result = 1, scheduled.pop(cycle)
            if valid:
                left, right = divmod(pixel, 32)
                sway = (left - right) % 32
                scheduled[cycle + 3] = (left + right + 2, 2 * (sway % 16) + sway // 16)
        yield fresh, *result


REFRACTION = Design(
    "raster_refraction",
    (("clear", 1), ("pixel_valid", 1), ("pixel_pair", 10)),
    (("fresh", 1), ("glare", 7), ("offset", 5)),
    """
reg [2:0] pipeline_valid;
reg [6:0] lamp_add, lamp_bias, lamp_publish;
reg [4:0] vane_difference, vane_roll, vane_publish;
always @(posedge tick) begin
    if (clear) begin
        pipeline_valid <= 0;
        {lamp_add, lamp_bias, lamp_publish} <= 0;
        {vane_difference, vane_roll, vane_publish} <= 0;
        {fresh, glare, offset} <= 0;
    end else begin
        pipeline_valid <= {pipeline_valid[1:0],pixel_valid};
        lamp_add <= {2'b0,pixel_pair[9:5]} + {2'b0,pixel_pair[4:0]};
        vane_difference <= pixel_pair[9:5] - pixel_pair[4:0];
        lamp_bias <= lamp_add + 7'd2;
        vane_roll <= {vane_difference[3:0],vane_difference[4]};
        lamp_publish <= lamp_bias;
        vane_publish <= vane_roll;
        fresh <= pipeline_valid[2];
        if (pipeline_valid[2]) begin
            glare <= lamp_publish;
            offset <= vane_publish;
        end
    end
end
""",
    (("glare <= lamp_publish;", "glare <= lamp_bias;"),
     ("offset <= vane_publish;", "offset <= vane_roll;")),
    """Every rising edge with pixel_valid accepts the two unsigned five-bit fields in pixel_pair. Exactly three rising edges later fresh is high and that accepted pair produces glare and offset. glare is the sum of the two fields plus two. For offset subtract the low field from the high field modulo 32 and rotate the resulting five bits left by one position. Each edge without a due pair sets fresh to zero and preserves glare and offset. Synchronous clear overrides all work, cancels all outstanding pairs, and clears the outputs.""",
    ((0, 0x0C8), (1, 0x36A), (1, 0x25C), (0, 0x21A),
     (1, 0x347), (0, 0x122), (1, 0x3E0), (1, 0x225), (0, 0x178)),
    refraction_oracle,
)


def carousel_oracle(vectors):
    queue = []
    value = 0
    for reset, request, ready, record in vectors:
        delivered = 0
        if reset:
            queue.clear()
            value = 0
        else:
            if ready and queue:
                delivered, value = 1, queue.pop(0)
            if request and len(queue) < 2:
                queue.append(record)
        yield len(queue), delivered, value


CAROUSEL = Design(
    "parcel_carousel",
    (("clear", 1), ("request", 1), ("ready", 1), ("parcel", 7)),
    (("depth", 2), ("delivered", 1), ("receipt", 7)),
    """
reg [6:0] mailbox [0:1];
reg insert_slot, remove_slot;
wire remove_item = ready && (depth != 0);
wire insert_item = request && ((depth < 2) || remove_item);
always @(posedge tick) begin
    if (clear) begin
        depth <= 0;
        {insert_slot, remove_slot} <= 0;
        {delivered, receipt} <= 0;
        mailbox[0] <= 0;
        mailbox[1] <= 0;
    end else begin
        delivered <= remove_item;
        if (remove_item) begin
            receipt <= mailbox[remove_slot];
            remove_slot <= ~remove_slot;
        end
        if (insert_item) begin
            mailbox[insert_slot] <= parcel;
            insert_slot <= ~insert_slot;
        end
        case ({insert_item, remove_item})
            2'b10: depth <= depth + 1'b1;
            2'b01: depth <= depth - 1'b1;
            default: depth <= depth;
        endcase
    end
end
""",
    (("receipt <= mailbox[remove_slot];",
      "receipt <= (depth == 2 && insert_item) ? parcel : mailbox[remove_slot];"),
     ("insert_slot <= ~insert_slot;",
      "if (!remove_item) insert_slot <= ~insert_slot;")),
    """The carousel is a FIFO with two positions. ready removes the oldest pre-edge parcel if one exists, pulses delivered for that cycle, and writes its value to receipt. Otherwise delivered is zero and receipt holds. request appends parcel if a position is free after any removal. At full occupancy an edge may deliver the old head and accept a new tail together. At empty occupancy there is no immediate delivery of an accepted parcel. depth gives the resulting occupancy. Synchronous clear empties the carousel and zeros the outputs, taking precedence over request and ready.""",
    ((0, 1, 0x55), (1, 0, 0x12), (1, 0, 0x31), (1, 0, 0x44),
     (1, 1, 0x68), (1, 1, 0x73), (0, 1, 0x05), (0, 1, 0x7F), (0, 1, 0x21)),
    carousel_oracle,
)


def reservoir_oracle(vectors):
    seats = [0, 0]
    count = 0
    for reset, load, reserve, retire, units in vectors:
        if reset:
            seats, count = [0, 0], 0
        elif load:
            seats = [units, 0]
        else:
            issued = bool(reserve and seats[0])
            released = bool(retire and seats[1])
            seats[0] += released - issued
            seats[1] += issued - released
            count = (count + released) % 32
        yield *seats, count


RESERVOIR = Design(
    "capacity_ledger",
    (("clear", 1), ("reseed", 1), ("reserve_unit", 1), ("retire_unit", 1), ("budget", 3)),
    (("idle_units", 3), ("busy_units", 3), ("retired", 5)),
    """
wire issue = reserve_unit && (idle_units != 0);
wire release_unit = retire_unit && (busy_units != 0);
always @(posedge tick) begin
    if (clear) begin
        {idle_units, busy_units, retired} <= 11'b0;
    end else if (reseed) begin
        idle_units <= budget;
        busy_units <= 0;
    end else begin
        idle_units <= idle_units + {2'b0,release_unit} - {2'b0,issue};
        busy_units <= busy_units + {2'b0,issue} - {2'b0,release_unit};
        if (release_unit) retired <= retired + 1'b1;
    end
end
""",
    (("idle_units <= idle_units + {2'b0,release_unit} - {2'b0,issue};",
      "idle_units <= issue ? idle_units - 1'b1 : idle_units + {2'b0,release_unit};"),
     ("busy_units <= busy_units + {2'b0,issue} - {2'b0,release_unit};",
      "busy_units <= release_unit ? busy_units - 1'b1 : busy_units + {2'b0,issue};")),
    """Synchronous clear zeros idle_units, busy_units and the retired tally. Otherwise reseed updates idle_units to budget and zeros busy_units, preserving the tally. On other edges, reserve_unit accepts a reservation if pre-edge idle_units is positive, and retire_unit accepts a retirement if pre-edge busy_units is positive. Each reservation transfers one unit from idle to busy. Each retirement transfers one from busy to idle and increments retired modulo 32. Both accepted transfers apply on the same edge, leaving both resource counts unchanged while retired still advances.""",
    ((0, 1, 1, 7), (1, 1, 1, 4), (0, 1, 1, 2), (0, 1, 1, 3),
     (0, 0, 1, 0), (0, 0, 1, 7), (0, 1, 0, 5), (0, 0, 0, 1)),
    reservoir_oracle,
)


def scatter_oracle(vectors):
    board = [(0, 0)] * 4
    for reset, select_a, select_b, address_a, address_b, seed, trim in vectors:
        if reset:
            board = [(0, 0)] * 4
        else:
            if select_a:
                board[address_a] = divmod(seed, 16)
            if select_b:
                board[address_b] = (trim, board[address_b][1])
                neighbor = (address_b + 1) % 4
                board[neighbor] = (board[neighbor][0], trim ^ 15)
        yield tuple(16 * hi + lo for hi, lo in board)


SCATTER = Design(
    "trim_tiles",
    (("clear", 1), ("install", 1), ("spread", 1), ("install_tile", 2), ("spread_tile", 2),
     ("base_tile", 8), ("trim_code", 4)),
    (("tile_0", 8), ("tile_1", 8), ("tile_2", 8), ("tile_3", 8)),
    """
reg [7:0] tiles [0:3];
wire [1:0] following_tile = spread_tile + 1'b1;
assign tile_0 = tiles[0];
assign tile_1 = tiles[1];
assign tile_2 = tiles[2];
assign tile_3 = tiles[3];
always @(posedge tick) begin
    if (clear) begin
        tiles[0] <= 0;
        tiles[1] <= 0;
        tiles[2] <= 0;
        tiles[3] <= 0;
    end else begin
        if (install) tiles[install_tile] <= base_tile;
        if (spread) begin
            tiles[spread_tile][7:4] <= trim_code;
            tiles[following_tile][3:0] <= ~trim_code;
        end
    end
end
""",
    (("tiles[spread_tile][7:4] <= trim_code;",
      "tiles[install_tile][7:4] <= trim_code;"),
     ("tiles[following_tile][3:0] <= ~trim_code;",
      "tiles[following_tile][3:0] <= trim_code;")),
    """Four eight-bit tiles are exposed in index order. On a rising edge install replaces the selected tile with base_tile. On the same edge spread can write trim_code to the high nibble of spread_tile and the four-bit complement of trim_code to the low nibble of the following tile. Following wraps from tile 3 to tile 0. When both operations address the same nibble, the spread wins for that nibble. All other nibbles retain their previous values. Synchronous clear takes precedence and zeros every tile.""",
    ((0, 0, 3, 0, 0x29, 6), (1, 0, 2, 0, 0x19, 7), (0, 1, 0, 3, 0x39, 0xB),
     (1, 1, 2, 2, 0xC3, 0x5), (1, 1, 0, 3, 0x14, 0xA), (0, 1, 1, 0, 0xEA, 0xD)),
    scatter_oracle,
)


def flags_oracle(vectors):
    waiting = set()
    history = set()
    for reset, freeze, incoming, confirm in vectors:
        if reset:
            waiting.clear()
            history.clear()
        elif not freeze:
            seen = {bit for bit in range(6) if incoming & (1 << bit)}
            approved = {bit for bit in range(6) if confirm & (1 << bit)}
            history.update(waiting & approved)
            waiting.difference_update(approved)
            waiting.update(seen)
        yield tuple(sum(1 << bit for bit in field) for field in (waiting, history))


FLAGS = Design(
    "arrival_flags",
    (("clear", 1), ("freeze_bank", 1), ("edges", 6), ("acks", 6)),
    (("pending", 6), ("closed", 6)),
    """
always @(posedge tick or posedge clear) begin
    if (clear) begin
        pending <= 0;
        closed <= 0;
    end else if (!freeze_bank) begin
        pending <= (pending & ~acks) | edges;
        closed <= closed | (pending & acks);
    end
end
""",
    (("pending <= (pending & ~acks) | edges;", "pending <= (pending | edges) & ~acks;"),
     ("closed <= closed | (pending & acks);", "closed <= closed | ((pending | edges) & acks);")),
    """Active-high asynchronous clear immediately empties both masks. A rising edge while freeze_bank is set holds both masks. Otherwise, each ack clears its previously pending channel and latches a one in that channel's closed history if it was pending before the edge. A new incoming edge sets pending whether or not that channel is also acknowledged. A simultaneous first arrival and ack therefore leaves a new pending entry and no closure for that entry. Closed bits are sticky until clear.""",
    ((0, 0, 0x09), (0, 0x29, 0x29), (1, 0x14, 0x29), (0, 0x24, 0x29),
     (0, 0x1A, 0x05), (0, 0x02, 0x02), (0, 0, 0)),
    flags_oracle,
    asynchronous=True,
)


def flywheel_oracle(vectors):
    speed = 8
    turns = rejects = 0
    for reset, accelerate, brake, mass, wait in vectors:
        if reset:
            speed, turns, rejects = 8, 0, 0
        elif not wait:
            requested = speed + accelerate * mass - brake * (mass + 1)
            if 0 <= requested <= 15:
                speed = requested
                turns = (turns + int(accelerate or brake)) % 16
            else:
                rejects = (rejects + 1) % 8
        yield speed, turns, rejects


FLYWHEEL = Design(
    "flywheel_trim",
    (("clear", 1), ("accelerate", 1), ("brake", 1), ("weight", 3), ("wait_hold", 1)),
    (("speed", 4), ("turns", 4), ("rejections", 3)),
    """
wire signed [5:0] impulse = accelerate ? $signed({3'b0,weight}) : 6'sd0;
wire signed [5:0] drag = brake ? $signed({3'b0,weight}) + 6'sd1 : 6'sd0;
wire signed [5:0] target_speed = $signed({2'b0,speed}) + impulse - drag;
wire admissible = (target_speed >= 0) && (target_speed <= 15);
always @(posedge tick) begin
    if (clear) begin
        speed <= 4'd8;
        {turns, rejections} <= 0;
    end else if (!wait_hold && (accelerate || brake)) begin
        if (admissible) begin
            speed <= target_speed[3:0];
            turns <= turns + 1'b1;
        end else begin
            rejections <= rejections + 1'b1;
        end
    end
end
""",
    (("turns <= turns + 1'b1;", "turns <= turns + {3'b0,accelerate};"),
     ("rejections <= rejections + 1'b1;", "rejections <= rejections + {2'b0,brake};")),
    """Synchronous clear initializes speed to eight and clears turns and rejections. wait_hold blocks updates. When either command is asserted on another rising edge, compute a single tentative result from the pre-edge speed, adding weight for accelerate and subtracting weight plus one for brake. Both effects apply to a simultaneous command. A tentative result from zero through fifteen is stored and increments turns modulo 16. Otherwise speed and turns hold and rejections increments modulo 8. Idle edges hold all outputs.""",
    ((0, 1, 2, 0), (1, 0, 7, 0), (1, 0, 7, 0), (1, 1, 7, 0),
     (0, 1, 7, 1), (0, 1, 7, 0), (0, 1, 7, 0), (1, 0, 2, 0)),
    flywheel_oracle,
)

DESIGNS = (OVERLAY, REFRACTION, CAROUSEL, RESERVOIR, SCATTER, FLAGS, FLYWHEEL)


TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|\$[A-Za-z_]\w*|\d+' + "'" +
                   r'[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+|[A-Za-z_]\w*')
KEYWORDS = frozenset("""
always assign begin case default else end endcase endmodule for if initial input integer
logic module or output posedge reg signed tb wire
""".split())


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2) + "\n")


def read_json(path):
    return json.loads(path.read_text())


def rename(text, mapping):
    return TOKEN.sub(lambda token: mapping.get(token.group(), token.group()), text)


def anonymizer(source, seed):
    names = sorted({part for part in TOKEN.findall(source)
                    if re.fullmatch(r"[A-Za-z_]\w*", part)} - KEYWORDS)
    random = Random(seed)
    return dict(zip(names, [f"x{code:05x}" for code in random.sample(
        range(0x10000, 0xFFFFF), len(names))], strict=True))


def literal(width, value):
    return f"{width}'h{value:x}"


def packed(fields, values):
    word = 0
    for (_, width), value in zip(fields, values, strict=True):
        assert 0 <= value < 2**width, (width, value)
        word = word * 2**width + value
    return word


def source(design, faults=()):
    ports = ["input wire tick"]
    ports.extend(f"input wire [{width - 1}:0] {name}" for name, width in design.inputs)
    ports.extend(f"output logic [{width - 1}:0] {name}" for name, width in design.outputs)
    logic = design.logic.strip()
    for index in faults:
        original, fault = design.faults[index]
        assert logic.count(original) == 1, original
        logic = logic.replace(original, fault)
    return f"module {design.name}(\n    " + ",\n    ".join(ports) + "\n);\n" + logic + "\nendmodule\n"


def generate_rows(design, seed, length):
    random = Random(seed)
    widths = [width for _, width in design.inputs[1:]]
    rows = [(1, *(random.getrandbits(width) for width in widths))]
    for case_number in range(length):
        reset = case_number > 0 and random.randrange(17) == 0
        row = [random.getrandbits(width) for width in widths]
        if design is RESERVOIR and case_number % 7:
            row[0] = 0
        if design is FLAGS and case_number % 3:
            row[0] = 0
        rows.append((int(reset), *row))
    position = random.randrange(1, length // 2)
    reset = (1, *(random.getrandbits(width) for width in widths))
    rows[position:position] = [reset, *((0, *row) for row in design.witness)]
    return rows


def testbench(design, rows):
    input_width = sum(width for _, width in design.inputs)
    output_width = sum(width for _, width in design.outputs)
    ports = [name for name, _ in design.inputs]
    pins = ["tick", *ports, *(name for name, _ in design.outputs)]
    lines = ["module tb;", "reg tick = 1'b0;"]
    lines += [f"reg [{width - 1}:0] {name};" for name, width in design.inputs]
    lines += [f"wire [{width - 1}:0] {name};" for name, width in design.outputs]
    lines += [
        f"wire [{output_width - 1}:0] sample_bus;",
        "assign sample_bus = {" + ", ".join(name for name, _ in design.outputs) + "};",
        f"reg [{input_width - 1}:0] itinerary [0:{len(rows) - 1}];",
        "integer cursor;",
        "integer checkpoint = 0;",
        f"{design.name} workstation (" + ", ".join(f".{pin}({pin})" for pin in pins) + ");",
        "initial begin",
    ]
    lines += [f"    itinerary[{i}] = {literal(input_width, packed(design.inputs, row))};"
              for i, row in enumerate(rows)]
    lines += [
        f"    for (cursor = 0; cursor < {len(rows)}; cursor = cursor + 1) begin",
        "        #2;",
        "        {" + ", ".join(ports) + "} = itinerary[cursor];",
        "        #2;",
    ]
    if design.asynchronous:
        lines += [
            f"        if ({ports[0]}) begin",
            '            $display("OBS %0d %b", checkpoint, sample_bus);',
            "            checkpoint = checkpoint + 1;",
            "        end",
        ]
    lines += [
        "        tick = 1'b1;",
        "        #2;",
        '        $display("OBS %0d %b", checkpoint, sample_bus);',
        "        checkpoint = checkpoint + 1;",
        "        tick = 1'b0;",
        "    end",
        "    $finish(0);",
        "end",
        "endmodule",
    ]
    return "\n".join(lines) + "\n"


def expected_words(design, rows):
    expected = []
    for row, values in zip(rows, design.oracle(rows), strict=True):
        result = packed(design.outputs, values)
        if design.asynchronous and row[0]:
            expected.append(result)
        expected.append(result)
    return expected


def generate(base):
    selection = read_selection("topology")
    assert [design.name for design in DESIGNS] == selection["designs"]
    assert list(selection["splits"]) == list(SPLITS)
    assert selection["variants"] == list(VARIANTS)
    base.mkdir(mode=0o700)
    projects, cases = {}, []
    for number, design in enumerate(DESIGNS, start=1):
        correct = source(design)
        buggy = source(design, range(len(design.faults)))
        split_rows = {
            split: generate_rows(design, options["seed"] + selection["seed_stride"] * number,
                                 options["length"])
            for split, options in selection["splits"].items()
        }
        split_benches = {split: testbench(design, rows) for split, rows in split_rows.items()}
        aliases = anonymizer(correct + buggy + "".join(split_benches.values()),
                             selection["alias_seed_base"] + number)
        assert len(set(split_benches.values())) == len(SPLITS)
        for variant in VARIANTS:
            mapping = aliases if variant == "anonymous" else {}
            identifier = sha256(f"new-topology-independent/{number}/{variant}".encode()).hexdigest()[:16]
            root = base / identifier
            top = rename(design.name, mapping)
            filename = f"{top}.sv"
            outputs = [rename(name, mapping) for name, _ in design.outputs]
            projects[identifier] = dict(kind="synthetic", repo=f"new-topology-{number}/design",
                                        variant=variant)
            cases.append(identifier)
            (root / "public").mkdir(parents=True, mode=0o700)
            (root / "private" / "rtl").mkdir(parents=True)
            (root / "public" / filename).write_text(rename(buggy, mapping))
            (root / "private" / "rtl" / filename).write_text(rename(correct, mapping))
            spec = design.spec + "\n\nOutput packing, most significant first: "
            spec += ", ".join(name for name, _ in design.outputs) + ".\n"
            (root / "spec.md").write_text(rename(spec, mapping))
            for split, rows in split_rows.items():
                folder = root / split
                folder.mkdir(exist_ok=True)
                (folder / "bench.sv").write_text(rename(split_benches[split], mapping))
                write_json(folder / "case.json", dict(top=top, observe=outputs[0], outputs=outputs,
                    files=[filename], headers=[], expected=expected_words(design, rows)))

    write_json(base / "ids.json", cases)
    write_json(base / "export" / "projects.json", projects)


def screen(root, design, check_faults, mode):
    from tools.v110.compat import profile
    from tools.v14r5.packet import measure

    observations = {}
    with profile(mode):
        for split in SPLITS:
            case = read_json(root / split / "case.json")
            filename, = case["files"]
            expected = case["expected"]
            with TemporaryDirectory() as temporary:
                sandbox = Path(temporary) / "case"
                shutil.copytree(root / "public", sandbox)
                for artifact in ("bench.sv", "case.json"):
                    shutil.copyfile(root / split / artifact, sandbox / artifact)
                before, width = measure(sandbox)
                assert any(value == goal for value, goal in zip(before, expected, strict=True))
                independent = []
                if check_faults:
                    for fault in range(len(design.faults)):
                        (sandbox / filename).write_text(source(design, (fault,)))
                        partial, partial_width = measure(sandbox)
                        assert width == partial_width and partial != expected, (split, fault)
                        independent.append(sum(value != goal for value, goal in
                                               zip(partial, expected, strict=True)))
            observations[split] = dict(original=before, width=width, oracle=expected,
                                       individual_fault_differences=independent)
    return observations


def qualify(base, report_path):
    from tools.v110.preflight import qualify as preflight
    from tools.v110.replica.observer import record

    projects = read_json(base / "export" / "projects.json")
    receipts, pairs = {}, {}
    for identifier, metadata in projects.items():
        root = base / identifier
        design_number = int(metadata["repo"].split("-")[-1].split("/")[0])
        design = DESIGNS[design_number - 1]
        try:
            receipt = preflight(root, observer=record, strict_replay=False)
            observations = screen(root, design, metadata["variant"] == "named", receipt["profile"])
            for split, row in observations.items():
                tests = receipt["checks"][split]
                tests["matching_original_points"] = tests["points"] - tests["original_errors"]
                tests["individual_fault_differences"] = row.pop("individual_fault_differences")
            pairs.setdefault(metadata["repo"], {})[metadata["variant"]] = observations
        except Exception as error:
            stderr = getattr(error, "stderr", b"") or b""
            receipt = dict(error=f"{type(error).__name__}: {error}",
                           stderr=stderr.decode(errors="replace"))
        receipts[identifier] = receipt
        print(f"{identifier} {receipt.get('profile', 'error')}", flush=True)

    equivalence = {repo: set(pair) == set(VARIANTS) and pair["named"] == pair["anonymous"]
                   for repo, pair in pairs.items()}
    verified_pairs = sum(equivalence.values())
    verify_data(base, "topology")
    write_json(report_path, dict(cases=receipts, pairs=equivalence,
                                                  verified_pairs=verified_pairs))
    assert verified_pairs == len(DESIGNS), "fixture qualification failed"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("generate", "qualify"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    arguments = parser.parse_args()
    if arguments.action == "generate":
        generate(arguments.out)
    verify_data(arguments.out, "topology")
    if arguments.action == "qualify":
        if arguments.report is None:
            parser.error("--report is required for qualification")
        qualify(arguments.out, arguments.report)
