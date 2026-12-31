"""Generate, verify, or qualify the V1.13 transfer fixture with Python and Icarus."""
from argparse import ArgumentParser
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from designs import DESIGNS

HERE = Path(__file__).resolve().parent
SPLITS = ("public", "private", "stress")
VARIANTS = ("named", "anonymous")
SELECTION_PATH = HERE / "selection.json"
TOKEN = re.compile(r'\$[A-Za-z_]\w*|\d+' + "'" + r'[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+|[A-Za-z_]\w*')
KEYWORDS = frozenset("""
always assign begin case default else end endcase endmodule for if initial input integer
logic module negedge or output posedge reg signed wire
""".split())


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def hex_id(key):
    return sha256(key.encode("ascii")).hexdigest()[:16]


def packed(fields, values):
    word = 0
    for (_, size), value in zip(fields, values, strict=True):
        assert 0 <= value < 1 << size, (size, value)
        word = (word << size) + value
    return word


def identifier_map(design, rtl, seed):
    words = {token for token in TOKEN.findall(rtl) if re.fullmatch(r"[A-Za-z_]\w*", token)}
    names = sorted(words - KEYWORDS)
    aliases = Random(seed).sample(range(0x100000, 0x1000000), len(names))
    return {name: f"n{alias:06x}" for name, alias in zip(names, aliases, strict=True)}


def rename(text, aliases):
    return TOKEN.sub(lambda match: aliases.get(match.group(), match.group()), text)


def source(design, faults=()):
    ports = ["input wire tick"]
    ports.extend(f"input wire [{width - 1}:0] {name}" for name, width in design.inputs)
    ports.extend(f"output logic [{width - 1}:0] {name}" for name, width in design.outputs)
    logic = design.rtl.strip()
    for index in faults:
        before, after = design.mutations[index]
        assert logic.count(before) == 1, (design.name, before)
        logic = logic.replace(before, after)
    return f"module {design.name}(\n    " + ",\n    ".join(ports) + "\n);\n" + logic + "\nendmodule\n"


