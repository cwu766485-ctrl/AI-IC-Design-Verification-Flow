"""Evaluator-only, offline source adapter for three fixed public RTL projects.

The source cache is populated externally and its files are used by digest only.
The predictor must not import this module, access this cache or view site lists.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random

from pyslang import syntax

CONFIG = Path(__file__).resolve().parents[2] / "configs/v1.4/r3/open.json"
PLAN = json.loads(CONFIG.read_text())


def _require(ok, why):
    if not ok:
        raise ValueError(why)


def _source(filename, digest):
    root = Path(os.environ["AICFLOW_R3_UPSTREAM"])
    path = root / filename
    _require(path.is_file() and not path.is_symlink(), "missing pinned source")
    raw = path.read_bytes()
    _require(sha256(raw).hexdigest() == digest, "upstream drift")
    return raw.decode("ascii")


def _edit(text, site):
    number, before, after = site
    lines = text.splitlines()
    _require(lines[number - 1].count(before) == 1 and before != after, "unexpected site")
    lines[number - 1] = lines[number - 1].replace(before, after)
    return "\n".join(lines) + "\n"


def _reference(project):
    text = _source(Path(project["file"]).name, project["sha256"])
    _require(project["notice"] in text, "missing license")
    for edit in project["specialize"]:
        text = _edit(text, edit)
    # Retain the in-file notices and line numbers. Exclude the optional
    # non-synthesizable FORMAL branch as a separate, unavailable checker.
    if project["license"] == "Apache-2.0":
        lines = text.splitlines()
        _require(lines[243].startswith("`ifdef") and lines[-1] == "endmodule", "unexpected footer")
        text = "\n".join(lines[:243]) + "\n" * (len(lines) - 244) + "endmodule\n"
    if project.get("notice_file"):
        note = _source(project["repo"].split("/")[1] + "-" + project["notice_file"],
                       project["notice_sha256"])
        text += "\n/*\n" + note + "\n*/\n"
    return text + "\n// Local research copy. Parameters, names or logic may be modified.\n"


def _rename(text):
    tree = syntax.SyntaxTree.fromText(text)
    _require(not len(tree.diagnostics), "invalid syntax")
    tokens = []

    def visit(node):
        if node.kind.name == "Identifier":
            tokens.append((node.location.offset, node.rawText))

    tree.root.visit(visit)
    mapping = {s:"v" + sha256(f"{PLAN['seed']}/{s}".encode()).hexdigest()[:16]
               for _, s in tokens}
    _require(len(set(mapping.values())) == len(mapping), "alias collision")
    for offset, old in reversed(tokens):
        _require(text[offset:offset + len(old)] == old, "invalid token offset")
        text = text[:offset] + mapping[old] + text[offset + len(old):]
    return text, mapping


def _vectors(family):
    """Disjoint *transactions*. Individual cycles or bits can recur."""
    rng = Random(PLAN["seed"])
    if family == "axis":
        words = list(range(1, 256))  # encoded output is don't-care on an empty request
        rng.shuffle(words)
        public, hidden = words[:48], words[48:144]
    elif family == "serv":
        # Prefix of a bit-serial transaction. Each word gets a carry-init cycle.
        requests = [(op, x, y) for op in ("add", "sub", "xor", "or", "and")
                    for x, y in [(0x0f, 1), (0, 7), (85, 51), (147, 113)]]
        public = requests
        hidden = []
        for op in ("add", "sub", "xor", "or", "and"):
            for _ in range(7):
                hidden.append((op, rng.randrange(256), rng.randrange(256)))
    else:
        _require(family == "wb2axip", "unknown family")
        # Encoded as eight source offers and sink-ready values, plus two drains.
        bursts = []
        for _ in range(28):
            bursts.append(tuple((rng.randrange(2), rng.randrange(256), rng.randrange(2))
                                for _ in range(8)) + ((0,0,1), (0,0,1)))
        public, hidden = bursts[:10], bursts[10:]
    _require(len(set(public + hidden)) == len(public) + len(hidden), "transaction overlap")
    return public, hidden


def _bench(family, top, vectors):
    # Positional ports allow all user identifiers inside the DUT to be replaced.
    lines = ["`timescale 1ns/1ps", "module tb;"]
    expected = []

    def record(value):
        lines.append(f'  $display("OBS %0d %b", {len(expected)}, observed);')
        expected.append(value)

    if family == "axis":
        lines.extend(["reg [7:0] request;", "wire [7:0] observed;",
                      f"{top} dut(request, , , observed);", "initial begin"])
        for word in vectors:
            lines.append(f"  request = 8'd{word}; #2;")
            record(1 << (word.bit_length()-1))
    elif family == "serv":
        lines.extend(["reg clk, en, first, sub, x, y;", "reg [2:0] sel;",
                      "reg [1:0] op;", "wire observed;",
                      f"{top} dut(clk,en,first,,sub,op,1'b0,1'b0,sel,x,y,1'b0,observed);",
                      "initial begin", "  clk = 0;"])
        # Arithmetic expectation uses integer words, independent of the RTL carry path.
        for opcode, x, y in vectors:
            value = dict(add=x+y, sub=x-y, **{"xor":x^y, "or":x|y, "and":x&y})[opcode] & 255
            boolean = {"xor":0, "or":2, "and":3}.get(opcode, 1)
            mask = 1 if opcode in ("add","sub") else 4
            lines.append(f"  en=0; first=0; sub={int(opcode=='sub')}; x=0; y=0; "
                         f"sel={mask}; op={boolean}; #2; clk=1; #2; clk=0;")
            for bit in range(8):
                lines.append(f"  en=1; first={int(bit==0)}; x={(x>>bit)&1}; y={(y>>bit)&1}; #2;")
                record((value >> bit) & 1)
                lines.append("  clk=1; #2; clk=0;")
    else:
        _require(family == "wb2axip", "unknown family")
        lines.extend(["reg clk, rst, valid, ready, held;", "reg [7:0] data;",
                      "wire accept, tx;", "wire [7:0] observed;",
                      f"{top} dut(clk,rst,valid,accept,data,tx,ready,observed);",
                      "initial begin", "  clk=0;"])
        for burst in vectors:
            lines.append("  rst=1; valid=0; ready=0; data=0; held=0; #2; clk=1; #2; clk=0; rst=0;")
            queue = []
            pending = None
            for give, data, take in burst:
                # The sender holds its own last transfer until the DUT accepts it.
                lines.append(f"  ready={take}; if (!held) begin valid={give}; data=8'd{data}; end"
                             " #2; held=valid && !accept; clk=1; #2; clk=0;")
                if pending is None and give:
                    pending = data
                can_push = len(queue) < 2
                if take and queue:
                    queue.pop(0)
                if pending is not None and can_push:
                    queue.append(pending)
                    pending = None
                record(queue[0] if queue else 0)
    lines.extend(["  $finish(0);", "end", "endmodule"])
    return "\n".join(lines) + "\n", expected


def cases():
    for family, project in PLAN["projects"].items():
        clean = _reference(project)
        public, hidden = _vectors(family)
        for number, site in enumerate(project["sites"], 1):
            fault = _edit(clean, site)
            for variant in PLAN["variants"]:
                reference, rtl, aliases = clean, fault, {}
                if variant == "renamed":
                    reference, aliases = _rename(reference)
                    rtl, mutant_aliases = _rename(rtl)
                    _require(aliases == mutant_aliases, "changed alias set")
                top = aliases.get(project["top"], project["top"])
                observe = aliases.get(project["observe"], project["observe"])
                _require([i for i,(a,b) in enumerate(zip(reference.splitlines(),rtl.splitlines(),
                                                        strict=True),1) if a!=b] == [site[0]],
                         "wrong source delta")
                bench, expected = _bench(family, top, public)
                hidden_bench, hidden_expected = _bench(family, top, hidden)
                yield dict(family=family, pair=str(number), variant=variant, top=top, observe=observe,
                           rtl=rtl, clean=reference, target=site[0], bench=bench,
                           hidden_bench=hidden_bench, expected=expected, hidden_expected=hidden_expected)
