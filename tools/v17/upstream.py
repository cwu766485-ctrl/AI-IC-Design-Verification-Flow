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
from tools.v14r5.packet import measure, packet, identity, sources
from tools.v161.fresh import HEADER, TAIL, OBS

SELECTION = """First evaluation freeze. The project cohort, order and source commits precede all simulation.
Owner and repository cannot be V1.4 R3-6, V1.5, V1.6 HWE-Bench or AICFlow historical owners.
Different owners and distinct hardware functions, no fork aliases. Each should have a real functional fix
with a publicly checkable bus or datapath contract, pure HDL and no unavailable IP. Include at least one
multi-file design, at least one multi-site protocol change. Read only relevant synthesizable source paths
at the given patch and its first parent. Independently implement public, private and stress fixtures.
No solver inspection, no benchmark redrawing based on success. Report unavailable rows and testbench corrections.
Public tests first create a failure, then separately check the published fix; repeat on both withheld tests.
All old signals including protocol failures must be faithfully represented; never silently suppress unknowns.
7d125cb81944635f laforest/FPGADesignElements 9df356c70f21a682d2e8805f2beda6b8a2ed4227 dbaa474e4252979865b8c983f622d48ce06e285e Accumulator_Binary.v Adder_Subtractor_Binary.v Annuller.v Width_Adjuster.v CarryIn_Binary.v Register.v Register_Pipeline.v Multiplexer_Binary_Behavioural.v
b44e0a3a4cc11c21 jeras/sockit_owm ed0095ba59e2ed36a49a47749472521a3b29c073 251115202b446f77e5ad61fe60d291cc60333a89 sockit_owm/sockit_owm.v
c73e413e24253d6b WangXuan95/FPGA-UART d4937328dd9d12826dd760208ebdb39385efcc2f 1d934025fc183efe75b47bf00b36ccbe6de20926 RTL/axi_stream_to_uart_tx.sv
"""
SEAL = 'ced618544f8709019c9d067bfa4b6ba86af9c04b883678f8047cf45f7ae95d88'
SPLITS = ('public', 'private', 'stress')
SPECS = (
    """Parameterized accumulator. When enabled, a clear restores INITIAL_VALUE, load stores
the supplied value, and an increment adds its operand and carry-in modulo 2**WORD_WIDTH.
The carry-in belongs only to increments. The command completes after EXTRA_PIPE_STAGES + 1
enabled edges including acceptance. Wait for completion before issuing the next command.
Disabling the clock enable holds state and done indications. Preserve subtraction, the other
arithmetic flags and the interface. Observe {clear_done,load_done,increment_done,accumulated_value}.""",
    """Memory-mapped two-port 1-Wire master. A write starts the requested cycle immediately,
even on a speed change. Bits 8, 6, 2, 1, 0 select port, transmit interrupt enable, overdrive,
reset and data. Use normal and overdrive base periods of 7.5 and 1.0 microseconds, respectively,
with separately configured divider ratios. In normal/overdrive, reset drives low for 64/48 ticks
and takes 128/96 ticks. A zero drives low for 8/6 ticks, a one for 1/1, with total slot length
9/7. Observe {interrupt,overdrive,busy,drive_low[1:0]} after the write and on following clocks.
Assert transmit completion at the end of the transfer. Preserve other timing options and I/O.""",
    """AXI-stream to serial text. Each accepted word is encoded as uppercase ASCII hexadecimal,
most significant digit first. Round the width up to a nibble with leading zero bits and preserve
leading zero digits. Append a space or, for a terminal word, LF. The serial line idles high,
has a low start, eight LSB-first bits per character and high stop. Keep FIFO, reset and divider
behavior. Observe each received ASCII byte. Observation code 0x100 denotes unknown data or an
invalid frame.""",
)


def cohort():
    require(sha256(SELECTION.encode()).hexdigest() == SEAL, 'selection drift')
    result = {}
    for line in SELECTION.splitlines()[-3:]:
        key, repo, parent, fix, *paths = line.split()
        result[key] = dict(repo=repo, parent=parent, fix=fix, paths=paths)
    return result


def accumulator(n):
    width, depth, seed, initial = [(8, 0, 1701, 9), (5, 1, 2137, 26), (13, 3, 5321, 4095)][n]
    mask = (1 << width) - 1
    rng = Random(seed)
    bench = HEADER + f"""
localparam W={width};
reg en=0, ci; reg [2:0] action=0; reg [W-1:0] arg=0;
wire clear_ack, load_ack, inc_ack; wire [W-1:0] q;
wire [W+2:0] obs={{clear_ack,load_ack,inc_ack,q}};
Accumulator_Binary #(.WORD_WIDTH(W),.EXTRA_PIPE_STAGES({depth}),.INITIAL_VALUE({initial})) dut(
  .clock(clk),.clock_enable(en),.clear(action[2]),.load_valid(action[1]),.increment_valid(action[0]),
  .increment_carry_in(ci),.increment_add_sub(1'b0),.increment_value(arg),.load_value(arg),
  .accumulated_value(q),.clear_done(clear_ack),.increment_done(inc_ack),.load_done(load_ack));
task step(input take, input [2:0] command, input [W-1:0] data, input carry); begin
  en=take; action=command; arg=data; ci=carry; @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""
    expected = []
    value, done = initial, 0
    for j in range((32, 45, 64)[n]):
        op = (1, 2, 1, 4, 2, 1, 4, 1)[j % 8]
        data = (mask if j % 5 == 0 else rng.randrange(mask + 1))
        carry = (j // 2 + j // 8) % 2
        for tick in range(depth + 1):
            if rng.randrange(4) == 0:
                bench += f'step(0,0,{rng.randrange(mask+1)},{1-carry});\n'
                expected.append(done << width | value)
            bench += f'step(1,{op if tick == 0 else 0},{data},{carry if not tick else 1-carry});\n'
            done = op if tick == depth else 0
            if done:
                value = {1: (value + data + carry) & mask, 2: data, 4: initial}[op]
            expected.append(done << width | value)
        bench += 'step(1,0,0,0);\n'
        done = 0
        expected.append(value)
    return ('Accumulator_Binary', ['clear_done','load_done','increment_done','accumulated_value'],
            bench+TAIL, expected)


def onewire(n):
    normal, fast = [(4, 2), (7, 3), (3, 1)][n]
    bench = HEADER + f"""
