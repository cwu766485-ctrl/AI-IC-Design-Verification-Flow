"""Evaluator only. Exhaust the serial payload alphabet after selection, without searching."""
import argparse
from hashlib import sha256
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import read, digest, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import measure, sources
from tools.v161.fresh import HEADER, OBS, TAIL
from tools.v161.repair import apply_answer
from tools.v110.cohorts import hashes
from tools.v110.replica.recount import ROOT, ledger

DIVISORS = (5, 8, 13)
CHUNK = 32


def fixture(divisor, start):
    require(divisor in DIVISORS and start in range(0, 256, CHUNK), 'bad payload range')
    bench = [HEADER, f"""
reg en=0, fire=0;
reg [7:0] din=0;
wire [1:0] obs;
uart_tx #(.BAUD({divisor})) dut(.clk(clk),.rstn(en),.start(fire),.data(din),.tx(obs[0]),.ready(obs[1]));
task step(input rst_n,input offer,input [7:0] word); begin
  en=rst_n; fire=offer; din=word; @(negedge clk); {OBS}
end endtask
initial begin repeat (3) @(negedge clk);
step(0,0,0);
"""]
    expected = [3]
    for value in range(start, start + CHUNK):
        # Offer one byte, then vary data and issue a spurious request during the busy interval.
        bench.append(f"step(1,1,8'd{value});\n")
        expected.extend([1]*3)
        frame = (1 << 9) | (value << 1)
        for bit in range(10):
            expected.extend([(frame >> bit) & 1]*divisor)
        for t in range(1, 3 + 10*divisor):
            offer = int(t == 3 + (value % 7)*divisor)
            word = (value + 37*t) % 256
            bench.append(f"step(1,{offer},8'd{word});\n")
        idle = 1 + value % 3
        bench.append(f"repeat ({idle}) step(1,0,0);\n")
        expected.extend([3]*idle)
    return ''.join(bench) + TAIL, expected


def replay(vault):
    data, run = vault/'data/f', vault/'run/r-f'
    pins = read(ROOT/'pins.json')
    rows, _ = ledger('f', pins, ROOT)
    check = read(ROOT/'f-preflight.json')
    require(hashes(data) == check['files'] and digest(run/'seal.json') == pins['f'], 'input drift')
    uid, = [i for i in rows if read(data/i/'public/case.json')['top'] == 'uart_tx']
    receipt = run/(uid+'.json')
    require(digest(receipt) == read(run/'seal.json')['decisions'][uid], 'choice drift')
    raw = read(receipt)
    chosen = {a['selected'] for a in rows[uid]['arms'].values() if a.get('selected')}
    require(chosen and chosen == {c['selected'] for c in raw['decisions'].values() if c.get('selected')},
            'incomplete selection')
    results = []
    for divisor in DIVISORS:
        for start in range(0, 256, CHUNK):
            bench, expected = fixture(divisor, start)
            observations = {}
            for label in ['parent', 'upstream', *sorted(chosen)]:
                with TemporaryDirectory() as temp:
                    path = Path(temp)/'packet'
                    shutil.copytree(data/uid/'public', path)
                    case = read(path/'case.json')
                    if label == 'upstream':
                        for f in sources(case):
                            shutil.copyfile(data/uid/'private/rtl'/f, path/f)
                    elif label != 'parent':
                        patch = raw['results'][label]
                        target = apply_answer(path, dict(root_cause='Sealed choice.', edits=patch['edits']))
                        require(target == patch['tree'], 'tree mismatch')
                    (path/'bench.sv').write_text(bench)
                    (path/'case.json').write_bytes(encoded(dict(case, expected=expected)))
                    values, width = measure(path)
                    require(width == 2, 'width drift')
                    observations[label] = dict(sha256=sha256(encoded(values)).hexdigest(),
                        errors=sum(x != y for x,y in zip(values,expected,strict=True)))
            results.append(dict(divisor=divisor, first_byte=start, count=CHUNK, points=len(expected),
                expected=sha256(encoded(expected)).hexdigest(), bench=sha256(bench.encode()).hexdigest(),
                observations=observations))
    return dict(id=uid, selected=sorted(chosen), rows=results)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('vault', type=Path)
    p.add_argument('out', type=Path)
    args = p.parse_args()
    report = replay(args.vault)
    save(args.out, report)
    print(sum(r['points'] for r in report['rows']), 'checkpoints')
    for label in report['rows'][0]['observations']:
        print(label, sum(r['observations'][label]['errors'] for r in report['rows']), 'mismatches')
