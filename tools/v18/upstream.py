"""Evaluator-only public history reconstruction. No solver or external command from a DUT."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import shutil
import subprocess
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, save, read
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import measure, identity, sources
from tools.v161.fresh import HEADER, TAIL, OBS

SELECTION = """V1.8 first freeze. Three real functional fixes, one per repository and owner.
Check V1.7 commit 9172767 owner and repo lists including HWE-Bench, R3-R6 and V1.6.1.
No owner matches, forks or known derivative aliases. Prefer independent public digital RTL slices,
no proprietary IP or upstream program execution. Include a multi-file DUT and a multi-site change.
Order, first parents, exact commits, source files and edit locations below predate any simulations.
The evaluator builds independent oracles for public, private, stress, never using solver outputs.
Preserve all failed samples and preflight corrections. No replacements or solver-specific adjustments.
8daf8c629d7b9f99 AngeloJacobo/RISC-V cfb47181a22cd577943f35fb0d3b2a20121f0023 93d71ce46bd47c420b5d20f173617658b7361d4c rtl/rv32i_memoryaccess.v
97f0ae77a9445717 bespoke-silicon-group/basejump_stl 4b245a625781248c7d25aa27fc404ac4c3fc59c0 30eb66483cb03d4f33398fcd06346564a6b748e3 bsg_misc/bsg_dff_reset_en_bypass.v bsg_misc/bsg_dff_reset_en.v bsg_misc/bsg_defines.v
d22c7249046e987d pConst/basic_verilog 2713e374c1be18a06d24218ef060da704e77240f 0b8a79347864829e94dd4428816c7477a67c9a49 delay.sv
"""
SEAL = '5af09645559bab1d0ecdb42f87e68e82e9ff6f6647521868765c9624871da1a4'
SPLITS = ('public', 'private', 'stress')
SPECS = (
    """RV32I little-endian memory stage. Each rising edge registers data_load, data_store
and wr_mask independently of the store request. On aligned accesses, funct3 codes 0, 1
and 2 identify signed byte, signed halfword and word. Codes 4 and 5 select unsigned
byte and halfword loads. Select the addressed part of the 32-bit DIN word and extend it
to 32 bits. Store data is the entire RS2 shifted left by the byte offset times eight
and truncated to 32 bits, with a byte write mask covering just the requested lanes.
Assert wr_mem only for a store in the memory stage. Active-low asynchronous reset clears
all outputs. Observe {wr_mem,wr_mask,data_store,data_load} after each rising edge.""",
    """Bypassing register with synchronous active-high reset and enable. On each rising edge,
reset restores the configured reset value even if enable is high. Otherwise capture the data
when enabled and hold the register when disabled. The output is the current input while
enabled and the stored value otherwise. Preserve this combinational bypass even when reset
is asserted. Observe data_o before and after the rising edge. Preserve parameterization.""",
    """Synchronous single-bit delay with active-low synchronous reset and clock enable.
On reset the entire pipeline clears to zero, even when disabled. With enable low and no
reset the pipeline holds. An input sampled on an enabled rising edge must appear after
exactly LENGTH enabled edges, counting that first edge. The contract covers LENGTH >= 2.
Observe out at the following falling edge.""",
)


def cohort():
    require(sha256(SELECTION.encode()).hexdigest() == SEAL, 'selection drift')
    result = {}
    for line in SELECTION.splitlines()[-3:]:
        key, repo, parent, fix, *paths = line.split()
        result[key] = dict(repo=repo, parent=parent, fix=fix, paths=paths, kind='natural')
    return result


def memory(n):
    bench = HEADER + f"""
reg resetn=0, active=0, store=0;
reg [31:0] src=0, din=0; reg [2:0] op=0; reg [1:0] offset=0;
wire [31:0] wr, rd; wire [3:0] mask; wire we;
wire [68:0] obs={{we,mask,wr,rd}};
rv32i_memoryaccess dut(.clk(clk),.rst_n(resetn),.memoryaccess(active),
    .rs2(src),.din(din),.addr_2(offset),.funct3(op),.opcode_store(store),
    .data_store(wr),.data_load(rd),.wr_mask(mask),.wr_mem(we));
task tick(input r, input a, input s, input [2:0] f, input [1:0] d,
          input [31:0] x, input [31:0] y); begin
  resetn=r; active=a; store=s; op=f; offset=d; src=x; din=y;
  @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""
    rng = Random((13421, 38711, 93671)[n])
    expected = []
    operations = [(f, d, s) for f in (0, 1, 2, 4, 5)
                  for d in range(0, 4, 1 << (f & 3)) for s in range(1 + int(f < 4))]
    for batch in range((2, 5, 9)[n]):
        rng.shuffle(operations)
        for j, (op, offset, store) in enumerate(operations):
            not_reset = int(j != batch % 7)
            active = int((j + batch) % 6 != 3)
            src, din = rng.getrandbits(32), rng.getrandbits(32)
            if batch % 3 == 1:
                din = (0x007f80ff, 0x8000ffff, 0xdeadbeef, 0x81ff0080)[j % 4]
            bench += (f"tick({not_reset},{active},{store},{op},{offset},"
                      f"32'h{src:08x},32'h{din:08x});\n")
            count = 1 << (op & 3)
            lanes = ((1 << count) - 1) << offset
            raw = din.to_bytes(4, 'little')[offset:offset + count]
            load = int.from_bytes(raw, 'little', signed=op < 4) & 0xffffffff
            aligned = int.from_bytes((bytes(offset) + src.to_bytes(4, 'little'))[:4], 'little')
            value = ((active & store) << 68) | (lanes << 64) | (aligned << 32) | load
            expected.append(value if not_reset else 0)
    return 'rv32i_memoryaccess', ['wr_mem', 'wr_mask', 'data_store', 'data_load'], bench+TAIL, expected


