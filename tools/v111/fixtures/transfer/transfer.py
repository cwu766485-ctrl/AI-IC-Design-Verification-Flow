"""Create, freeze and qualify four independent transfer fixtures."""
import argparse
from collections import deque
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from random import Random
import re
import shutil
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
SPLITS = ("public", "private", "stress")
VARIANTS = ("named", "anonymous")


def json_write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def json_read(path):
    return json.loads(path.read_text())


FIRST = """
module relay_session(
    input wire clock, reset, offer, verdict, channel_open,
    input wire [6:0] reading, input wire [4:0] station,
    output reg [1:0] phase,
    output reg [6:0] exported_reading, output reg [4:0] exported_station
);
localparam REST=2'd0, COLLECT=2'd1, RECOVER=2'd2;
always @(posedge clock) begin
    if (reset) begin
        phase <= REST;
        exported_reading <= 0;
        exported_station <= 0;
    end else begin
        case (phase)
            REST: if (offer) phase <= COLLECT;
            COLLECT: if (verdict) phase <= RECOVER;
            RECOVER: if (!offer) phase <= REST;
            default: phase <= REST;
        endcase
        if (phase == COLLECT && channel_open) begin
            exported_reading <= reading;
            exported_station <= station;
        end
    end
end
endmodule
"""


def session_score(rows):
    phase, packet = 0, (0, 0)
    for clear, request, confirmation, permit, value, tag in rows:
        if clear:
            phase, packet = 0, (0, 0)
        elif phase == 0 and request:
            phase = 1
        elif phase == 1 and confirmation and permit:
            phase, packet = 2, (value, tag)
        elif phase == 2 and not request:
            phase = 0
        yield phase, *packet


SECOND = """
module batch_tally(
    input wire clock, reset, reload, consume, stamped,
    input wire [2:0] allocation,
    input wire [5:0] weight, input wire [4:0] badge,
    output reg [2:0] available,
    output reg [5:0] total, output reg [4:0] digest_badge
);
wire [5:0] increased;
assign increased = total + weight;
always @(posedge clock) begin
    if (reset) begin
        available <= 0;
        total <= 0;
        digest_badge <= 0;
    end else if (reload) begin
        available <= allocation;
    end else begin
        if (available != 0 && consume)
            available <= available - 1'b1;
        if (available != 0 && stamped) begin
            total <= increased;
            digest_badge <= digest_badge ^ badge;
        end
    end
end
endmodule
"""


def tally_score(rows):
    balance = weight_sum = signature = 0
    for clear, refill, debit, checksum_ok, limit, weight, token in rows:
        if clear:
            balance = weight_sum = signature = 0
        elif refill:
            balance = limit
        elif balance and debit and checksum_ok:
            balance -= 1
            weight_sum = (weight_sum + weight) % 64
            signature ^= token
        yield balance, weight_sum, signature


THIRD = """
module aperture_chain(
    input wire clock, reset, load, traverse, report,
    input wire [5:0] magnitude, input wire [4:0] sector, input wire [3:0] colour,
    output reg fresh, output reg [5:0] measured,
    output reg [4:0] bearing, output reg [3:0] tint
);
reg [5:0] lens_magnitude, buffer_magnitude;
reg [4:0] lens_sector, buffer_sector;
reg [3:0] lens_colour, buffer_colour;
reg lens_full, buffer_full;
always @(posedge clock) begin
    if (reset) begin
        {lens_magnitude,lens_sector,lens_colour,lens_full} <= 0;
        {buffer_magnitude,buffer_sector,buffer_colour,buffer_full} <= 0;
        {fresh,measured,bearing,tint} <= 0;
    end else begin
        fresh <= 0;
        if (load) begin
            {lens_magnitude,lens_sector,lens_colour} <= {magnitude,sector,colour};
            lens_full <= 1;
        end
        if (traverse) begin
            {buffer_magnitude,buffer_sector,buffer_colour,buffer_full}
                <= {lens_magnitude,lens_sector,lens_colour,lens_full};
        end
        if (report && buffer_full) begin
            fresh <= 1;
            measured <= lens_magnitude;
            bearing <= buffer_sector;
            tint <= lens_colour;
        end
    end
end
endmodule
"""


def aperture_score(rows):
    source = staged = None
    output = (0, 0, 0)
    for clear, ingest, move, publish, m, s, c in rows:
        fresh = 0
        if clear:
            source = staged = None
            output = (0, 0, 0)
        else:
            if publish and staged is not None:
                fresh, output = 1, staged
            if move:
                staged = source
            if ingest:
                source = (m, s, c)
        yield fresh, *output


