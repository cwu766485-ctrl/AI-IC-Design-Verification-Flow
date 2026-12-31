"""Rebuild two sealed historical RTL fixtures from their public Git objects."""
import argparse
from hashlib import sha1, sha256
import json
from pathlib import Path
from random import Random
import shutil
import subprocess
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import identity, measure, sources
from tools.v161.fresh import HEADER, OBS, TAIL

SPLITS = ('public', 'private', 'stress')
SEEDS = (7019, 16061, 24851)
SELECTION = Path(__file__).with_name('selection.json')
SEAL = '3b12e64e3bfe59795562b108c6f5ee24f1bb4c8b39542aaef57c07626557f01c'
SPECS = (
    """The chip I/O block exposes a normal eight-bit status register. During a
selected read with reset released, bit 7 is busy and bits 1:0 are the sampled,
active-low timer B and timer A inputs inverted. The timer value is held while
the read is active. Bits 6:2 are zero. A selected data write raises busy for a
bounded interval of about 32 complete chip-clock cycles. Read status well
inside this interval and after it has elapsed. A selected debug-mode read can
expose the low debug byte. When a read is not selected or reset is asserted,
the data output is zero and the bus direction is inactive.""",
    """In default 640x400 video mode each frame has 400 active lines in 449
line periods. The vertical pulse is active high for two lines after 12
front-porch lines, and 35 back-porch lines follow. The bench shortens horizontal
geometry through the video submodule's horizontal configuration inputs.
It uses 96 active pixels, a 16-pixel front porch, a 20-pixel active-low pulse,
and a 16-pixel back porch. The vertical line clock advances at the end of
the active horizontal window. Observe both sync pins and display enable in
the interiors of their expected intervals. The vertical timing configuration
comes from the unchanged connections in the original top. Bench models
provide the CPU and memory interfaces outside the sync signal path."""
)

VIDEO_ENVIRONMENT = """
module rj32(
  input clock, step, run_slow, input [15:0] D_prog, D_in,
  input run_fast, run_faster, erun, ack,
  output halt, error, skip, stall, output [7:0] A_prog, output clock_m,
  output [13:0] A_data, output [15:0] D_out, output w_en,
  output [25:0] db, output req
);
  assign {halt,error,skip,stall,A_prog,clock_m,A_data,D_out,w_en,db,req}=0;
endmodule
module prog_bram(input clk_i, input [7:0] addr_i, output [15:0] data_o);
  assign data_o=0;
endmodule
module tile_bram(input clk_i, input [10:0] addr_i, output [15:0] data_o);
  assign data_o=0;
endmodule
module map_bram(input clk_i, input [9:0] addr_i, output [7:0] data_o);
  assign data_o=0;
endmodule
module fbcolour_bram(input clk_i, input [8:0] addr_i, output [3:0] data_o);
  assign data_o=0;
endmodule
module framebuf_bram(input clk, input [8:0] rd_addr, wr_addr,
  input [7:0] data_in, input wr_en, output [7:0] data_out);
  assign data_out=0;
endmodule
"""


