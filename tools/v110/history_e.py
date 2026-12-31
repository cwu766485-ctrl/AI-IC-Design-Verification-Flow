"""Independent V1.10 single-edit temporal history using frozen Git revisions."""
import argparse
from hashlib import sha256
from pathlib import Path
from random import Random
import shutil
import subprocess
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import measure, identity
from tools.v161.fresh import HEADER, OBS, TAIL


import re
import sys
from tools.v14r3.engine import parse
from tools.v14r5.packet import BENCH, _WORKER, packet, sandbox, sources

SD_DEBUG = re.compile(r'(?:CRC: [0-9a-fA-FxX]+ [0-9a-fA-FxX]+ [0-9a-fA-FxX]+ [0-9a-fA-FxX]+|(?:Bus Value|SD Data): [0-9a-fA-FxX]+)')


SELECTION = """V1.10 cohort E. Three separate previously unseen public first-parent single-edit temporal faults.
Eligible by source history and independent observability. Preserve all frozen targets and tool blockers.
No solver access or simulation outcomes informed target selection.
69237223a6c59760 icebreaker-fpga/icebreaker-examples 10ad9c45f06e47361d98b38ca256a2cd3fbd77f9 8b471601008a350492410b155a5db50110945962 gamepad/gamepad_mod.v
73dddc7c5d3b34f5 CospanDesign/nysa-verilog defa12c9226dccc98dbc8f5194de7956c9a6d9c8 50f75a78ea1813a6ffdb5988510dbb5f4f44042e verilog/wishbone/slave/wb_sd_host/rtl/phy/sd_sd4_phy.v verilog/wishbone/slave/wb_sd_host/rtl/generic/sd_crc_16.v
205d317e8a3cc9f6 blackmesalabs/sump3 86c54bc40c8e28d31f1d73c2b8668a20ad9ae045 e0e7e539f69dce1d24b3acda8128c0a93aa689d2 sump3_rle_pod.v
"""
SEAL = '2308034024696a343fae5f872441a6f15145e50077c8a7a2791259859e5dffd5'
SPLITS = ('public', 'private', 'stress', 'extra_stress')
SPECS = (
    """Four-lane gamepad polling controller. Generate the divider phase only on rising
edges. The polling state machine consumes the prior divider strobe on a rising edge.
On successive strobes drive the latch high then low. Sample 16 input bits with alternating
serial-clock high and low strobes, shifting each lane independently. Indicate ready once
the final serial-clock low strobe is reached. Synchronous reset clears outputs and
restarts the divider when asserted around a rising edge.""",
    """DDR SD write datapath. A write starts with a zero symbol and requests the first
byte. Transfer count payload bytes with request high until the final byte. Then emit the
full sixteen check bits per lane, two bits per lane per cycle. The end symbol follows all
eight checksum cycles, then one cycle advances to completion and the next asserts finished.
Control runs reset just after the payload, before checksum transmission.""",
    """An RLE capture pod captures input changes and periodic timestamp discontinuity
markers. A stable input needs a marker on either transition of the configured timestamp
high bit, independent of the capture RAM address width. The bench sends Idle and Arm
via the serial interface. It observes the armed output and passively samples each capture
write-enable pulse, without driving internal state. Arm recognition precedes timestamp
counting by the capture pipeline latency.""",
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


def pad(n, control=False):
    divider, rounds = ((3, 2), (5, 2), (7, 3), (9, 3))[n]
    rng = Random((4271, 7507, 13093, 44119)[n])
    bench = HEADER + f"""
reg rst=1;
reg [3:0] data=0;
wire serial_clk,latch,ready;
wire [15:0] a,b,c,d;
wire [66:0] obs={{serial_clk,latch,ready,a,b,c,d}};
gamepads #(.N_DIV({divider})) dut(.clk(clk),.rst(rst),.gp_d0(data[3]),.gp_d1(data[2]),
 .gp_d2(data[1]),.gp_d3(data[0]),.gp1(a),.gp2(b),.gp3(c),.gp4(d),
 .gp_clk(serial_clk),.gp_latch(latch),.gp_data_ready(ready));
task tick(input r,input [3:0] x);
 begin
  rst=r; data=x; @(posedge clk); #1; {OBS}
  rst=0; @(negedge clk); #1;
 end
endtask
initial begin @(negedge clk); #1;
"""
    oracle = []
    counter = divider
    strobe = False
    phase, remaining = 0, 16
    level = latch = ready = 0
    words = [0]*4
    for step in range(rounds*divider*35 + 9):
        reset = int(control or step < 2)
        data = rng.getrandbits(4)
        bench += f"tick({reset},4'h{data:x});\n"
        if reset:
            counter, strobe = divider, False
            phase, level, latch, ready = 0, 0, 0, 0
            words = [0]*4
        else:
            if strobe:
                if phase == 0:
                    latch, phase = 1, 1
                elif phase == 1:
                    latch, ready, words, phase = 0, 0, [0]*4, 2
                elif phase == 2:
                    words = [(w >> 1) | (((data >> (3-k)) & 1) << 15) for k,w in enumerate(words)]
                    level, phase = 1, 3
                else:
                    level = 0
                    remaining -= 1
                    if remaining == 0:
                        ready, remaining, phase = 1, 16, 0
                    else:
                        phase = 2
            strobe = counter < 0
            counter = divider - 1 if strobe else counter - 1
        payload = sum(word << (16*(3-i)) for i,word in enumerate(words))
        oracle.append((level << 66) | (latch << 65) | (ready << 64) | payload)
    return 'gamepads', ['gp_clk','gp_latch','gp_data_ready','gp1','gp2','gp3','gp4'], bench+TAIL, oracle


def sd(n, control=False):
    rng = Random((3191, 5387, 10091, 23327)[n])
    run = (7, 11, 18, 23)[n]
    bench = HEADER + f"""
reg fast=0; initial begin #1; forever #2.5 fast=~fast; end
reg rst=1,go=0,inspect=0;
reg [11:0] count=1;
reg [7:0] data=0;
wire done,request;
wire [7:0] bus_byte;
wire [9:0] obs={{done,request,(inspect ? bus_byte : 8'd0)}};
sd_sd4_phy dut(.clk(clk),.clk_x2(fast),.rst(rst),.i_en(go),.i_write_flag(1'b1),
 .i_data_count(count),.i_data_h2s(data),.i_sd_data(8'hff),.o_finished(done),
 .o_data_stb(request),.o_sd_data(bus_byte));
task tick(input r,input l,input [11:0] len,input [7:0] x,input show);
 begin rst=r; go=l; count=len; data=x; inspect=show; @(negedge clk); {OBS} end
endtask
initial begin @(negedge clk);
"""
    oracle = []
    for _ in range(run):
        length = 2 + rng.randrange(3 + 2*n)
        data = [rng.getrandbits(8) for _ in range(length)]
        bench += f"tick(1,0,{length},0,1);\ntick(0,1,{length},0,1);\n"
        oracle.extend([0, 1<<8])
        for k, byte in enumerate(data):
            bench += f"tick(0,1,{length},8'h{byte:02x},1);\n"
            oracle.append((int(k+1 < length)<<8) | byte)
        if not control:
            for k in range(11):
                bench += f"tick(0,1,{length},8'h{rng.getrandbits(8):02x},0);\n"
                oracle.append((1<<9) if k == 10 else 0)
    return 'sd_sd4_phy', ['o_finished','o_data_stb','o_sd_data'], bench+TAIL, oracle


def capture(n, control=False):
    depth, timestamp, rounds = ((3, 5, 2), (4, 6, 2), (4, 7, 3), (5, 7, 4))[n]
    if control:
        depth = timestamp
    rng = Random((709, 9011, 11597, 24229)[n])
    bench = HEADER + f"""
reg mosi=0;
reg [7:0] event_word=0;
wire armed,miso;
wire [1:0] obs={{armed,dut.rle_wr_en}};
sump3_rle_pod #(.rle_ram_depth_len({1<<depth}),.rle_ram_depth_bits({depth}),
 .rle_ram_width({timestamp+10}),.rle_timestamp_bits({timestamp}),.rle_data_bits(8),
 .view_rom_size(32),.view_rom_txt(32'd0)) dut(
 .clk_cap(clk),.events(event_word),.pod_mosi(mosi),.pod_miso(miso),
 .pod_user_stat(32'd0),.pod_is_armed(armed));
task serial4(input [3:0] code);
 integer k;
 begin for(k=3;k>=0;k=k-1) begin mosi=code[k]; @(negedge clk); end mosi=0; end
endtask
initial begin @(negedge clk);
"""
    oracle = []
    period = 1<<(timestamp-1)
    for _ in range(rounds):
        bench += f"serial4(4'h8); repeat(20) @(negedge clk); event_word=8'h{rng.getrandbits(8):02x};\n"
        bench += "repeat(7) @(negedge clk); serial4(4'ha); while (armed !== 1'b1) @(negedge clk);\n"
        bench += f"repeat({3*period + 7}) begin @(negedge clk); {OBS} end\n"
        for k in range(1, 3*period + 8):
            oracle.append(2 | int(k > 3 and (k-3)%period == 0))
    return 'sump3_rle_pod', ['pod_is_armed','pod_miso'], bench+TAIL, oracle


BUILDERS = (pad, sd, capture)


def supplemental_sd(folder, raw):
    seal = packet(folder)
    case = read(folder / 'case.json')
    base = Path(shutil.which('iverilog')).resolve().parent.parent
    require(Path(shutil.which('vvp')).resolve().parent == base / 'bin', 'Icarus paths differ')
    mounts = {'/input/' + n: folder / n for n in [*sources(case), BENCH]}
    if not base.is_relative_to('/usr'):
        require(base != Path('/') and (base / 'lib/ivl').is_dir(), 'dedicated Icarus prefix required')
        for name in ('bin/iverilog', 'bin/vvp', 'lib/ivl'):
            mounts[str(base / name)] = base / name
    files = ['/input/' + n for n in [*case['files'], BENCH]]
    command = sandbox(mounts) + [
        '--symlink', 'usr/bin', '/bin', '--chdir', '/tmp',
        '--setenv', 'PATH', str(base / 'bin') + ':/usr/bin', '--', sys.executable,
        '-I', '-B', '-c', _WORKER, *files,
    ]
    result = subprocess.run(command, check=False, stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=30, env={'PATH': '/usr/bin', 'LANG': 'C.UTF-8'})
    raw.write_bytes(result.stdout)
    raw.with_suffix('.stderr').write_bytes(result.stderr)
    result.check_returncode()
    require(packet(folder) == seal, 'input drift')
    transcript = result.stdout.decode()
    expected = case['expected']
    try:
        return parse(transcript, len(expected))
    except ValueError as error:
        raw.with_suffix('.preflight').write_text(str(error) + '\n')
        filtered = '\n'.join(line for line in transcript.splitlines() if not SD_DEBUG.fullmatch(line.strip()))
        require(filtered.splitlines() != transcript.splitlines(), 'unexpected transcript')
        return parse(filtered, len(expected))


def git_objects(repos, row, *args):
    return subprocess.check_output(['git', '--no-replace-objects', '-c', 'protocol.allow=never',
                                    '-C', str(repos / row['repo']), *args])


def case_data(paths, top, outputs, expected):
    return dict(files=[Path(path).name for path in paths], headers=[], top=top,
                observe=outputs[0], outputs=outputs, expected=expected)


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


def check_split(root, row, build, n, side, *, control=False, runner=measure):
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
            for name in case['files']:
                shutil.copyfile(root / 'private' / 'rtl' / name, folder / name)
        observed, width = runner(folder)
        errors = [i for i, (actual, expected) in enumerate(zip(observed, case['expected'], strict=True))
                  if actual != expected]
        return dict(checked=len(observed), failures=len(errors), width=width,
                    first_failure=errors[0] if errors else None, tree=identity(folder),
                    outcomes=sha256(encoded(observed)).hexdigest(), bench=digest(folder / 'bench.sv'))


def check_all(out, raw_dir=None):
    results = {}
    for (key, row), build in zip(cohort().items(), BUILDERS, strict=True):
        root = out / key
        checks, controls = {}, {}
        for n, split in enumerate(SPLITS):
            checks[split], controls[split] = {}, {}
            for side in ('original', 'fixed'):
                for control, group in [(False, checks), (True, controls)]:
                    try:
                        runner = measure
                        if build is sd and raw_dir is not None:
                            raw = raw_dir / f'{key}_{split}_{side}_{int(control)}.stdout'
                            runner = lambda folder: supplemental_sd(folder, raw)
                        group[split][side] = check_split(root, row, build, n, side, control=control, runner=runner)
                    except (ValueError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                        group[split][side] = {'error': str(error), 'stderr': (getattr(error, 'stderr', b'') or b'').decode()}
        results[key] = dict(checks=checks, controls=controls)
    return results


def verify(results):
    for key, summary in results.items():
        for split in SPLITS:
            check, control = summary['checks'][split], summary['controls'][split]
            require(check['original'].get('failures', 0) > 0 and check['fixed'].get('failures') == 0,
                    f'non-discriminating bench {key} {split}')
            require(control['original'].get('failures') == control['fixed'].get('failures') == 0,
                    f'control failed {key} {split}')
            require(check['original']['width'] == check['fixed']['width']
                    == control['original']['width'] == control['fixed']['width'],
                    f'inconsistent width {key} {split}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repos', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--verify', type=Path)
    parser.add_argument('--raw-dir', type=Path)
    args = parser.parse_args()
    if args.verify:
        results = check_all(args.out, args.raw_dir)
        save(args.verify, results)
        verify(results)
    else:
        generate(args.repos, args.out)