def bypass(n):
    width, initial = [(7, 0x52), (13, 0x10ab), (29, 0x17d5191f)][n]
    bench = HEADER + f"""
localparam W={width};
reg rst=1, en=0; reg [W-1:0] src=0; wire [W-1:0] obs;
bsg_dff_reset_en_bypass #(.width_p(W),.reset_val_p({width}'h{initial:x})) dut(
  .clk_i(clk),.reset_i(rst),.en_i(en),.data_i(src),.data_o(obs));
task tick(input r, input e, input [W-1:0] d); begin
  rst=r; en=e; src=d;
  #1; {OBS}
  @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""
    rng = Random(6037 + 13*n)
    expected = []
    saved = initial
    for j in range((28, 53, 113)[n]):
        reset, enable = [(0,0), (0,1), (0,0), (1,1), (0,0), (1,0)][j] if j < 6 else (
            int(rng.randrange(5) == 0), rng.getrandbits(1))
        data = rng.getrandbits(width)
        bench += f"tick({reset},{enable},{width}'h{data:x});\n"
        expected.append(data if enable else saved)
        saved = initial if reset else (data if enable else saved)
        expected.append(data if enable else saved)
    return 'bsg_dff_reset_en_bypass', ['data_o'], bench+TAIL, expected


def pipeline(n):
    length = (3, 2, 11)[n]
    bench = HEADER + f"""
reg nrst=0, ena=0, din=0;
wire obs;
delay #(.LENGTH({length})) dut(.clk(clk),.nrst(nrst),.ena(ena),.in(din),.out(obs));
task tick(input r, input e, input d); begin
  nrst=r; ena=e; din=d; @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""
    rng = Random(991 + 23*n)
    expected = []
    queue = [0]*length
    for j in range((48, 91, 213)[n]):
        clear = j % (length*3 + 7) == 0
        enable = int(j <= length or rng.randrange(4) != 0)
        data = int(j == 1) if j <= length else rng.getrandbits(1)
        bench += f"tick({int(not clear)},{enable},{data});\n"
        if clear:
            queue = [0]*length
        elif enable:
            queue = [data] + queue[:-1]
        expected.append(queue[-1])
    return 'delay', ['out'], bench+TAIL, expected


def generate(repos, out):
    inventory = cohort()
    out.mkdir(mode=0o700, parents=True)
    for (key, p), fn, spec in zip(inventory.items(), (memory, bypass, pipeline), SPECS, strict=True):
        def obj(*args):
            return subprocess.check_output(['git','--no-replace-objects','-c','protocol.allow=never',
                                            '-C',str(repos/p['repo']),*args])
        require(obj('rev-parse',p['fix']+'^1').decode().strip() == p['parent'], 'wrong parent')
        root = out / key
        for path, rev in [('public','parent'), ('private/rtl','fix')]:
            folder = root / path
            folder.mkdir(mode=0o700, parents=True)
            for source in p['paths']:
                (folder/Path(source).name).write_bytes(obj('cat-file','blob',p[rev]+':'+source))
        (root/'spec.md').write_text(spec+'\n')
        for n, side in enumerate(SPLITS):
            top, outputs, bench, expected = fn(n)
            target = root / side
            target.mkdir(mode=0o700, exist_ok=True)
            (target/'bench.sv').write_text(bench)
            names = [Path(x).name for x in p['paths']]
            headers = [x for x in names if x == 'bsg_defines.v']
            save(target/'case.json', dict(files=[x for x in names if x not in headers],
                                          headers=headers, top=top, observe=outputs[0],
                                          outputs=outputs, expected=expected))
    save(out/'ids.json',list(inventory))
    (out/'export').mkdir()
    save(out/'export/projects.json',inventory)


def stress_check(out):
    results = {}
    for key in cohort():
        root = out / key
        result = {}
        for side in ('original','fixed'):
            with TemporaryDirectory() as tmp:
                target = Path(tmp) / 'packet'
                shutil.copytree(root/'public',target)
                for filename in ('case.json','bench.sv'):
                    shutil.copyfile(root/'stress'/filename,target/filename)
                if side == 'fixed':
                    for name in sources(read(target/'case.json')):
                        shutil.copyfile(root/'private'/'rtl'/name,target/name)
                observed, width = measure(target)
                bad = sum(a != b for a,b in zip(observed, read(target/'case.json')['expected'], strict=True))
                require((bad > 0) == (side == 'original'), 'non-discriminating pressure test')
                result[side] = dict(checked=len(observed), failures=bad, width=width, tree=identity(target),
                                    outcomes=sha256(encoded(observed)).hexdigest())
        require(result['original']['width']==result['fixed']['width'], 'inconsistent widths')
        results[key] = dict(checks=result, manifest={name:digest(root/'stress'/name)
                                                for name in ('case.json','bench.sv')})
    return results


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('repos',type=Path)
    p.add_argument('out',type=Path)
    args = p.parse_args()
    generate(args.repos, args.out)
    print(SEAL, flush=True)
    print(json.dumps(stress_check(args.out), sort_keys=True))
