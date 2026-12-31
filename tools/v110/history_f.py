"""Rebuild evaluator-only historical RTL fixtures from frozen public Git objects."""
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

SELECTION = """V1.10 单点时序迁移复现 F。两个维护者账号 N–Z 的公开项目，按可核实准入选择。
每个目标仅一个功能性时钟更新点发生变化。锁定于第一次仿真前，保留所有提名及预检问题。
f8f409f25c22af2c obijuan/open-fpga-verilog-tutorial 210380ed0445668f9f953d1ee70d44f0a556e8f2 fa018f45b55aff0c5d277e3b6a6e177e3992264f tutorial/T28-ram/uart_tx.v tutorial/T28-ram/baudgen.v tutorial/T28-ram/baudgen.vh
ba084eb382a3f6de RedPitaya/RedPitaya-FPGA 0f79dacd3773cbd08c5d3fcdb11b83ca98b05793 337f4ed0d87263276dac8329fdd715c0c68311ad rtl/red_pitaya_scope.v rtl/red_pitaya_dfilt1.v rtl/axi_wr_fifo.v
"""
SEAL = '59f513544f325a9a9c0b1ac9676bd7ab1edf7f027c158fce3b2becdb857f64d1'
SPLITS = ('public', 'private', 'stress')
SPECS = (
    """UART transmitter accepts an asserted start on a rising edge while ready.
Capture the byte and deassert ready on that same edge. Start the low start bit
three clock edges later, send eight data bits least significant first, and return
to idle high. Each serial bit lasts BAUD input cycles. Ignore data or start
changes while busy. After transmitting the stop period the transmitter becomes
ready again. Observe {ready,tx} after each edge.""",
    """The oscilloscope's system-bus control register at address zero contains
the keep-armed setting in bit 3. Active-low synchronous reset clears this setting.
A decoded control write captures its data bit 3 at the rising ADC clock edge.
Other addresses, reads, and idle cycles preserve it. A read of address zero
returns the stored bit. Exercise direct reads immediately after reset and after
writes. Observe read/write acknowledgment, error, and the control bit on reads of
that address. Distinguish known zero, known one and unknown output."""
)


def uart_start(n):
    rng = Random((997, 8731, 12373)[n])
    divider, frames = ((4, 4), (7, 7), (9, 15))[n]
    bench = [HEADER, f"""
reg rstn=0, start=0;
reg [7:0] data=0;
wire ready,tx;
wire [1:0] obs={{ready,tx}};
uart_tx #(.BAUD({divider})) dut(.clk(clk),.rstn(rstn),.start(start),.data(data),.tx(tx),.ready(ready));
task tick(input r,input s,input [7:0] value); begin
    rstn=r; start=s; data=value; @(negedge clk); {OBS}
end endtask
initial begin repeat (3) @(negedge clk);
"""]
    expected = []
    for i in range(frames):
        if i in (0, frames//2):
            bench.append("tick(0,0,0);\n")
            expected.append(3)
        byte = (0x96, 0, 255)[i] if i < 3 else rng.getrandbits(8)
        symbols = [0] + [(byte >> b) & 1 for b in range(8)] + [1]
        for t in range(3+divider*10):
            value = byte if t == 0 else rng.getrandbits(8)
            start = t == 0 or (t > 1 and t < divider*5 and rng.randrange(6) == 0)
            bench.append(f"tick(1,{int(start)},8'h{value:02x});\n")
            expected.append(1 if t < 3 else symbols[(t-3)//divider])
        gap = 4 + rng.randrange(8)
        bench.append("tick(1,0,0);\n" * gap)
        expected.extend([3] * gap)
    return 'uart_tx', ['ready','tx'], ''.join(bench)+TAIL, expected


def scope_reset(n):
    rng = Random((1907, 15101, 45017)[n])
    data_cycles = (42, 81, 159)[n]
    bench = [HEADER, f"""
reg rstn=0,wr=0,rd=0;
reg [31:0] address=0,value=0;
wire [31:0] response;
wire ack,err;
wire control_read=rstn && rd && address==0;
wire [1:0] value_tag=!control_read ? 2'b00 : (response[3] === 1'b0 ? 2'b01 :
                                          (response[3] === 1'b1 ? 2'b10 : 2'b11));
wire [3:0] obs={{ack,err,value_tag}};
red_pitaya_scope #(.RSZ({5+n})) dut(
    .adc_clk_i(clk),.adc_rstn_i(rstn),.adc_a_i(14'b0),.adc_b_i(14'b0),
    .trig_ext_i(1'b0),.trig_asg_i(1'b0),.axi0_werr_i(1'b0),.axi0_wrdy_i(1'b1),
    .axi1_werr_i(1'b0),.axi1_wrdy_i(1'b1),.sys_addr(address),.sys_wdata(value),
    .sys_sel(4'hf),.sys_wen(wr),.sys_ren(rd),.sys_rdata(response),.sys_err(err),.sys_ack(ack));
task tick(input r,input w,input read_enable,input [31:0] a,input [31:0] d); begin
    rstn=r; wr=w; rd=read_enable; address=a; value=d; @(negedge clk); {OBS}
end endtask
initial begin repeat (3) @(negedge clk);
"""]
    expected = []
    setting = 0

    def step(reset_n, write, read, address, data):
        nonlocal setting
        bench.append(f"tick({reset_n},{write},{read},32'h{address:x},32'h{data:x});\n")
        if not reset_n:
            setting = 0
        elif write and address == 0:
            setting = (data >> 3) & 1
        tag = 1+setting if reset_n and read and address == 0 else 0
        expected.append((int(reset_n and (read or write)) << 3) | tag)

    step(0, 0, 0, 0, 0)
    step(1, 0, 1, 0, 0)
    for j in range(data_cycles):
        op = rng.randrange(5)
        if j % (9+n) == 0:
            step(1, 1, 0, 0, 8)
            step(1, 0, 1, 0, 0)
            step(0, 0, 0, 0, 0)
            step(1, 0, 1, 0, 0)
        elif op == 0:
            step(1, 1, 0, 0, rng.randrange(2) << 3)
        elif op == 1:
            step(1, 1, 0, 0x10, rng.getrandbits(10))
        else:
            step(1, 0, int(op != 4), 0, rng.getrandbits(10))
    return 'red_pitaya_scope', ['sys_ack','sys_err','sys_rdata'], ''.join(bench)+TAIL, expected


DESIGNS = (uart_start, scope_reset)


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


def preflight(out):
    report = {}
    for uid in cohort():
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
    args = parser.parse_args()
    if not args.preflight_only:
        generate(args.repos, args.out)
    controls = preflight(args.out)
    save(args.checks, controls)
    if any('failure' in row for rows in controls.values() for row in rows.values()):
        parser.exit(1, 'differential preflight failed\n')
