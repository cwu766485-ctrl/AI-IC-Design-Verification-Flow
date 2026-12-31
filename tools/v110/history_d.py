"""Rebuild evaluator-only replication RTL fixtures from frozen public Git objects."""
import argparse
from hashlib import sha256
from pathlib import Path
from random import Random
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import identity, measure, sources
from tools.v161.fresh import HEADER, OBS, TAIL

SELECTION = """V1.10 独立复现历史队列 D。三个维护者账号 N–Z 的公开 RTL 项目。
依据公开修复与第一父关系、独立可验证的单时钟时序行为选样。
锁定在首次仿真及求解器访问之前，保留每项原始结果和预检失败。
176c6b3354faa996 nand2mario/snestang a3bf873e488971b668801adf1991805cc9386dc3 620ab26ed4d1d8d6dadb0e6a178fce200378fcf9 src/mega138k/sdram_snes_2ch.v
5c87b455333f5f00 svofski/vector06cc 02424b1a2ebbac5c8772ff7bb09788e0241009f9 74865bf88e3dec1dcd46a1c590c4960abf22a664 src/i8253/8253.v
8dd7e380ad168ee7 Wissance/QuickSPI 75e4baf7d77bd746d1d83d20b889bbdb0e8d33b9 d82244f519c06158797126ff4f7e82eee3bc065a src/quick_spi.v
"""
SEAL = '2fd409dbafecbc167e5299029d4c9316bfb827cf6e97f8490a2789cbe2f71e13'
SPLITS = ('public', 'private', 'stress')
TIMER_UID = '5c87b455333f5f00'
SPECS = (
    """Single-clock SDRAM command controller with synchronous active-low reset.
Wait for configuration to finish before issuing requests. ARAM writes request a
bank-2 row activation. At that activation, capture the byte address, width selector,
and write data. Two clock edges later, issue one bank-2 write using that captured
column, byte mask, and data even if all input bits changed during the intervening
cycles. Inactive cases issue neither request nor a command. Observe post-edge
activation, write, and idle cycles at the SDRAM pins, with unused bits masked.""",
    """Programmable timer counter in binary rate-generator mode. Configure the
low-byte/high-byte load mode then load a nonzero divisor of at least three. Once
started, advance one count per asserted timer clock enable. The output stays high
until the terminal count of one, then stays low for exactly one enabled interval
before reloading the divisor. A disabled timer edge holds the count and output.
Program several distinct divisors and vary the number of disabled cycles. Observe
the timer output after both enabled and disabled edges.""",
    """Single-clock SPI initiator with independent read and write transfer lengths.
Start while idle and enabled. Assert the selected chip select on the next cycle,
then toggle the serial clock once per system edge for the outgoing word plus the
operation-specific number of edges. Reads add the configured turnaround edges and
two edges per received bit. Writes add only the configured write padding edges.
Release chip select, restore the clock idle level, update the received data, and
raise a one-cycle completion pulse on the edge after the final serial toggle.
A reset may be followed by either operation and mixed operations may share a run.
Check both chip selects, serial clock, completion, and received data with MISO high.""",
)


