"""Evaluator-only V1.10 history A. Reads pinned public Git objects."""
import argparse
from hashlib import sha256
from pathlib import Path
from random import Random
import shutil
import subprocess
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import identity, measure, sources
from tools.v161.fresh import HEADER, OBS, TAIL


SELECTION = """V1.10 history A. Four distinct GitHub public RTL repositories from the A–M/digit owner stratum.
Selected by first-parent functional history, old-project exclusion and bounded independent bench feasibility.
Retain all locked projects even if precheck fails. No model access or outcomes used during selection.
Pinned parent and fixed files are extracted as unchanged blobs. Three independently generated bench suites.
f291a71e40c5841f EttusResearch/fpga 519fb44355020172e78478c5486bbf4eab2b2515 b0f88e242bee5f96fe57f21276a95d56681470ab usrp3/lib/axi/axi_dma_master.v usrp3/lib/axi/axi_defs.v
bbe0628c1ea0d69a emard/ulx3s-misc ef37a45eea8e10e4f1b468a6c455d24312a72bb8 73cc264483ca1099735c9436e0835c66af829af7 examples/lcd_st7789/micropython/st7789_240x240_spi_slave/proj/hdl/draw_line.v
9a8c36a1cec5a5a0 aolofsson/oh cdef6141b4e0ab350b49d5cf0321cb60b5b0335b d246529b4b0bd0920f460a570ff6f6f6fcc2c1e3 common/hdl/oh_iddr.v
c80283926aeb1201 MiSTer-devel/Template_MiSTer e901a9fa6548f4eb024619357b89d48be94fd9f8 d6324f239f43d3b357ddcd82326e10533e32af6e sys/arcade_video.v
"""
SEAL = 'fc9acabec44524a288436caa11dabb96d49333df622600683645e4b72bd6ac18'
SPLITS = ('public', 'private', 'stress')
SPECS = (
    """A DMA controller translates each accepted command into one AXI address transfer.
The two address channels run independently. Once valid, hold the address and length until
ready accepts them, then drop valid even if ready stays high. The command source may change
its input after acceptance. Synchronous reset clears both valid outputs. Observe
{AWVALID, valid AWADDR/AWLEN or zero, ARVALID, valid ARADDR/ARLEN or zero} after each edge.""",
    """A Bresenham line engine samples endpoints and color when idle and requested. It
asserts busy immediately, allows three following edges for setup, then presents its first
normalized pixel. Before setup finishes there is no pixel request. The engine normalizes
endpoints left to right along the major axis. It advances one pixel while the sink is idle,
holds while the sink is busy, and returns idle after the final pixel. Inputs can change while
busy. Observe busy, pixel request and valid requested coordinates and color.""",
    """A clock-enabled DDR receiver aligns the previous enabled rising-edge sample and
the latest enabled falling-edge sample as a pair on an enabled rising edge. Outputs hold
on disabled rising edges. Disabled falling edges preserve the last falling-edge sample.
Input data is stable around each edge. Warm up both paths before observing {q1,q2} after
the rising edge.""",
    """A triple-buffered video controller has independent capture and display boundaries.
A rising source VS completes the active capture frame. A rising framebuffer vertical blank
displays the newest complete frame or repeats the current frame if none completed.
Coincident boundaries can display the just-completed frame. Capture continues on a buffer
different from the displayed one. Prime indices with boundary signals. Observe the buffer
indices on the DDR write address and displayed base after each sampled edge.""",
)


def cohort():
    require(sha256(SELECTION.encode()).hexdigest() == SEAL, 'selection drift')
    inventory = {}
    for line in SELECTION.splitlines()[-len(SPECS):]:
        key, repo, parent, fix, *paths = line.split()
        inventory[key] = dict(repo=repo, parent=parent, fix=fix, paths=paths, kind='natural')
    owners = {row['repo'].split('/')[0].casefold() for row in inventory.values()}
    require(len(owners) == len(inventory) == len(SPECS), 'duplicate project owner')
    require(all(owner[0] in '0123456789abcdefghijklm' for owner in owners), 'owner stratum')
    return inventory


