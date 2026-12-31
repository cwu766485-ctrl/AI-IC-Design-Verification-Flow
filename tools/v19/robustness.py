"""Post-selection serializer configuration sweep. This evaluator never invokes search."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from random import Random
import shutil
import subprocess

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import apply_answer, identity, measure, packet

DOC = Path(__file__).resolve().parents[2] / 'docs/v1.9/offline'
WIDTHS = (*range(3, 34), 63, 64, 65)
VERSIONS = ('parent', 'selected', 'historical')
PROTOCOL = """Post-hoc frozen-choice parameter diagnostic. One project only. Full product of widths 3..33 plus 63,64,65 and both serialization directions. Primary strata by whether $clog2(W-1) bits can represent W-1. No new choices or tuning. Identical drive for parent, sealed blocks pick and historical fixed. Synchronous reset, one-cycle launches from idle, all-zero, all-one, one-hot edge bits, alternating word, 3 deterministic pseudorandom words, varying parallel bus while busy. Require exactly W active cycles per launch and ordered serial bits, then 1..3 idle cycles. Include separate interrupt mid-word by synchronous reset followed by clean transfer. Mask serial only when idle. Preserve errors, report counts by width/direction and stratum including unsupported boundary points; no retry.
"""


def representable(width):
    return width - 1 < 1 << (width - 2).bit_length()


def vectors(width, msb_first):
    """Serialize bit strings from the launch cycle. Never use DUT feedback for scheduling."""
    rng = Random(0xA903 + width)
    mask = (1 << width) - 1
    words = [0, mask, 1, 1 << (width - 1), sum(1 << i for i in range(0, width, 2)),
             *(rng.getrandbits(width) for _ in range(3))]
    yield 1, 0, 0, 0
    for i, word in enumerate([*words, mask, words[-1]]):
        payload = format(word, f'0{width}b')
        if not msb_first:
            payload = payload[::-1]
        interrupt = i == len(words)
        if interrupt:
            payload = payload[:width // 2]
        for cycle, bit in enumerate(payload):
            yield 0, int(cycle == 0), word if not cycle else rng.getrandbits(width), 2 + int(bit)
        for gap in range(1 + i % 3):
            yield int(interrupt and gap == 0), 0, rng.getrandbits(width), 0


def fixture(width, msb_first):
    seq = list(vectors(width, msb_first))
    drives = '\n'.join(f"drive({r},{start},{width}'h{data:x});" for r, start, data, _ in seq)
    bench = f"""module tb;
  localparam W={width};
  reg clk=0, reset=1, load=0;
  reg [W-1:0] bus=0;
  wire active, serial;
  integer step=0;
  parallel_to_serial #(.DATA_SIZE(W),.MSB_FIRST({msb_first})) dut(
      .clk(clk),.rst(reset),.start(load),.paralel_i(bus),.busy(active),.serial_o(serial));
  task drive(input r, input l, input [W-1:0] data);
    begin
      reset=r; load=l; bus=data; #2; clk=1; #2;
      $display("OBS %0d %b", step, {{active,active & serial}});
      step=step+1; clk=0;
    end
  endtask
  initial begin
    {drives}
    $finish(0);
  end
endmodule
"""
    return bench, [v[-1] for v in seq]


def prepare(case, choices, root):
    uid = case.name
    seal = choices / 'seal.json'
    require(digest(seal) == read(DOC/'pins.json')['b'], 'changed choices')
    record = choices/(uid+'.json')
    require(digest(record) == read(seal)['decisions'][uid], 'changed decision')
    result = read(record)
    require(packet(case/'public') == result['inputs'], 'parent drift')
    selected = result['decisions']['blocks']['selected']
    scored = read(DOC/'b.json')['rows'][uid]
    require(selected and selected == scored['arms']['blocks']['selected'], 'selection mismatch')
    patch = result['results'][selected]
    require(sha256(encoded(patch['edits'])).hexdigest() == selected, 'edit hash')
    for version in VERSIONS:
        shutil.copytree(case/'public', root/version)
    answer = dict(root_cause='Check the sealed candidate unchanged.', edits=patch['edits'])
    require(apply_answer(root/'selected', answer) == patch['tree'] == scored['arms']['blocks']['tree'],
            'selected tree drift')
    shutil.copytree(case/'private/rtl', root/'historical', dirs_exist_ok=True)
    require(identity(root/'historical') == scored['reference_tree'], 'historical tree drift')
    return {v: identity(root/v) for v in VERSIONS}


def evaluate(root, trees, width, msb_first):
    bench, expected = fixture(width, msb_first)
    row = dict(width=width, msb_first=msb_first, representable=representable(width),
               bench=sha256(bench.encode()).hexdigest(), checkpoints=len(expected), results={})
    folder = root/f'w{width}-{msb_first}'
    folder.mkdir()
    for key, tree in trees.items():
        source = root/key
        target = folder/key
        target.mkdir()
        case = read(source/'case.json')
        for name in case['files'] + case.get('headers', []):
            shutil.copyfile(source/name, target/name)
        save(target/'case.json', dict(case, expected=expected))
        (target/'bench.sv').write_text(bench)
        require(identity(target) == tree, 'source drift')
        try:
            actual, bits = measure(target)
            require(bits == 2, 'width drift')
            mismatches = [i for i, (a, b) in enumerate(zip(actual, expected, strict=True)) if a != b]
            save(folder/(key+'.json'), actual)
            outcome = dict(passed=not mismatches, errors=len(mismatches),
                           first=mismatches[0] if mismatches else None, trace=digest(folder/(key+'.json')))
        except (ValueError, subprocess.SubprocessError) as exc:
            outcome = dict(passed=False, error=type(exc).__name__)
        row['results'][key] = outcome
    return row


def sweep(case, choices, root):
    root.mkdir(mode=0o700)
    trees = prepare(case, choices, root)
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(lambda args: evaluate(root, trees, *args),
                             ((w, m) for w in WIDTHS for m in (0, 1))))
    groups = {}
    for name, fits in [('fits', True), ('too_narrow', False)]:
        group = [r for r in rows if r['representable'] == fits]
        groups[name] = dict(configurations=len(group), checkpoints=sum(r['checkpoints'] for r in group),
                            passes={k: sum(r['results'][k]['passed'] for r in group) for k in trees},
                            same_selected_historical=sum(
                                r['results']['selected'].get('trace') is not None and
                                r['results']['selected']['trace'] == r['results']['historical'].get('trace')
                                for r in group))
    save(root/'summary.json', dict(project=case.name, trees=trees, groups=groups, rows=rows,
                                   post_hoc=True, protocol=sha256(PROTOCOL.encode()).hexdigest()))
    return groups


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ('case', 'choices', 'output'):
        cli.add_argument(key, type=Path)
    args = cli.parse_args()
    print(sweep(args.case, args.choices, args.output))