FOURTH = """
module folded_codes(
    input wire clock, reset, advance, flush, emit,
    input wire [11:0] token,
    output reg emitted, output reg [4:0] energy,
    output reg [3:0] quadrant, output reg [3:0] checkbits
);
reg [11:0] entrance, fold, center, trail;
reg [3:0] occupied;
always @(posedge clock) begin
    if (reset) begin
        {entrance,fold,center,trail,occupied} <= 0;
        {emitted,energy,quadrant,checkbits} <= 0;
    end else begin
        emitted <= 0;
        if (flush) occupied <= 0;
        else begin
            if (advance) begin
                {entrance,fold,center,trail} <= {token,entrance,fold,center};
                occupied <= {occupied[2:0],1'b1};
            end
            if (emit && occupied[2]) begin
                emitted <= 1;
                energy <= {1'b0,fold[11:8]} + {1'b0,center[7:4]};
                quadrant <= {center[0],center[3:1]};
                checkbits <= trail[11:8] ^ trail[3:0];
            end
        end
    end
end
endmodule
"""


def folded_score(rows):
    history = deque([None] * 4, maxlen=4)
    output = (0, 0, 0)
    for clear, push, discard, send, token in rows:
        fresh = 0
        if clear or discard:
            history = deque([None] * 4, maxlen=4)
            if clear:
                output = (0, 0, 0)
        else:
            selected = history[2]
            if send and selected is not None:
                upper, rest = divmod(selected, 256)
                middle, lower = divmod(rest, 16)
                rotated = (lower // 2) + 8 * (lower % 2)
                output = upper + middle, rotated, upper ^ lower
                fresh = 1
            if push:
                history.appendleft(token)
        yield fresh, *output


DESIGNS = (
    dict(top="relay_session", source=FIRST, score=session_score,
         inputs=dict(reset=1, offer=1, verdict=1, channel_open=1, reading=7, station=5),
         outputs=dict(phase=2, exported_reading=7, exported_station=5),
         repairs=(("if (verdict) phase", "if (verdict && channel_open) phase"),
                  ("COLLECT && channel_open)", "COLLECT && verdict && channel_open)")),
         spec="""At reset the phase is 0 and both exported fields are zero. From phase 0 an offer enters phase 1. In phase 1, confirmation and channel permission must both be true at the sampling edge. The same accepted edge advances to phase 2 and exports both input fields. Each condition on its own leaves the phase and fields unchanged. In phase 2 a low offer returns the phase to 0. The exported fields hold outside a successful acceptance."""),
    dict(top="batch_tally", source=SECOND, score=tally_score,
         inputs=dict(reset=1, reload=1, consume=1, stamped=1, allocation=3, weight=6, badge=5),
         outputs=dict(available=3, total=6, digest_badge=5),
         repairs=(("!= 0 && consume)", "!= 0 && consume && stamped)"),
                  ("!= 0 && stamped)", "!= 0 && stamped && consume)")),
         spec="""Reset clears the available quota and both accumulated fields. Reload takes priority and installs the requested quota without changing the fields. Otherwise a debit requires positive quota, consume, and stamped. A successful debit subtracts one quota, adds the current weight modulo 64 and XORs the current badge into the badge digest on the same edge. An unsuccessful debit preserves all three registers."""),
    dict(top="aperture_chain", source=THIRD, score=aperture_score,
         inputs=dict(reset=1, load=1, traverse=1, report=1, magnitude=6, sector=5, colour=4),
         outputs=dict(fresh=1, measured=6, bearing=5, tint=4),
         repairs=(("measured <= lens_magnitude;", "measured <= buffer_magnitude;"),
                  ("tint <= lens_colour;", "tint <= buffer_colour;")),
         spec="""Reset clears both validity bits and all exported fields. A load captures all three live fields into the first slot and makes it valid. Traverse independently copies the first slot's pre-edge validity and three fields into the second slot. With report asserted and a valid second slot, publish all three pre-edge second-slot fields and pulse fresh. Without such a report, fresh is low and the fields hold. Simultaneous actions each read their designated pre-edge slot."""),
    dict(top="folded_codes", source=FOURTH, score=folded_score,
         inputs=dict(reset=1, advance=1, flush=1, emit=1, token=12),
         outputs=dict(emitted=1, energy=5, quadrant=4, checkbits=4),
         repairs=(("{1'b0,fold[11:8]}", "{1'b0,center[11:8]}"),
                  ("trail[11:8] ^ trail[3:0]", "center[11:8] ^ center[3:0]")),
         spec="""After reset the four-position history is empty and outputs are zero. Advance shifts in a new 12-bit token. Flush clears history validity and suppresses publication and advance on that edge while keeping past output fields. An emit request with a filled third position publishes the token in that position immediately before the active edge. From this one token, energy is the sum of the upper and middle nibbles, quadrant rotates the low nibble right by one, and checkbits XORs the upper and low nibbles. Emitted pulses only on publication and the data holds between publications."""),
)


def stimulus(index, split):
    rng = Random(0x19A7 + 719 * index + 4093 * split)
    widths = tuple(DESIGNS[index]["inputs"].values())
    blank = (0,) * (len(widths) - 1)
    rows = [(1, *blank)]
    if index == 0:
        rows.extend((0, *values) for values in (
            (1, 0, 0, 43, 3), (0, 0, 1, 18, 22), (1, 1, 0, 70, 8),
            (1, 1, 1, 29, 11), (0, 0, 0, 11, 29),
            (1, 0, 0, 13, 14), (0, 1, 1, 94, 20)))
    elif index == 1:
        rows.extend((0, *values) for values in (
            (1, 0, 0, 4, 0, 0), (0, 1, 0, 0, 39, 7), (0, 0, 1, 0, 22, 19),
            (0, 1, 1, 0, 51, 28), (0, 1, 1, 0, 32, 7)))
    elif index == 2:
        rows.extend((0, *values) for values in (
            (1, 0, 0, 45, 18, 5), (1, 1, 0, 16, 9, 12),
            (0, 0, 1, 11, 22, 8), (1, 1, 1, 33, 19, 4),
            (0, 0, 1, 48, 20, 9)))
    else:
        rows.extend((0, 1, 0, 1, token) for token in (0xA37, 0xC28, 0x149, 0xE6B, 0x7F1, 0x24D))
    for i in range((29, 54, 97)[split]):
        if i and i % (12 + 2 * split) == 0:
            rows.append((1, *blank))
        else:
            inputs = [rng.getrandbits(width) for width in widths[1:]]
            if index == 1:
                inputs[0] &= int(i % 4 == 0)
            if index == 3:
                inputs[1] &= int(i % 11 == 0)
            rows.append((0, *inputs))
    return rows


def bits(width, value):
    return f"{width}'d{value}"


def bench_for(design, rows):
    ports, outputs = design["inputs"], design["outputs"]
    total = sum(outputs.values())
    body = ["module tb;", "integer checkpoint = 0;", "reg clock = 0;",
            "always #5 clock = ~clock;"]
    for name, width in ports.items():
        body.append(f"reg [{width-1}:0] {name} = {bits(width, int(name == 'reset'))};")
    for name, width in outputs.items():
        body.append(f"wire [{width-1}:0] {name};")
    body.append(f"wire [{total-1}:0] readings = {{{','.join(outputs)}}};")
    binds = ", ".join(f".{name}({name})" for name in ("clock", *ports, *outputs))
    body.append(f"{design['top']} appliance({binds});")
    args = ", ".join(f"input [{w-1}:0] drive_{n}" for n, w in ports.items())
    body.extend((f"task step({args}); begin",
                 *[f"    {n} = drive_{n};" for n in ports],
                 "    @(negedge clock);",
                 '    $display("OBS %0d %b",checkpoint,readings);',
                 "    checkpoint = checkpoint + 1;",
                 "end endtask", "initial begin", "    @(negedge clock);"))
    for row in rows:
        args = ",".join(bits(w, v) for w, v in zip(ports.values(), row, strict=True))
        body.append(f"    step({args});")
    body.extend(("    $finish(0);", "end", 'initial #2000000 $fatal(1,"timeout");', "endmodule"))
    return "\n".join(body) + "\n"


TOKEN = re.compile(r'"[^"\n]*"|\$[A-Za-z_]\w*|\d+\'[bdhoBDHO][0-9a-fA-F_xXzZ?]+|[A-Za-z_]\w*')
FIXED_WORDS = frozenset(("module", "endmodule", "input", "output", "wire", "reg", "begin",
                         "end", "always", "if", "else", "case", "endcase", "default",
                         "localparam", "assign", "posedge", "negedge", "task", "endtask",
                         "integer", "initial", "tb"))


def rename_map(source, index):
    names = sorted({t for t in TOKEN.findall(source) if re.fullmatch(r"[A-Za-z_]\w*", t)}
                   - FIXED_WORDS)
    rng = Random(817423 + index)
    codes = rng.sample(range(0x1000, 0xFFFF), len(names))
    return dict(zip(names, (f"q{v:04x}" for v in codes), strict=True))


def renamed(source, labels):
    return TOKEN.sub(lambda m: labels.get(m[0], m[0]), source)


def generate(root):
    out = root / "data"
    out.mkdir(mode=0o700)
    projects = {}
    for index, design in enumerate(DESIGNS):
        broken = design["source"].strip() + "\n"
        fixed = broken
        for old, new in design["repairs"]:
            assert fixed.count(old) == 1, old
            fixed = fixed.replace(old, new)
        packets = []
        for split in range(len(SPLITS)):
            rows = stimulus(index, split)
            expected = []
            for observations in design["score"](rows):
                packed = 0
                for width, value in zip(design["outputs"].values(), observations, strict=True):
                    assert 0 <= value < 1 << width
                    packed = (packed << width) | value
                expected.append(packed)
            packets.append((bench_for(design, rows), expected))
        labels = rename_map(broken + fixed + "".join(bench for bench, _ in packets), index)
        for variant in VARIANTS:
            uid = sha256(f"transfer-111/{index}/{variant}".encode()).hexdigest()[:16]
            path = out / uid
            projects[uid] = dict(repo=f"transfer-{index+1}/design", kind="synthetic", variant=variant)
            mapping = labels if variant == "anonymous" else {}
            (path / "public").mkdir(parents=True, mode=0o700)
            (path / "private/rtl").mkdir(parents=True, mode=0o700)
            filename = mapping.get(design["top"], design["top"]) + ".sv"
            (path / "public" / filename).write_text(renamed(broken, mapping))
            (path / "private/rtl" / filename).write_text(renamed(fixed, mapping))
            spec = design["spec"] + "\n\nOutput signals in observation order: " + ", ".join(design["outputs"])
            (path / "spec.md").write_text(renamed(spec, mapping) + ".\n")
            outputs = [mapping.get(n, n) for n in design["outputs"]]
            for split, (bench, expected) in zip(SPLITS, packets, strict=True):
                target = path / split
                target.mkdir(exist_ok=True)
                (target / "bench.sv").write_text(renamed(bench, mapping))
                json_write(target / "case.json", dict(top=mapping.get(design["top"], design["top"]),
                    observe=outputs[0], outputs=outputs, files=[filename], headers=[], expected=expected))
    json_write(out / "ids.json", list(projects))
    json_write(out / "export/projects.json", projects)


def hashes(root):
    files = [root / "transfer.py", *sorted((root / "data").rglob("*"))]
    return {str(p.relative_to(root)): sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()}


def verify(root):
    assert json_read(root / "freeze.json") == hashes(root), "frozen fixture drift"


def qualify_all(root):
    from tools.v110.compat import profile
    from tools.v110.preflight import qualify
    from tools.v110.replica.observer import record
    from tools.v14r5.packet import measure

    verify(root)
    outcomes = {}
    pairs = {}
    for uid, meta in json_read(root / "data/export/projects.json").items():
        path = root / "data" / uid
        try:
            outcomes[uid] = qualify(path, observer=record, strict_replay=False)
            with profile(outcomes[uid]["profile"]):
                traces = {}
                for split in SPLITS:
                    with TemporaryDirectory() as tmp:
                        folder = Path(tmp) / "packet"
                        shutil.copytree(path / "public", folder)
                        for filename in ("case.json", "bench.sv"):
                            shutil.copyfile(path / split / filename, folder / filename)
                        case = json_read(folder / "case.json")
                        before = measure(folder)
                        for filename in case["files"]:
                            shutil.copyfile(path / "private/rtl" / filename, folder / filename)
                        after = measure(folder)
                    traces[split] = dict(expected=case["expected"], before=before, after=after)
            pairs.setdefault(meta["repo"], {})[meta["variant"]] = traces
        except Exception as exc:
            diagnostic = getattr(exc, "stderr", b"") or b""
            outcomes[uid] = dict(error=f"{type(exc).__name__}: {exc}", stderr=diagnostic.decode(errors="replace"))
        print(uid, outcomes[uid].get("profile", "error"), flush=True)
    pair_results = {
        repo: dict(qualified=set(variants) == set(VARIANTS),
                   equivalent=variants.get("named") == variants.get("anonymous"))
        for repo, variants in pairs.items()
    }
    verify(root)
    json_write(root / "qualification.json", dict(cases=outcomes, pairs=pair_results))
    assert len(pair_results) == len(DESIGNS) and all(
        item["qualified"] and item["equivalent"] for item in pair_results.values()
    ), "qualification or equality failed"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("freeze", "verify", "qualify"))
    args = parser.parse_args()
    if args.action == "freeze":
        assert not (ROOT / "freeze.json").exists(), "already frozen"
        generate(ROOT)
        json_write(ROOT / "freeze.json", hashes(ROOT))
    elif args.action == "verify":
        verify(ROOT)
    else:
        qualify_all(ROOT)