def dma(n, control=False):
    trials, seed = ((8, 6019), (14, 12073), (27, 20627))[n]
    rng = Random(seed)
    bench = HEADER + f"""
reg rst=1,wc=0,rc=0,awr=0,arr=0;
reg [31:0] wa=0,ra=0;
reg [7:0] wl=0,rl=0;
wire awv,arv;
wire [31:0] aw,ar;
wire [7:0] alw,alr;
wire [81:0] obs={{awv,(awv ? {{aw,alw}} : 40'd0),arv,(arv ? {{ar,alr}} : 40'd0)}};
axi_dma_master dut(
 .aclk(clk),.areset(rst),.write_ctrl_valid(wc),.write_addr(wa),.write_count(wl),
 .read_ctrl_valid(rc),.read_addr(ra),.read_count(rl),
 .write_data(64'd0),.write_data_valid(1'b0),.read_data_ready(1'b1),
 .m_axi_awvalid(awv),.m_axi_awaddr(aw),.m_axi_awlen(alw),.m_axi_awready(awr),
 .m_axi_arvalid(arv),.m_axi_araddr(ar),.m_axi_arlen(alr),.m_axi_arready(arr),
 .m_axi_wready(1'b0),.m_axi_bid(1'b0),.m_axi_bresp(2'd0),.m_axi_buser(1'b0),.m_axi_bvalid(1'b0),
 .m_axi_rid(1'b0),.m_axi_rdata(64'd0),.m_axi_rresp(2'd0),
 .m_axi_rlast(1'b0),.m_axi_ruser(1'b0),.m_axi_rvalid(1'b0));
task tick(input reset_now,input [3:0] cfg,input [39:0] write_cmd,input [39:0] read_cmd);
 begin
  rst=reset_now; {{wc,rc,awr,arr}}=cfg; {{wa,wl}}=write_cmd; {{ra,rl}}=read_cmd;
  @(negedge clk); {OBS}
 end
endtask
initial begin @(negedge clk);
"""
    expected = []
    for trial in range(trials):
        launch = (1 + rng.randrange(3), 1 + rng.randrange(3))
        stalls = (0, 0) if control else (
            1 + rng.randrange(4 + n), 0 if trial % 4 == 0 else 1 + rng.randrange(3 + n))
        accepted = tuple(start + max(1, delay) for start, delay in zip(launch, stalls))
        payload = tuple((rng.randrange(1 << 27) << 11) | rng.randrange(1, 9) for _ in range(2))
        for tick in range(-1, max(accepted) + 3):
            command = tuple(data if tick == phase else rng.getrandbits(40)
                            for data, phase in zip(payload, launch))
            cfg = ((int(tick == launch[0]) << 3) | (int(tick == launch[1]) << 2)
                   | (int(tick >= launch[0] + stalls[0]) << 1)
                   | int(tick >= launch[1] + stalls[1]))
            bench += f"tick({int(tick < 0)},4'h{cfg:x},40'h{command[0]:010x},40'h{command[1]:010x});\n"
            visible = [(1 << 40) | data if start <= tick < stop else 0
                       for start, stop, data in zip(launch, accepted, payload)]
            expected.append((visible[0] << 41) | visible[1])
    return 'axi_dma_master', ['m_axi_awvalid', 'm_axi_awaddr', 'm_axi_awlen',
                              'm_axi_arvalid', 'm_axi_araddr', 'm_axi_arlen'], bench + TAIL, expected


def raster(n, control=False):
    trials, seed = ((7, 6653), (15, 19391), (30, 33289))[n]
    rng = Random(seed)
    bench = HEADER + f"""
reg launch=0,stall=0;
reg [15:0] ax=0,ay=0,bx=0,by=0,c=0;
wire busy,pixel;
wire [15:0] x,y,color;
wire [47:0] payload={{x,y,color}};
wire known = pixel && (^payload !== 1'bx);
wire [50:0] obs={{busy,pixel,known,(known ? payload : 48'd0)}};
draw_line dut(.clk(clk),.plot(launch),.busy(busy),.x0(ax),.y0(ay),.x1(bx),.y1(by),.color(c),
 .hvline_plot(pixel),.hvline_busy(stall),.hvline_x(x),.hvline_y(y),.hvline_color(color));
task tick(input l,input s,input [79:0] values,input check_now);
 begin
  launch=l; stall=s; {{ax,ay,bx,by,c}}=values;
  @(negedge clk);
  if (check_now) begin {OBS} end
 end
endtask
initial begin @(negedge clk);
"""
    expected = []
    for trial in range(trials):
        ax, ay = rng.randrange(32, 90), rng.randrange(32, 90)
        dx, dy = (trial % 5) + 1 + n, (trial % 3) + 1
        if trial % 2:
            dx, dy = dy, dx
        bx = ax + (-dx if trial % 4 >= 2 else dx)
        by = ay + (-dy if trial % 3 else dy)
        if trial == 0:
            bx, by = ax, ay
        color = rng.getrandbits(16)
        start = sum(v << (16 * (4 - k)) for k, v in enumerate((ax, ay, bx, by, color)))
        steep = abs(by - ay) > abs(bx - ax)
        p, q, end_p, end_q = (ay, ax, by, bx) if steep else (ax, ay, bx, by)
        if p > end_p:
            p, q, end_p, end_q = end_p, end_q, p, q
        major, minor = end_p - p, abs(end_q - q)
        direction = 1 if q < end_q else -1
        error = major // 2
        for phase in range(3):
            data = start if phase == 0 else rng.getrandbits(80)
            bench += f"tick({int(phase == 0)},0,80'h{data:020x},{int(not control)});\n"
            if not control:
                expected.append(1 << 50)
        for major_coordinate in range(p, end_p + 1):
            x, y = (q, major_coordinate) if steep else (major_coordinate, q)
            pixel = (7 << 48) | (x << 32) | (y << 16) | color
            for repeat in range(1 + rng.randrange(n + 2)):
                bench += f"tick(0,{int(repeat != 0)},80'h{rng.getrandbits(80):020x},1);\n"
                expected.append(pixel)
            error -= minor
            if error < 0:
                q += direction
                error += major
        bench += "tick(0,0,80'd0,1);\n"
        expected.append(0)
    return 'draw_line', ['busy', 'hvline_plot', 'hvline_x', 'hvline_y', 'hvline_color'], bench + TAIL, expected