def dram(n):
    rng = Random((4091, 5701, 22571)[n])
    freq = (100_000, 140_000, 230_000)[n]
    bursts = (8, 17, 37)[n]
    bench = [HEADER, f"""
reg rstn=0, request=0, wide=0;
reg [15:0] address=0, data=0;
wire busy;
wire [15:0] dq;
wire [12:0] saddr;
wire [1:0] bank, dqm;
wire [3:0] command;
wire activate=command==4'b0011, write_cmd=command==4'b0100;
// [31:30] type, [29:28] bank, [27:19] address, [18] AP, [17:16] mask, [15:0] data
wire [31:0] obs=activate ? {{2'd1,bank,saddr[8:0],1'b0,2'b0,16'b0}} :
    write_cmd ? {{2'd2,bank,saddr[8:0],saddr[10],dqm,dq}} : 32'b0;
sdram_snes #(.FREQ({freq})) dut(.clk(clk),.clkref(1'b0),.resetn(rstn),.busy(busy),
    .aram_16(wide),.aram_addr(address),.aram_din(data),.aram_rd(1'b0),.aram_wr(request),
    .cpu_din(16'b0),.cpu_port(1'b0),.cpu_addr(23'b0),.cpu_rd(1'b0),.cpu_wr(1'b0),.cpu_ds(2'b0),
    .bsram_addr(20'b0),.bsram_din(8'b0),.bsram_rd(1'b0),.bsram_wr(1'b0),
    .rv_addr(22'b0),.rv_din(16'b0),.rv_ds(2'b0),.rv_rd(1'b0),.rv_wr(1'b0),
    .SDRAM_DQ(dq),.SDRAM_A(saddr),.SDRAM_BA(bank),.SDRAM_DQM(dqm),
    .SDRAM_nCS(command[3]),.SDRAM_nRAS(command[2]),.SDRAM_nCAS(command[1]),.SDRAM_nWE(command[0]));
task tick(input wr,input w,input [15:0] a,input [15:0] x); begin
    request=wr; wide=w; address=a; data=x; @(negedge clk); {OBS}
end endtask
initial begin
    repeat (5) @(negedge clk);
"""]
    expected = []

    def step(wr, width, addr, data, outcome=0):
        bench.append(f"tick({wr},{width},16'h{addr:04x},16'h{data:04x});\n")
        expected.append(outcome)

    for group in range(2):
        bench.append('rstn=0; request=0; repeat (5) @(negedge clk); rstn=1;\n')
        bench.append("while (busy !== 1'b0) @(negedge clk);\n")
        for index in range(bursts + group):
            addr, data = rng.getrandbits(16), rng.getrandbits(16)
            width = index % 2
            valid = index % 7 != 6
            activation = (1 << 30) | (2 << 28) | ((addr >> 10) << 19)
            mask = 0 if width else (1 if addr & 1 else 2)
            write = ((2 << 30) | (2 << 28) | (((addr >> 1) & 511) << 19) |
                     (1 << 18) | (mask << 16) | data)
            step(0, width, addr, data)
            step(0, width, addr, data)
            step(int(valid), width, addr, data, activation if valid else 0)
            step(0, 1-width, addr^0xFFFF, data^0xA5A5)
            step(0, 1-width, addr^0xFF09, data^0x5A5A, write if valid else 0)
            step(0, width, addr, data)
    outputs = ['SDRAM_nCS','SDRAM_nRAS','SDRAM_nCAS','SDRAM_nWE','SDRAM_A','SDRAM_BA','SDRAM_DQM']
    return 'sdram_snes', outputs, ''.join(bench) + TAIL, expected