def status(n):
    rng = Random(SEEDS[n])
    bench = [HEADER, f"""
reg c1=0,c2=0,cs=1,wr=1,rd=1,ic=1;
reg timer_a=1,timer_b=1;
reg [1:0] address=0;
reg [7:0] data=0,control=0;
reg [13:0] debug_word=0;
wire [7:0] data_o;
wire io_dir,irq;
wire [9:0] obs={{io_dir,irq,data_o}};
ym3438_io dut(.MCLK(clk),.c1(c1),.c2(c2),.address(address),.data(data),
   .CS(cs),.WR(wr),.RD(rd),.IC(ic),.timer_a(timer_a),.timer_b(timer_b),
   .reg_21(control),.reg_2c(5'b0),.pg_dbg(1'b0),.eg_dbg(1'b0),
   .eg_dbg_inc(1'b0),.op_dbg(debug_word),.ch_dbg(9'b0),
   .data_o(data_o),.io_dir(io_dir),.irq(irq));
task pairs(input integer count); begin
   repeat(count) begin
      @(negedge clk); c1=1; c2=0;
      @(negedge clk); c1=0; c2=1;
      @(negedge clk); c2=0;
   end
end endtask
task sample; begin
   #1; {OBS}
end endtask
task pulse_write(input [7:0] value);
begin
   wr=0; address=1; data=value; cs=0;
   pairs(1);
   wr=1; cs=1;
end endtask
initial begin
   pulse_write(8'h55);
   pairs(6);
   ic=0;
   pairs(8);
   ic=1;
   pairs(44);
   timer_a=0; timer_b=0; pairs(1);
"""]
    expected = []

    def sample(direction, timer_bits, data):
        bench.append('sample();\n')
        expected.append((direction << 9) | (int(timer_bits == 0) << 8) | data)

    for trial in range((8, 15, 28)[n]):
        flags = trial % 4 if trial < 4 else rng.randrange(4)
        timer_a = 1 - (flags & 1)
        timer_b = 1 - (flags >> 1)
        pos = rng.randrange(5, 18)
        debug = rng.randrange(256)
        bench.append(f'timer_a={timer_a}; timer_b={timer_b}; pairs(1);\n')
        sample(1, flags, 0)
        bench.append('cs=0; rd=0;\n')
        sample(0, flags, flags)
        bench.append(f'timer_a={1-timer_a}; timer_b={1-timer_b}; pairs(1);\n')
        sample(0, flags, flags)
        bench.append(f'rd=1; cs=1; timer_a={timer_a}; timer_b={timer_b}; pairs(1);\n')
        bench.append(f"pulse_write(8'h{rng.randrange(256):02x}); pairs({pos}); cs=0; rd=0;\n")
        sample(0, flags, 128 | flags)
        bench.append(f"debug_word=14'h{debug:02x}; control=8'h40;\n")
        sample(0, flags, debug)
        bench.append(f'control=0; pairs({42-pos});\n')
        sample(0, flags, flags)
        bench.append('ic=0; pairs(3);\n')
        sample(1, flags, 0)
        bench.append('rd=1; cs=1; ic=1; pairs(5);\n')

    return 'ym3438_io', ['data_o', 'io_dir', 'irq'], ''.join(bench) + TAIL, expected


def video(n):
    rng = Random(SEEDS[n])
    bench = ["""module tb;
integer i=0;
reg clk=0;
always #1 clk=~clk;
reg cpu_clk=0,step=0,run=0;
reg [15:0] data=0;
wire hs,vs,de;
wire [2:0] obs={hs,vs,de};
top dut(.step(step), .run(run), .clk_cpu(cpu_clk), .clk_vga(clk),
   .D_in(data), .vga_hs(hs), .vga_vs(vs), .vga_de(de));
""", f"""
task advance(input integer ticks,input [15:0] value,input [2:0] cpu);
begin
    data=value; {{cpu_clk,step,run}}=cpu;
    repeat(ticks) @(negedge clk);
    {OBS}
end endtask
initial begin
    force dut.vgafrontpanel.res_H=12'd96;
    force dut.vgafrontpanel.fp_H=12'd16;
    force dut.vgafrontpanel.sync_H=12'd20;
    force dut.vgafrontpanel.bp_H=12'd16;
"""]
    expected = []
    times = set()
    required_lines = {0, 1, 398, 399, 400, 411, 412, 413, 414, 447, 448, 449, 450, 451}
    required_lines.update(rng.sample(list(range(2, 395)), 8 * (n + 1)))
    for line in required_lines:
        for start, end in ((20, 85), (102, 110), (119, 130), (139, 147)):
            times.add(line * 148 + rng.randrange(start, end))
    last = 0
    for now in sorted(times):
        lines, pixel = divmod(now, 148)
        line = lines % 449
        hs = not 112 <= pixel < 132
        vs_line = (line + int(pixel >= 96)) % 449
        vs = 412 <= vs_line < 414
        de = line < 400 and pixel < 96
        expected.append((int(hs) << 2) | (int(vs) << 1) | int(de))
        bench.append(f"advance({now-last},16'h{rng.randrange(65536):04x},3'd{rng.randrange(8)});\n")
        last = now
    end = TAIL.replace('#2000000', '#2500000')
    return 'top', ['vga_hs', 'vga_vs', 'vga_de'], ''.join(bench) + end + VIDEO_ENVIRONMENT, expected


def cohort():
    content = SELECTION.read_bytes()
    require(sha256(content).hexdigest() == SEAL, 'selection drift')
    entries = json.loads(content)
    owners = [entry['repo'].split('/')[0].casefold() for entry in entries]
    require(len(entries) == len(SPECS) == len(set(owners))
            and all('n' <= owner[0] <= 'z' for owner in owners), 'owner stratum')
    return {entry['id']: {key: value for key, value in entry.items() if key != 'id'}
            for entry in entries}