def ddr(n, control=False):
    width, cycles, seed = ((5, 50, 21929), (11, 109, 29411), (19, 255, 40031))[n]
    rng = Random(seed)
    bench = HEADER + f"""
localparam W={width};
reg ce=1;
reg [W-1:0] d=0;
wire [W-1:0] q1,q2;
wire [2*W-1:0] obs={{q1,q2}};
oh_iddr #(.DW(W)) dut(.clk(clk),.ce(ce),.din(d),.q1(q1),.q2(q2));
task tick(input rise_en,input fall_en,input [W-1:0] rise_data,input [W-1:0] fall_data);
 begin
  ce=rise_en; d=rise_data; @(posedge clk); #1; {OBS}
  ce=fall_en; d=fall_data; @(negedge clk); #1;
 end
endtask
initial begin repeat(2) @(negedge clk); #1;
"""
    staged_rise = staged_fall = 0
    out = 0
    expected = []
    for j in range(cycles):
        rise_en = j < 3 or rng.randrange(5) not in (0, 2)
        fall_en = j < 3 or rng.randrange(4) != 0
        rise_data = 0 if control else rng.getrandbits(width)
        fall_data = rng.getrandbits(width)
        bench += (f"tick({int(rise_en)},{int(fall_en)},"
                  f"{width}'h{rise_data:x},{width}'h{fall_data:x});\n")
        if rise_en:
            out = (staged_rise << width) | staged_fall
            staged_rise = rise_data
        if fall_en:
            staged_fall = fall_data
        expected.append(out)
    return 'oh_iddr', ['q1', 'q2'], bench + TAIL, expected


def frames(n, control=False):
    run, base, seed = ((35, 0x12, 311), (92, 0x29, 3343), (197, 0x41, 23197))[n]
    rng = Random(seed)
    bench = HEADER + f"""
reg vs=0,vbl=0,low_latency=0;
wire [28:0] write_addr;
wire [31:0] display_addr;
wire [3:0] obs={{write_addr[21:20],display_addr[24:23]}};
screen_rotate #(.MEM_BASE(7'h{base:x})) dut(
 .CLK_VIDEO(clk),.CE_PIXEL(1'b0),.VGA_R(8'd0),.VGA_G(8'd0),.VGA_B(8'd0),
 .VGA_HS(1'b0),.VGA_VS(vs),.VGA_DE(1'b0),.rotate_ccw(1'b0),
 .no_rotate(1'b0),.flip(1'b0),.FB_VBL(vbl),.FB_LL(low_latency),.DDRAM_BUSY(1'b0),
 .DDRAM_ADDR(write_addr),.FB_BASE(display_addr));
task tick(input s,input b,input low,input check_now);
 begin
  vs=s; vbl=b; low_latency=low; @(negedge clk);
  if (check_now) begin {OBS} end
 end
endtask
initial begin @(negedge clk);
 // Prime the two selectors using boundary signals.
 tick(1,0,0,0);
 tick(0,1,0,0);
 tick(1,0,1,0);
 tick(0,0,{int(control)},0);
"""
    writer, display, pending = 0, 1, None
    prior_source = prior_display = False
    expected = []
    directed = [(0, 1), (0, 0), (1, 0), (0, 0), (1, 1), (0, 0),
                (1, 0), (0, 0), (1, 0), (0, 1), (0, 0), (0, 1)]
    for j in range(run):
        if j < len(directed):
            s, b = directed[j]
        else:
            s, b = int(rng.randrange(3) == 0), int(rng.randrange(4) == 0)
        source_edge, display_edge = s and not prior_source, b and not prior_display
        prior_source, prior_display = bool(s), bool(b)
        if control:
            if display_edge:
                display = 1 - writer
            if source_edge:
                writer = 1 - writer
        else:
            if source_edge:
                pending = writer
                writer = (set(range(3)) - {writer, display}).pop()
            if display_edge and pending is not None:
                display, pending = pending, None
        bench += f"tick({s},{b},{int(control)},1);\n"
        expected.append((writer << 2) | display)
    return 'screen_rotate', ['DDRAM_ADDR', 'FB_BASE'], bench + TAIL, expected


