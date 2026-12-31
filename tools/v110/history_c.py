"""Independent V1.10 historical RTL replication using frozen Git revisions."""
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


SELECTION = """V1.10 history C. Three independent public RTL modules using one source clock.
Selection uses upstream default-branch first-parent history, behavioral relevance and feasible whole-module readout.
Excluded all earlier published projects and owners. No solver access or simulation outcomes informed this lock.
All pinned candidates and failures remain in the data and evaluation denominator.
c2493cab7d9e89ea jotego/jt5205 70052a3f6b2d5c1086866afe963329343180d52c 13f39f656663a6e2d33bd9bb1953d71980f69a3e hdl/jt5205_timing.v
ea7dccbb075cde43 gdevic/A-Z80 07de80b7cbd101a6504cdc690193e374ff1c54c1 c6839bc93ed56be8abcf6341b766f309b75a2da5 cpu/control/memory_ifc.v
05904e0a7f759e5d beaglewire/BeagleWire c533b5a8ff49b6881e6407b30672d3f364659ebf c28e8ad88043b367bc51cf21d3c927028232a936 components/uart-tx.v
"""
SEAL = '0f58a43b943aa6e40c2ce50ae0729dc4b8f338c939debd614eb494857a889bce'
SPLITS = ('public', 'private', 'stress')
SPECS = (
    """A synchronous divider accepts one count per clock with input cen asserted.
Hold the current division phase when cen is low and suppress all its strobes. The four
select values set periods of 96, 64, 48 and 2 enabled clocks. On the halfway enabled edge
assert cenb_lo and cen_mid. On the period boundary assert cen_lo and cen_mid. These
strobes reflect the phase of that edge with no additional clock of delay. Reset clears
the phase and strobes. The test stabilizes select during reset before each run.""",
    """The bus timing controller accepts normal I/O cycles from ctl_iorw. With timing
enabled, register a request through two rising edges. The resulting I/O select is asserted
through two following falling-edge timing stages. The wait-sampling window is the first
of those falling-edge stages. latch_wait must indicate that window for ordinary I/O reads
and writes, including when the timing pipeline is briefly held. Synchronous timing enable
low freezes all ordinary I/O stages. Active-low reset clears them. Check
{latch_wait,nIORQ_out,nRD_out,nWR_out} on both edges after the reset-startup
fetch phase. Memory and interrupt requests from the harness remain idle.""",
    """The UART transmitter accepts a request asserted from idle, then waits for wr_en
to deassert before starting its transmission. Capture the input word on the baud edge that
starts the low start bit. Changes to data earlier do not select the transmitted word;
later changes cannot alter it. Follow with the requested number of LSB-first data bits,
optional parity and the configured number of stop bits. Each symbol lasts clk_div clocks.
bits_per_word is the index of the last bit. With parity enabled, control bit 1 selects
even parity and 0 odd parity. Busy rises with the request and falls after the last complete
stop bit. Check {busy,tx} after each rising edge. Active-high synchronous reset returns idle.""",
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


def divider(n, control=False):
    plan = ((3, 2, 0), (1, 0, 3, 2), (2, 1, 3, 0, 2))[n]
    rng = Random((8315, 19289, 37963)[n])
    bench = HEADER + f"""
reg rst=1,enable=0;
reg [1:0] sel=0;
wire whole,halfway,any_step;
wire [2:0] obs={{whole,halfway,any_step}};
jt5205_timing dut(.clk(clk),.rst(rst),.cen(enable),.sel(sel),
 .cen_lo(whole),.cenb_lo(halfway),.cen_mid(any_step));
task tick(input r,input en,input [1:0] s);
 begin
  rst=r; enable=en; sel=s; @(negedge clk); {OBS}
 end
endtask
initial begin @(negedge clk);
"""
    expected = []
    for mode in plan:
        period = (96, 64, 48, 2)[mode]
        phase = 0
        for j in range(period * 3 + (n+1) * 9):
            reset = j < 3 or j == period + 5
            enabled = not control and (j < period + 2 or rng.randrange(5) != 0)
            bench += f"tick({int(reset)},{int(enabled)},2'd{mode});\n"
            if reset:
                phase = 0
            elif enabled:
                phase = (phase + 1) % period
            whole, halfway = not reset and enabled and phase == 0, not reset and enabled and phase == period // 2
            expected.append((int(whole) << 2) | (int(halfway) << 1) | int(whole or halfway))
    return 'jt5205_timing', ['cen_lo', 'cenb_lo', 'cen_mid'], bench + TAIL, expected


def io_window(n, control=False):
    trials, seed = ((11, 5519), (22, 19763), (39, 55787))[n]
    rng = Random(seed)
    wait_bit = "1'b0" if control else 'wait_window'
    bench = HEADER + f"""
reg rst_n=0,enable=0,request=0,is_read=0,is_write=0;
wire wait_window,select_n,rd_n,wr_n;
wire [3:0] obs={{{wait_bit},select_n,rd_n,wr_n}};
memory_ifc dut(.clk(clk),.nM1_int(1'b1),.ctl_mRead(1'b0),.ctl_mWrite(1'b0),
 .in_intr(1'b0),.nreset(rst_n),.fIORead(is_read),.fIOWrite(is_write),.setM1(1'b0),
 .ctl_iorw(request),.timings_en(enable),.iorq_Tw(1'b0),.nhold_clk_wait(1'b1),
 .nIORQ_out(select_n),.nRD_out(rd_n),.nWR_out(wr_n),.latch_wait(wait_window));
task tick(input r,input en,input req,input rd,input wr,input check_now);
 begin
  rst_n=r; enable=en; request=req; is_read=rd; is_write=wr;
  @(posedge clk); #1; if (check_now) begin {OBS} end
  @(negedge clk); #1; if (check_now) begin {OBS} end
 end
endtask
initial begin @(negedge clk); #1;
"""
    expected = []
    incoming = selected = waiting = tail = False
    startup = 0
    for trial in range(trials):
        direction = trial % 2
        hold = rng.randrange(5 + n)
        span = 8 + hold + rng.randrange(n + 2)
        for j in range(span):
            reset = trial == 0 and j < 2 or trial % 7 == 6 and j == 0
            enable = j < 5 or not (5 <= j < 5 + hold)
            request = j == 3 or (j == 4 and trial % 3 == 1)
            observe_now = reset or startup == 0
            if reset:
                incoming = selected = waiting = tail = False
                startup = 2
            elif enable:
                startup = max(0, startup - 1)
                incoming, selected = request, incoming
            bench += (f"tick({int(not reset)},{int(enable)},{int(request)},"
                      f"{int(not direction)},{direction},{int(observe_now)});\n")
            for half in range(2):
                if half and not reset and enable:
                    waiting, tail = selected, waiting
                if not observe_now:
                    continue
                active = selected or waiting or tail
                expected.append((int(waiting and not control) << 3) | (int(not active) << 2)
                                | (int(not (active and not direction)) << 1)
                                | int(not (active and direction)))
    return 'memory_ifc', ['latch_wait', 'nIORQ_out', 'nRD_out', 'nWR_out'], bench + TAIL, expected


def uart(n, control=False):
    trials, seed = ((7, 13523), (11, 64279), (15, 79999))[n]
    rng = Random(seed)
    bench = HEADER + f"""
reg rst=1,req=0,par=0,even=0,two=0;
reg [4:0] word_last=7;
reg [15:0] d=0,div=4;
wire busy,tx;
wire [1:0] obs={{busy,tx}};
uart_tx dut(.clk(clk),.rst(rst),.wr_en(req),.data_in(d),.clk_div(div),
 .bits_per_word(word_last),.parity_en(par),.parity_evan_odd(even),.two_stop_bit(two),
 .tx(tx),.busy(busy));
task tick(input reset_now,input request,input [15:0] word,input [15:0] divisor,
          input [4:0] payload_last,input add_parity,input even_parity,input double_stop);
 begin
  rst=reset_now; req=request; d=word; div=divisor; word_last=payload_last;
  par=add_parity; even=even_parity; two=double_stop;
  @(negedge clk); {OBS}
 end
endtask
initial begin @(negedge clk);
"""
    expected = []
    for trial in range(trials):
        divisor = 4 + trial % (n + 2)
        bits = 5 + (trial + n) % 4
        parity = trial % 3 != 0
        even = trial % 2 == 0
        stops = 1 + ((trial + n) % 3 == 1)
        request_at = 2 + rng.randrange(divisor)
        release_at = request_at + rng.randrange(1, divisor + 1)
        start_at = next(edge for edge in range(divisor + 1, release_at + divisor + 2, divisor)
                        if edge > release_at)
        # Preserve at least one changing input edge between request release and the baud edge.
        if start_at == release_at + 1:
            release_at -= 1
            request_at = min(request_at, release_at - 1)
        value = rng.getrandbits(bits)
        old_word = value ^ ((1 << bits) - 1)
        symbols = [0, *((value >> j) & 1 for j in range(bits))]
        if parity:
            symbols.append((value.bit_count() % 2) ^ int(not even))
        symbols.extend([1] * stops)
        done = start_at + len(symbols) * divisor
        for edge in range(-1, done + 3):
            request = request_at <= edge < release_at
            noise = rng.getrandbits(16)
            word = value if control or edge == start_at else (old_word if edge <= release_at else noise)
            bench += (f"tick({int(edge < 0)},{int(request)},16'h{word:04x},{divisor},{bits-1},"
                      f"{int(parity)},{int(even)},{int(stops == 2)});\n")
            bit = symbols[(edge - start_at) // divisor] if start_at <= edge < done else 1
            expected.append((int(request_at <= edge < done) << 1) | bit)
    return 'uart_tx', ['busy', 'tx'], bench + TAIL, expected


BUILDERS = (divider, io_window, uart)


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


def check_split(root, row, build, n, side, *, control=False):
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
        observed, width = measure(folder)
        errors = [i for i, (actual, expected) in enumerate(zip(observed, case['expected'], strict=True))
                  if actual != expected]
        return dict(checked=len(observed), failures=len(errors), width=width,
                    first_failure=errors[0] if errors else None, tree=identity(folder),
                    outcomes=sha256(encoded(observed)).hexdigest(), bench=digest(folder / 'bench.sv'))


def check_all(out):
    results = {}
    for (key, row), build in zip(cohort().items(), BUILDERS, strict=True):
        root = out / key
        checks, controls = {}, {}
        for n, split in enumerate(SPLITS):
            checks[split], controls[split] = {}, {}
            for side in ('original', 'fixed'):
                for control, group in [(False, checks), (True, controls)]:
                    try:
                        group[split][side] = check_split(root, row, build, n, side, control=control)
                    except (ValueError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                        group[split][side] = {'error': type(error).__name__, 'stderr': (getattr(error, 'stderr', b'') or b'').decode()}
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
    args = parser.parse_args()
    if args.verify:
        results = check_all(args.out)
        save(args.verify, results)
        verify(results)
    else:
        generate(args.repos, args.out)