def timer(n):
    rng = Random((7193, 37199, 60209)[n])
    reloads = ((3, 6), (4, 9, 13), (7, 11, 16, 19))[n]
    bench = [HEADER, f"""
reg en=0, te=0, set_ctrl=0, write_count=0;
reg [7:0] data=0;
wire obs;
pit8253_counterunit dut(.clk(clk),.ce(en),.tce(te),.cword(6'h34),.cwset(set_ctrl),
    .d(data),.wren(write_count),.rden(1'b0),.gate(1'b1),.out(obs));
task tick(input enable_timer); begin
    te=enable_timer; @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""]
    expected = []
    for period in reloads:
        bench.append(f"""
    te=0; en=1; set_ctrl=1; write_count=0; @(negedge clk);
    set_ctrl=0; write_count=1; data=8'd{period}; @(negedge clk);
    data=0; @(negedge clk);
    write_count=0; @(negedge clk);
    tick(1'b1);
""")
        count = period
        expected.append(1)
        for _ in range(period * (4+n)):
            for _ in range(rng.randrange(3+n)):
                bench.append("tick(1'b0);\n")
                expected.append(int(count != 1))
            bench.append("tick(1'b1);\n")
            count = count-1 if count > 1 else period
            expected.append(int(count != 1))
        bench.append("te=1; repeat (2) @(negedge clk); te=0;\n")
    return 'pit8253_counterunit', ['out'], ''.join(bench)+TAIL, expected


def spi(n):
    rng = Random((7541, 10169, 16787)[n])
    outgoing, incoming, polarity, phase, write_extra, read_extra = (
        (8, 4, 0, 0, 2, 4), (11, 5, 1, 1, 4, 2), (15, 7, 1, 0, 2, 6)
    )[n]
    words = (5, 10, 18)[n]
    bench = [HEADER, f"""
localparam DW={outgoing}, RW={incoming};
reg rstn=0, start=0, operation=1;
reg [DW-1:0] tx=0;
reg [1:0] slave=0;
wire [RW-1:0] data;
wire done,sclk;
wire [1:0] ss;
wire [RW+3:0] obs={{done,ss,sclk,data}};
quick_spi #(.INCOMING_DATA_WIDTH(RW),.OUTGOING_DATA_WIDTH(DW),
    .CPOL({polarity}),.CPHA({phase}),.NUMBER_OF_SLAVES(2),
    .EXTRA_WRITE_SCLK_TOGGLES({write_extra}),.EXTRA_READ_SCLK_TOGGLES({read_extra})) dut(
    .clk(clk),.reset_n(rstn),.enable(1'b1),.start_transaction(start),.slave(slave),
    .operation(operation),.end_of_transaction(done),.incoming_data(data),.outgoing_data(tx),
    .mosi(),.miso(1'b1),.sclk(sclk),.ss_n(ss));
task tick(input r,input s,input op,input sel,input [DW-1:0] bits); begin
    rstn=r; start=s; operation=op; slave={{1'b0,sel}}; tx=bits;
    @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""]
    expected = []

    def step(rstn, start, op, slave, data, selects, clock, received, done=0):
        bench.append(f"tick({rstn},{start},{op},{slave},{outgoing}'h{data:x});\n")
        expected.append((done << (incoming+3)) | (selects << (incoming+1)) |
                        (clock << incoming) | received)

    remembered = 0
    for index in range(words):
        op = index % 2
        slave = rng.randrange(2)
        word = rng.getrandbits(outgoing)
        if index in (0, words//2):
            step(0, 0, 1-op, slave, 0, 3, polarity, 0)
            remembered = 0
        for _ in range(2+rng.randrange(3)):
            step(1, 0, op, slave, word, 3, polarity, remembered)
        step(1, 1, op, slave, word, 3, polarity, remembered)
        selects = 3 ^ (1 << slave)
        step(1, 0, op, slave, word, selects, polarity, remembered)
        toggles = 2*outgoing + (write_extra if op else read_extra+2*incoming)
        for toggle in range(1, toggles+1):
            step(1, 0, op, slave, word, selects, polarity ^ (toggle % 2), remembered)
        remembered = 0 if op else (1 << incoming)-1
        step(1, 0, op, slave, word, 3, polarity, remembered, done=1)
        for _ in range(2*incoming+read_extra+2):
            step(1, 0, op, slave, word, 3, polarity, remembered)
    return 'quick_spi', ['end_of_transaction','ss_n','sclk','incoming_data'], ''.join(bench)+TAIL, expected


DESIGNS = (dram, timer, spi)


def cohort():
    require(sha256(SELECTION.encode()).hexdigest() == SEAL, 'selection drift')
    inventory = {}
    for line in SELECTION.splitlines():
        if not re.match(r'^[a-f0-9]{16} ', line):
            continue
        uid, repo, parent, fix, *paths = line.split()
        require(uid not in inventory and len(parent) == len(fix) == 40, 'invalid pin')
        inventory[uid] = dict(repo=repo, parent=parent, fix=fix, paths=paths, kind='natural')
    require(len(inventory) == len(DESIGNS) == len(SPECS), 'missing cohort member')
    owners = [case['repo'].split('/')[0].casefold() for case in inventory.values()]
    require(len(owners) == len(set(owners)) and all('n' <= owner[0] <= 'z' for owner in owners),
            'duplicate project owner or owner outside stratum')
    return inventory


def generate(repos, out):
    inventory = cohort()
    out.mkdir(mode=0o700, parents=True)
    for (uid, entry), build, spec in zip(inventory.items(), DESIGNS, SPECS, strict=True):
        def obj(*args):
            return subprocess.check_output(['git','--no-replace-objects','-c','protocol.allow=never',
                                            '-C',str(repos / entry['repo']),*args])

        require(obj('rev-parse', entry['fix']+'^1').decode().strip() == entry['parent'],
                'wrong first parent')
        root = out / uid
        names = [Path(path).name for path in entry['paths']]
        require(len(set(names)) == len(names), 'source basename collision')
        for location, rev in [('public', 'parent'), ('private/rtl', 'fix')]:
            folder = root / location
            folder.mkdir(mode=0o700, parents=True)
            for source, name in zip(entry['paths'], names, strict=True):
                rev_path = entry[rev]+':'+source
                content = obj('cat-file','blob',rev_path)
                (folder / name).write_bytes(content)
                blob_id = obj('rev-parse', rev_path)
                computed = _git_blob_id((folder / name).read_bytes())
                require(computed == blob_id.decode().strip(), 'copied blob identity')
        (root / 'spec.md').write_text(spec+'\n')
        for n, side in enumerate(SPLITS):
            top, outputs, bench, expected = build(n)
            target = root / side
            target.mkdir(mode=0o700, exist_ok=True)
            (target / 'bench.sv').write_text(bench)
            save(target / 'case.json', dict(files=[x for x in names if x.endswith(('.v','.sv'))],
                 headers=[x for x in names if x.endswith(('.vh','.svh'))], top=top,
                 observe=outputs[0], outputs=outputs, expected=expected))
    save(out / 'ids.json', list(inventory))
    (out / 'export').mkdir()
    save(out / 'export/projects.json', inventory)


def _git_blob_id(content):
    from hashlib import sha1
    return sha1(f'blob {len(content)}\0'.encode() + content, usedforsecurity=False).hexdigest()


def timer_compatibility(content):
    """Spell a non-ANSI output declaration and its continuous drive separately."""
    old = b'output [15:0] value = counter_q;'
    new = b'output [15:0] value;\n\tassign value = counter_q;'
    require(content.count(old) == 1, 'historical port spelling drift')
    return content.replace(old, new, 1)


def preflight(out, compatible_timer_only=False):
    report = {}
    ids = [TIMER_UID] if compatible_timer_only else cohort()
    for uid in ids:
        root = out / uid
        rows = {}
        for side in SPLITS:
            for rev in ('original', 'fixed'):
                with TemporaryDirectory() as td:
                    tmp = Path(td) / 'packet'
                    shutil.copytree(root / 'public', tmp)
                    for name in ('case.json', 'bench.sv'):
                        shutil.copyfile(root / side / name, tmp / name)
                    case = read(tmp / 'case.json')
                    if rev == 'fixed':
                        for name in sources(case):
                            shutil.copyfile(root / 'private/rtl' / name, tmp / name)
                    label = side+'_'+rev
                    compatibility = {}
                    if compatible_timer_only:
                        path = tmp / '8253.v'
                        raw = path.read_bytes()
                        adapted = timer_compatibility(raw)
                        path.write_bytes(adapted)
                        compatibility = dict(raw_sha256=sha256(raw).hexdigest(),
                                             normalized_sha256=sha256(adapted).hexdigest())
                    try:
                        observed, width = measure(tmp)
                        mismatches = sum(a != b for a, b in zip(observed, case['expected'], strict=True))
                        rows[label] = dict(points=len(observed), errors=mismatches, width=width,
                                           tree=identity(tmp), sha256=sha256(encoded(observed)).hexdigest())
                        if (mismatches > 0) != (rev == 'original'):
                            rows[label]['failure'] = 'failed differential control'
                    except Exception as error:
                        diagnostic = getattr(error, 'stderr', b'')
                        detail = diagnostic.decode(errors='replace').strip() if diagnostic else str(error)
                        rows[label] = dict(failure=f'{type(error).__name__}: {detail[-600:]}')
                    if compatibility:
                        rows[label]['compatibility'] = compatibility
                    print(uid, label, rows[label].get('points'), rows[label].get('errors'), flush=True)
            old, fixed = rows[side+'_original'], rows[side+'_fixed']
            if old.get('width') != fixed.get('width'):
                fixed['failure'] = 'observation width differs from original'
        report[uid] = rows
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repos', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('checks', type=Path)
    parser.add_argument('--preflight-only', action='store_true')
    parser.add_argument('--timer-compatibility', action='store_true',
                        help='isolated diagnostic only; preserves original installed RTL')
    args = parser.parse_args()
    if args.timer_compatibility and not args.preflight_only:
        parser.error('--timer-compatibility requires --preflight-only')
    if not args.preflight_only:
        generate(args.repos, args.out)
    controls = preflight(args.out, compatible_timer_only=args.timer_compatibility)
    save(args.checks, controls)
    if any('failure' in row for rows in controls.values() for row in rows.values()):
        parser.exit(1, 'differential preflight failed\n')