BUILDERS = (dma, raster, ddr, frames)
HEADERS = {'axi_defs.v'}


def git_objects(repos, row, *args):
    return subprocess.check_output(['git', '--no-replace-objects', '-c', 'protocol.allow=never',
                                    '-C', str(repos / row['repo']), *args])


def case_data(paths, top, outputs, expected):
    names = [Path(path).name for path in paths]
    return dict(files=[x for x in names if x not in HEADERS],
                headers=[x for x in names if x in HEADERS],
                top=top, observe=outputs[0], outputs=outputs, expected=expected)


def generate(repos, out):
    inventory = cohort()
    out.mkdir(mode=0o700, parents=True)
    for (key, row), build, spec in zip(inventory.items(), BUILDERS, SPECS, strict=True):
        require(git_objects(repos, row, 'rev-parse', row['fix'] + '^1').decode().strip()
                == row['parent'], 'wrong parent')
        require(row['fix'].encode() in git_objects(repos, row, 'rev-list', '--first-parent', 'HEAD').splitlines(),
                'fix is outside default first-parent history')
        root = out / key
        for side, rev in [('public', 'parent'), ('private/rtl', 'fix')]:
            target = root / side
            target.mkdir(mode=0o700, parents=True)
            for path in row['paths']:
                (target / Path(path).name).write_bytes(git_objects(repos, row, 'cat-file', 'blob',
                                                                  row[rev] + ':' + path))
        (root / 'spec.md').write_text(spec + '\n', encoding='utf-8')
        for n, split in enumerate(SPLITS):
            top, outputs, bench, expected = build(n)
            target = root / split
            target.mkdir(mode=0o700, exist_ok=True)
            (target / 'bench.sv').write_text(bench, encoding='utf-8')
            save(target / 'case.json', case_data(row['paths'], top, outputs, expected))
    save(out / 'ids.json', list(inventory))
    (out / 'export').mkdir()
    save(out / 'export/projects.json', inventory)


def check_case_split(root, row, build, n, side, *, control=False, runner=measure):
    split = SPLITS[n]
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / 'packet'
        shutil.copytree(root / 'public', folder)
        shutil.copyfile(root / split / 'bench.sv', folder / 'bench.sv')
        shutil.copyfile(root / split / 'case.json', folder / 'case.json')
        if control:
            top, outputs, bench, expected = build(n, control=True)
            (folder / 'bench.sv').write_text(bench, encoding='utf-8')
            (folder / 'case.json').write_bytes(encoded(case_data(row['paths'], top, outputs, expected)))
        case = read(folder / 'case.json')
        if side == 'fixed':
            for name in sources(case):
                shutil.copyfile(root / 'private' / 'rtl' / name, folder / name)
        observed, width = runner(folder)
        errors = [i for i, (actual, expected) in enumerate(zip(observed, case['expected'], strict=True))
                  if actual != expected]
        return dict(checked=len(observed), failures=len(errors), width=width,
                    first_failure=errors[0] if errors else None, tree=identity(folder),
                    outcomes=sha256(encoded(observed)).hexdigest(), bench=digest(folder / 'bench.sv'))


def check_all(out, *, keys=None):
    results = {}
    for (key, row), build in zip(cohort().items(), BUILDERS, strict=True):
        if keys is not None and key not in keys:
            continue
        root = out / key
        checks, controls = {}, {}
        for n, split in enumerate(SPLITS):
            checks[split], controls[split] = {}, {}
            for side in ('original', 'fixed'):
                checks[split][side] = check_case_split(root, row, build, n, side)
                controls[split][side] = check_case_split(root, row, build, n, side, control=True)
        results[key] = dict(checks=checks, controls=controls)
    return results


def verify(results):
    for key, summary in results.items():
        for split in SPLITS:
            check, control = summary['checks'][split], summary['controls'][split]
            require(check['original']['failures'] > 0 and check['fixed']['failures'] == 0,
                    f'non-discriminating bench {key} {split}')
            require(control['original']['failures'] == control['fixed']['failures'] == 0,
                    f'control failed {key} {split}')
            require(check['original']['width'] == check['fixed']['width']
                    == control['original']['width'] == control['fixed']['width'],
                    f'inconsistent width {key} {split}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repos', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    generate(args.repos, args.out)