def stimuli(design, split_index, seed, length):
    random = Random(seed)
    widths = [width for _, width in design.inputs[1:]]

    def draw(reset):
        return (int(reset), *(random.getrandbits(width) for width in widths))

    samples = [draw(True)] + [draw(random.randrange(23) == 0) for _ in range(length)]
    start = random.randrange(3, (len(samples) + 1) // 2)
    exercise = [draw(True)] + [(0, *row) for row in design.directed[split_index]]
    samples[start:start] = exercise
    return samples


def testbench(design, rows, aliases):
    inputs = [(aliases.get(name, name), width) for name, width in design.inputs]
    outputs = [(aliases.get(name, name), width) for name, width in design.outputs]
    clock = aliases.get("tick", "tick")
    module = aliases.get(design.name, design.name)
    ports = [clock] + [name for name, _ in inputs + outputs]
    input_width = sum(width for _, width in inputs)
    output_width = sum(width for _, width in outputs)
    lines = ["\x60timescale 1ns/1ps", "module tb;", f"reg {clock} = 1'b0;"]
    lines += [f"reg [{width - 1}:0] {name};" for name, width in inputs]
    lines += [f"wire [{width - 1}:0] {name};" for name, width in outputs]
    lines += [
        f"wire [{output_width - 1}:0] sample_bus;",
        "assign sample_bus = {" + ", ".join(name for name, _ in outputs) + "};",
        f"reg [{input_width - 1}:0] vector_rom [0:{len(rows) - 1}];",
        "integer sample_index;",
        f"{module} implementation (" + ", ".join(f".{pin}({pin})" for pin in ports) + ");",
        "initial begin",
    ]
    lines += [
        f"    vector_rom[{index}] = {input_width}'h{packed(inputs, row):x};"
        for index, row in enumerate(rows)
    ]
    lines += [
        f"    for (sample_index = 0; sample_index < {len(rows)}; sample_index = sample_index + 1) begin",
        "        #2;",
        "        {" + ", ".join(name for name, _ in inputs) + "} = vector_rom[sample_index];",
        f"        #2 {clock} = 1'b1;",
        '        #2 $display("OBS %0d %b", sample_index, sample_bus);',
        f"        #2 {clock} = 1'b0;",
        "    end",
        "    $finish(0);",
        "end",
        "endmodule",
    ]
    return "\n".join(lines) + "\n"


def generate(data):
    selection = load(SELECTION_PATH)
    assert selection["designs"] == [design.name for design in DESIGNS]
    assert list(selection["splits"]) == list(SPLITS)
    data.mkdir(mode=0o700)
    projects = {}
    for position, design in enumerate(DESIGNS):
        correct = source(design)
        buggy = source(design, range(len(design.mutations)))
        aliases = identifier_map(design, correct + buggy, selection["alias_seed"] + position)
        split_rows = {
            split: stimuli(design, index, setting["seed"] + position * selection["seed_stride"], setting["random_cycles"])
            for index, (split, setting) in enumerate(selection["splits"].items())
        }
        expected = {
            split: [packed(design.outputs, entry) for entry in design.model(rows)]
            for split, rows in split_rows.items()
        }
        assert len({tuple(words) for words in expected.values()}) == len(SPLITS)
        for variant in VARIANTS:
            mapping = aliases if variant == "anonymous" else {}
            uid = hex_id(f"v113/transfer/{position}/{variant}")
            module = mapping.get(design.name, design.name)
            filename = f"{module}.sv"
            outputs = [mapping.get(name, name) for name, _ in design.outputs]
            root = data / uid
            projects[uid] = {"kind": "synthetic", "repo": f"blind-transfer-{position + 1:02d}/rtl", "variant": variant}
            (root / "public").mkdir(parents=True)
            (root / "private" / "rtl").mkdir(parents=True)
            (root / "public" / filename).write_text(rename(buggy, mapping), encoding="utf-8")
            (root / "private" / "rtl" / filename).write_text(rename(correct, mapping), encoding="utf-8")
            packing = ", ".join(name for name, _ in design.outputs)
            specification = f"{design.specification}\n\nOutput packing, most significant first: {packing}.\n"
            (root / "spec.md").write_text(rename(specification, mapping), encoding="utf-8")
            for split, rows in split_rows.items():
                split_root = root / split
                split_root.mkdir(exist_ok=True)
                (split_root / "bench.sv").write_text(testbench(design, rows, mapping), encoding="utf-8")
                save(split_root / "case.json", {
                    "top": module, "observe": outputs[0], "outputs": outputs, "files": [filename],
                    "headers": [], "expected": expected[split],
                })

    save(data / "ids.json", list(projects))
    save(data / "export" / "projects.json", projects)


def data_hashes(data):
    return {path.relative_to(data).as_posix(): digest(path) for path in sorted(data.rglob("*")) if path.is_file()}


def recipe_hashes():
    return {name: digest(HERE / name) for name in ("designs.py", "transfer.py", "selection.json")}


def freeze(data, manifest):
    if manifest.exists():
        raise FileExistsError(manifest)
    if not (data / "ids.json").is_file():
        raise ValueError("generate the fixture before freezing")
    save(manifest, {
        "format": 1,
        "frozen_utc": datetime.now(timezone.utc).isoformat(),
        "cases": len(load(data / "ids.json")),
        "recipe_sha256": recipe_hashes(),
        "files": data_hashes(data),
    })
    manifest.chmod(0o444)


def verify(data, manifest):
    sealed = load(manifest)
    if sealed["recipe_sha256"] != recipe_hashes():
        raise ValueError("recipe differs from the freeze")
    if sealed["files"] != data_hashes(data):
        raise ValueError("fixture differs from the freeze")
    return sealed


def simulate(temporary, rtl, bench, width):
    design_file = temporary / "design.sv"
    bench_file = temporary / "bench.sv"
    program = temporary / "compiled"
    design_file.write_text(rtl, encoding="utf-8")
    bench_file.write_text(bench, encoding="utf-8")
    commands = [
        ["iverilog", "-g2012", "-s", "tb", "-o", str(program), str(design_file), str(bench_file)],
        ["vvp", str(program)],
    ]
    logs = []
    for command in commands:
        result = subprocess.run(command, cwd=temporary, capture_output=True, text=True, timeout=20, check=False)
        logs.append({"command": [Path(arg).name for arg in command], "status": result.returncode,
                     "stderr": result.stderr})
        if result.returncode:
            raise RuntimeError(json.dumps(logs))
    words = []
    for line in result.stdout.splitlines():
        match = re.fullmatch(r"OBS (\d+) ([01]+)", line)
        if not match or len(match[2]) != width or int(match[1]) != len(words):
            raise ValueError(f"Malformed observation: {line!r}")
        words.append(int(match[2], 2))
    return words, logs


def verify_pair_stimulus(data, mapping):
    projects = load(data / "export" / "projects.json")
    assert list(projects) == load(data / "ids.json")
    assert set(projects) == set(mapping)
    for uid, case in projects.items():
        assert re.fullmatch(r"[0-9a-f]{16}", uid)
        assert case["kind"] == "synthetic" and case["variant"] in VARIANTS
    assert len({record["repo"] for record in projects.values()}) == len(DESIGNS)
    for position, _ in enumerate(DESIGNS):
        names = {variant: hex_id(f"v113/transfer/{position}/{variant}") for variant in VARIANTS}
        assert projects[names["named"]]["repo"] == projects[names["anonymous"]]["repo"]
        assert all(projects[uid]["variant"] == variant for variant, uid in names.items())
        unique_test_sets = set()
        for split in SPLITS:
            vectors = []
            expectations = []
            for uid in names.values():
                folder = data / uid / split
                bench = (folder / "bench.sv").read_text(encoding="utf-8")
                vectors.append(tuple(re.findall(r"vector_rom\[\d+\] = (\d+'h[0-9a-f]+);", bench)))
                expectations.append(tuple(load(folder / "case.json")["expected"]))
            assert vectors[0] and len(vectors[0]) == len(expectations[0])
            assert vectors[0] == vectors[1] and expectations[0] == expectations[1]
            unique_test_sets.add(vectors[0])
        assert len(unique_test_sets) == len(SPLITS)


def qualify(data, manifest, report):
    verify(data, manifest)
    matches = {
        hex_id(f"v113/transfer/{position}/{variant}"): (position, design, variant)
        for position, design in enumerate(DESIGNS)
        for variant in VARIANTS
    }
    verify_pair_stimulus(data, matches)
    observations = defaultdict(dict)
    receipts = {}
    iverilog = subprocess.run(["iverilog", "-V"], capture_output=True, text=True, timeout=15, check=False)
    version = iverilog.stdout.splitlines()[0]
    with TemporaryDirectory(dir=HERE, prefix="sim-") as directory:
        temporary = Path(directory)
        for uid, (position, design, variant) in matches.items():
            base = data / uid
            receipt = {"splits": {}}
            for split in SPLITS:
                entry = receipt["splits"][split] = {}
                try:
                    case = load(base / split / "case.json")
                    filename, = case["files"]
                    expected = case["expected"]
                    bench = (base / split / "bench.sv").read_text(encoding="utf-8")
                    width = sum(bits for _, bits in design.outputs)
                    variants = {
                        "correct": (base / "private" / "rtl" / filename).read_text(),
                        "buggy": (base / "public" / filename).read_text(),
                    }
                    mapping = identifier_map(design, source(design) + source(design, range(len(design.mutations))),
                                             load(SELECTION_PATH)["alias_seed"] + position)
                    for index in range(len(design.mutations)):
                        single = source(design, (index,))
                        variants[f"single_{index + 1}"] = rename(single, mapping) if variant == "anonymous" else single
                    results = {}
                    for flavor, rtl in variants.items():
                        values, logs = simulate(temporary, rtl, bench, width)
                        differences = sum(got != want for got, want in zip(values, expected, strict=True))
                        entry[flavor] = {
                            "points": len(values), "width": width, "differences": differences,
                            "observation_sha256": sha256(json.dumps(values).encode("ascii")).hexdigest(),
                            "logs": logs,
                        }
                        if flavor == "correct":
                            assert differences == 0, (split, flavor, differences)
                        else:
                            assert differences > 0, (split, flavor, differences)
                        if flavor == "buggy":
                            assert differences < len(values), (split, flavor, differences)
                        results[flavor] = values
                    observations[(position, split)][variant] = results
                    entry["passed"] = True
                except (AssertionError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                    entry["passed"] = False
                    entry["error"] = f"{type(error).__name__}: {error}"
            receipts[uid] = receipt
    equivalence = {}
    for position in range(len(DESIGNS)):
        repo = f"blind-transfer-{position + 1:02d}/rtl"
        equivalence[repo] = all(
            set(pair) == set(VARIANTS) and pair["named"] == pair["anonymous"]
            for pair in (observations[(position, split)] for split in SPLITS)
        )
    verify(data, manifest)
    save(report, {
        "simulator": version,
        "freeze_sha256": digest(manifest),
        "checks_attempted": len(DESIGNS) * len(VARIANTS) * len(SPLITS),
        "checks_passed": sum(split["passed"] for case in receipts.values() for split in case["splits"].values()),
        "pairs_passed": sum(equivalence.values()),
        "case_receipts": receipts,
        "pair_equivalence": equivalence,
    })
    assert all(equivalence.values()), "One or more independently simulated pairs failed"
    print(f"Qualified {len(receipts)} cases in {sum(equivalence.values())} equivalent pairs.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("generate", "freeze", "verify", "qualify"))
    parser.add_argument("--data", type=Path, default=HERE / "data")
    parser.add_argument("--manifest", type=Path, default=HERE / "freeze.json")
    parser.add_argument("--report", type=Path, default=HERE / "preflight.json")
    args = parser.parse_args()
    if args.action == "generate":
        generate(args.data)
    elif args.action == "freeze":
        freeze(args.data, args.manifest)
    elif args.action == "verify":
        verified = verify(args.data, args.manifest)
        print(f"Verified {verified['cases']} cases and {len(verified['files'])} fixture files.")
    else:
        qualify(args.data, args.manifest, args.report)