def generate(repos, out):
    inventory = cohort()
    out.mkdir(mode=0o700, parents=True)
    licenses = out / 'licenses'
    licenses.mkdir()
    provenance = {}
    for (uid, entry), build, spec in zip(inventory.items(), (status, video), SPECS, strict=True):
        git = ['git', '--no-replace-objects', '-c', 'protocol.allow=never', '-C',
               str(repos / entry['repo'])]

        def obj(*args):
            return subprocess.check_output([*git, *args])

        require(obj('rev-parse', entry['fix']+'^1').decode().strip() == entry['parent'],
                'wrong first parent')
        require(entry['fix'].encode() in obj('rev-list', '--first-parent', 'HEAD').splitlines(),
                'fix absent from first-parent history')
        root = out / uid
        receipt = {}
        names = [Path(path).name for path in entry['paths']]
        require(len(set(names)) == len(names), 'source basename collision')
        for location, rev in [('public', 'parent'), ('private/rtl', 'fix')]:
            folder = root / location
            folder.mkdir(mode=0o700, parents=True)
            receipt[rev] = {}
            for source, name in zip(entry['paths'], names, strict=True):
                object_name = entry[rev]+':'+source
                content = obj('cat-file', 'blob', object_name)
                blob = sha1(f'blob {len(content)}\0'.encode() + content,
                            usedforsecurity=False).hexdigest()
                require(blob == obj('rev-parse', object_name).decode().strip(), 'Git blob drift')
                (folder / name).write_bytes(content)
                receipt[rev][source] = dict(blob=blob, sha256=sha256(content).hexdigest())
        (licenses / (uid+'.txt')).write_bytes(obj('cat-file', 'blob', entry['fix']+':LICENSE'))
        (root / 'spec.md').write_text(spec+'\n')
        for n, side in enumerate(SPLITS):
            top, outputs, bench, expected = build(n)
            target = root / side
            target.mkdir(mode=0o700, exist_ok=True)
            (target / 'bench.sv').write_text(bench)
            save(target / 'case.json', dict(files=names, headers=[], top=top,
                 observe=outputs[0], outputs=outputs, expected=expected))
        provenance[uid] = receipt
    save(out / 'ids.json', list(inventory))
    (out / 'export').mkdir()
    save(out / 'export/projects.json', inventory)
    save(out / 'export/blobs.json', provenance)


def preflight(out):
    report = {}
    for uid in cohort():
        root = out / uid
        rows = {}
        for side in SPLITS:
            for rev in ('original', 'fixed'):
                with TemporaryDirectory() as td:
                    target = Path(td) / 'packet'
                    shutil.copytree(root / 'public', target)
                    for name in ('case.json', 'bench.sv'):
                        shutil.copyfile(root / side / name, target / name)
                    case = read(target / 'case.json')
                    if rev == 'fixed':
                        for name in sources(case):
                            shutil.copyfile(root / 'private/rtl' / name, target / name)
                    label = side+'_'+rev
                    try:
                        observed, width = measure(target)
                        bad = [i for i, (actual, expected) in
                               enumerate(zip(observed, case['expected'], strict=True))
                               if actual != expected]
                        rows[label] = dict(points=len(observed), errors=len(bad), width=width,
                                           tree=identity(target),
                                           sha256=sha256(encoded(observed)).hexdigest(),
                                           mismatch_prefix=bad[:12], seed=SEEDS[SPLITS.index(side)])
                        if (len(bad) > 0) != (rev == 'original'):
                            rows[label]['failure'] = 'failed differential control'
                    except Exception as error:
                        diagnostic = getattr(error, 'stderr', b'')
                        detail = diagnostic.decode(errors='replace').strip() if diagnostic else str(error)
                        rows[label] = dict(failure=f'{type(error).__name__}: {detail[-800:]}')
                    print(uid, label, rows[label].get('points'), rows[label].get('errors'),
                          rows[label].get('failure', ''), flush=True)
            old, fixed = rows[side+'_original'], rows[side+'_fixed']
            if old.get('width') != fixed.get('width'):
                fixed['width_failure'] = 'observation width differs from original'
        report[uid] = rows
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repos', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('checks', type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--preflight-only', action='store_true')
    action.add_argument('--generate-only', action='store_true')
    args = parser.parse_args()
    if not args.preflight_only:
        generate(args.repos, args.out)
    if not args.generate_only:
        controls = preflight(args.out)
        save(args.checks, controls)
        if any('failure' in row or 'width_failure' in row
               for rows in controls.values() for row in rows.values()):
            parser.exit(1, 'differential preflight failed\n')