reg rst=1, wr=0; reg [31:0] command=0; wire [1:0] drive_low;
wire irq; wire [31:0] status; wire [4:0] obs={{irq,status[2:1],drive_low}};
sockit_owm #(.OWN(2),.CDR_N({normal}),.CDR_O({fast})) dut(
 .clk(clk),.rst(rst),.bus_read(1'b0),.bus_write(wr),.bus_writedata(command),
 .bus_readdata(status),.bus_interrupt(irq),.onewire_e(drive_low),.onewire_i(2'b11));
task send(input [31:0] ctrl, input integer length); integer k; begin
  wr=1; command=ctrl; @(negedge clk); {OBS}
  wr=0; command=0;
  for(k=0;k<length;k=k+1) begin @(negedge clk); {OBS} end
end endtask
initial begin repeat(3) @(negedge clk); rst=0;
"""
    transfers = [[4,5,0,1,6,2], [1,6,6,0,4,0,5,2], [2,5,4,1,0,6,2,4,6]][n]
    expected = []
    for j, code in enumerate(transfers):
        selected = (j + n) % 2
        speed, reset, bit = code >> 2, (code >> 1) & 1, code & 1
        divider = fast if speed else normal
        low = divider * ((48 if speed else 64) if reset else 1 if bit else (6 if speed else 8))
        duration = divider * ((96 if speed else 128) if reset else (7 if speed else 9))
        ticks = duration + ((j + n) % 4)
        irq = int(n != 2 or j % 3 != 0)
        bench += f'send({selected * 256 + irq * 64 + code},{ticks});\n'
        for cycle in range(ticks + 1):
            expected.append((int(cycle >= duration) * irq << 4) | (speed << 3)
                            | (int(cycle < duration) << 2) | (int(cycle < low) << selected))
    return 'sockit_owm', ['bus_interrupt','bus_readdata','onewire_e'], bench+TAIL, expected


def uart(n):
    width, divider = [(12, 6), (17, 8), (32, 4)][n]
    bench = HEADER + f"""
localparam W={width}, D={divider};
reg rst_n=0, valid=0, last=0; reg [W-1:0] data=0; wire ready, tx;
reg [8:0] obs; reg [7:0] value;
axi_stream_to_uart_tx #(.DATA_WIDTH(W),.CLK_DIV(D),.FIFO_ASIZE(3)) dut (
 .aclk(clk),.aresetn(rst_n),.tvalid(valid),.tlast(last),.tready(ready),.tdata(data),.uart_tx(tx));
task frame; integer j; begin
  @(negedge tx); repeat(D/2) @(negedge clk);
  for(j=0;j<8;j=j+1) begin repeat(D) @(negedge clk); value[j]=tx; end
  repeat(D) @(negedge clk);
  obs = ((^value === 1'bx) || (tx !== 1'b1)) ? 9'h100 : {{1'b0,value}};
  {OBS}
end endtask
task put(input [W-1:0] word, input terminal); begin
  data=word; last=terminal; valid=1; @(posedge clk); while(!ready) @(posedge clk);
  @(negedge clk); valid=0; last=0;
end endtask
initial begin repeat(3) @(negedge clk); rst_n=1;
fork
  begin
"""
    rng = Random(17311 + n * 709)
    expected = []
    words = [0, (1 << width)-1, 0xa5b, 0x105] + [rng.getrandbits(width) for _ in range((2, 7, 13)[n])]
    for j, word in enumerate(words):
        terminal = int(j % 3 == n or j == len(words)-1)
        bench += f'    put({width}\'h{word:X},{terminal});\n'
        expected += list(f'{word:0{(width+3)//4}X}'.encode()) + [10 if terminal else 32]
    bench += f'  end\n  begin repeat({len(expected)}) frame; end\njoin\n'
    return 'axi_stream_to_uart_tx', ['uart_tx'], bench+TAIL, expected


def generate(repos, out):
    inventory = cohort()
    out.mkdir(mode=0o700, parents=True)
    for (key, p), fn, spec in zip(inventory.items(), (accumulator, onewire, uart), SPECS, strict=True):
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
            save(target/'case.json', dict(files=[Path(x).name for x in p['paths']],
                                          top=top, observe=outputs[0], outputs=outputs, expected=expected))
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
