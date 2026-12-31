"""Build blinded historical RTL fixtures from sealed public Git object IDs."""
from argparse import ArgumentParser
from hashlib import sha1, sha256
import json
from pathlib import Path
from random import Random
import subprocess

from tools.v14r2.isolation import save
from tools.v110.preflight import qualify
from tools.v110.replica.observer import record
from tools.v161.fresh import HEADER, OBS, TAIL
from tools.v112.fixtures.common import read_selection, repository, verify_data

HERE = Path(__file__).resolve().parent
SPLITS = ('public', 'private', 'stress')
SEEDS = (13267, 25243, 52259)
MASK = (1 << 32) - 1


def timer(index):
    period = (19, 29, 37)[index]
    rng = Random(SEEDS[index])
    lines = [HEADER, f'''
reg rst=1, we=0;
reg [15:0] address=0;
reg [31:0] data=0;
wire [31:0] spo;
wire [31:0] obs=spo;
timer #(.CLOCK_FREQ({1000000 * period}), .TIMER_RATE(1000000)) dut(
  .clk(clk), .rst(rst), .a(address), .d(data), .we(we), .spo(spo));
task tick(input r, input w, input [15:0] a, input [31:0] d); begin
   rst=r; we=w; address=a; data=d;
   @(negedge clk); {OBS}
end endtask
initial begin
   repeat (2) @(negedge clk);
''']
    count = 0
    clock = 0
    limits = {0x4000: MASK, 0x4004: MASK}
    expected = []

    def reverse(value):
        return int.from_bytes(value.to_bytes(4, 'big'), 'little')

    def tick(reset=0, address=0xBFF8, value=None):
        nonlocal count, clock, limits
        lines.append(f"tick({reset},{int(value is not None)},16'h{address:04x},32'h{reverse(value or 0):08x});\n")
        if reset:
            clock = count = 0
            limits = dict.fromkeys(limits, MASK)
        else:
            clock += 1
            count = (count + int(clock % period == 0)) & ((1 << 64) - 1)
            if value is not None:
                if address == 0xBFF8:
                    count = ((count >> 32) << 32) | value
                elif address == 0xBFFC:
                    count = (value << 32) | (count & MASK)
                elif address in limits:
                    limits[address] = value
        registers = {0xBFF8: count & MASK, 0xBFFC: count >> 32, **limits}
        expected.append(reverse(registers.get(address, 0)))

    for trial in range((2, 3, 4)[index]):
        tick(reset=1)
        tick(address=0xBFFC, value=rng.randrange(0x100, 0x10000))
        tick(address=0xBFF8, value=MASK - 1)
        for cycle in range(period * 3 + rng.randrange(7)):
            address = rng.choice((0xBFF8, 0xBFF8, 0xBFFC, 0x4000, 0x4004, 0))
            value = rng.getrandbits(32) if address in limits and rng.randrange(4) == 0 else None
            tick(address=address, value=value)
        tick(address=0xBFF8)
        tick(address=0xBFFC)
    return 'timer', ['spo'], ''.join(lines) + TAIL, expected


def irq(index):
    rng = Random(SEEDS[index])
    lines = [HEADER, f'''
reg reset_n=0, err=0;
reg [2:0] enable=0;
reg [5:0] rxq=0, txq=0;
reg [1:0] level=0;
reg [3:0] clear=0;
wire irq;
wire [3:0] identification;
wire [4:0] obs={{irq,identification}};
uart_interrupt dut(.clk_i(clk),.rstn_i(reset_n),.IER_i(enable),.error_i(err),
 .rx_elements_i(rxq),.tx_elements_i(txq),.trigger_level_i(level),.clr_int_i(clear),
 .interrupt_o(irq),.IIR_o(identification));
task tick(input r, input [2:0] en, input e, input [5:0] rx, input [5:0] tx,
          input [1:0] lev, input [3:0] c); begin
  reset_n=r; enable=en; err=e; rxq=rx; txq=tx; level=lev; clear=c;
  @(negedge clk); {OBS}
end endtask
initial begin
  repeat (2) @(negedge clk);
''']
    state = 0
    expected = []

    def tick(reset_n=1, en=0, error=0, rx=0, tx=0, level=0, clear=0):
        nonlocal state
        lines.append(f'tick({reset_n},{en},{error},{rx},{tx},{level},{clear});\n')
        if not reset_n:
            state = 0
        elif clear:
            state &= ~clear
        elif en & 4 and error:
            state = 12
        elif en & 1 and rx == (1, 4, 8, 14)[level]:
            state = 8
        elif en & 2 and not tx:
            state = 4
        expected.append((int(bool(state & 12)) << 4) | state)

    for i in range((23, 49, 95)[index]):
        if i % 11 == 0:
            tick(reset_n=0)
            tick(en=7, error=1, rx=1)
            tick(clear=4)
            tick(clear=8)
            tick(en=2)
            tick(clear=4)
        level = rng.randrange(4)
        rx = (1, 4, 8, 14)[level] + rng.choice((-1, 0, 0, 1))
        tick(en=rng.randrange(8), error=rng.randrange(2), rx=rx, tx=rng.randrange(4),
             level=level, clear=rng.choice((0, 0, 0, 4, 8, 12)))
    return 'uart_interrupt', ['interrupt_o','IIR_o'], ''.join(lines) + TAIL, expected


def network(index):
    rng = Random(SEEDS[index])
    lines = [HEADER, f'''
reg reset_n=0;
reg [7:0] ui=0, uio=0;
wire [7:0] pixels;
wire [7:0] obs=pixels;
tt_um_rejunity_snn #(.INPUTS(8), .NEURONS_0(8), .NEURONS_1(16), .NEURONS_2(8)) dut(
 .ui_in(ui), .uo_out(pixels), .uio_in(uio), .ena(1'b1), .clk(clk), .rst_n(reset_n));
task tick(input r, input [1:0] control, input [7:0] data); begin
   reset_n=r; uio={{6'b0,control}}; ui=data;
   @(negedge clk); {OBS}
end endtask
initial begin
   repeat (2) @(negedge clk);
''']
    sizes = (8, 16, 8)
    fanin = (8, 8, 16)
    thresholds = (3, 7, 9)
    offsets = (0, 64, 192)
    weight_count = 320
    expected = []
    weights = [1] * weight_count
    membranes = [[0]*size for size in sizes]
    incoming = [0, 0, 0]

    def propagate():
        updated = [[], [], []]
        spikes = [0, 0, 0]
        for layer, (start, size, inputs, threshold) in enumerate(zip(offsets, sizes, fanin, thresholds)):
            for neuron in range(size):
                begin = start + neuron * inputs
                potential = membranes[layer][neuron] + sum(
                    weights[begin + source] for source in range(inputs) if incoming[layer] >> source & 1)
                total = max(-2 * inputs, min(2 * inputs - 1, potential))
                if total >= threshold:
                    spikes[layer] |= 1 << neuron
                    total -= threshold
                updated[layer].append(total)
        return spikes, updated

    def tick(reset_n, control, value=0):
        nonlocal weights, membranes, incoming
        lines.append(f"tick({reset_n},{control},8'h{value:02x});\n")
        before, updated = propagate()
        if not reset_n:
            weights = [1] * weight_count
            membranes = [[0] * size for size in sizes]
            incoming = [0, 0, 0]
        else:
            incoming[1:] = before[:2]
            if control == 2:
                membranes = updated
            elif control == 1:
                weights = weights[8:] + [1 if value >> bit & 1 else -1 for bit in range(8)]
            else:
                incoming[0] = value
        expected.append(propagate()[0][2])

    for trial in range((2, 3, 4)[index]):
        tick(0, 0)
        for byte in range(40):
            # Keep positive fan-in in the first two layers. Alternate the last
            # layer by destination, with seeded perturbations at distinct inputs.
            if byte < 24:
                data = 255
            else:
                data = 255 if (byte // 2 + trial) % 2 else 0
                if byte % 2 == 0:
                    data ^= 1 << rng.randrange(8)
            tick(1, 1, data)
        tick(1, 0, 255)
        for cycle in range(20 + trial * 3):
            if cycle and cycle % 9 == 0:
                tick(1, 0, 255 ^ (1 << rng.randrange(8)))
            tick(1, 2, rng.randrange(256))
    return 'tt_um_rejunity_snn', ['uo_out'], ''.join(lines) + TAIL, expected


def divider(index):
    rng = Random(SEEDS[index])
    half_period = (3, 6, 11)[index]
    lines = [HEADER, f'''
reg reset_n=0;
wire clock_out, enable;
wire [1:0] obs={{clock_out,enable}};
FreqDivider #(.FREQUENCY_IN({2*half_period*1000000}), .FREQUENCY_OUT(1000000)) dut(
  .Reset(reset_n), .Clk(clk), .ClkOutput(clock_out), .ClkEnableOutput(enable));
task tick(input r); begin
  reset_n=r;
  @(negedge clk); {OBS}
end endtask
initial begin
  repeat(2) @(negedge clk);
''']
    expected = []
    cycles = 0
    for trial in range((6, 9, 12)[index]):
        for step in range(half_period * 5 + rng.randrange(1, half_period * 4)):
            reset_n = step > 0 and (step <= half_period * 4 or rng.randrange(17) != 0)
            lines.append(f'tick({int(reset_n)});\n')
            cycles = cycles + 1 if reset_n else 0
            clock = (cycles // half_period) % 2
            enable = cycles > 0 and cycles % (2 * half_period) == 0
            expected.append((clock << 1) | int(enable))
    return 'FreqDivider', ['ClkOutput','ClkEnableOutput'], ''.join(lines) + TAIL, expected


def pwm(index):
    rng = Random(SEEDS[index])
    lines = [HEADER, f'''
reg en=0;
reg [5:0] duty=0;
wire out;
wire obs=out;
pwm dut(.clk(clk),.en(en),.value_input(duty),.out(out));
task tick(input update, input [5:0] value); begin
  en=update; duty=value;
  @(negedge clk); {OBS}
end endtask
initial begin
  repeat(2) @(negedge clk);
''']
    expected = []
    clock = 2
    held = 0

    def tick(update, value):
        nonlocal clock, held
        lines.append(f'tick({int(update)},{value});\n')
        clock += 1
        if update:
            held = value
        expected.append(int(clock % 64 < held))

    tick(False, rng.randrange(64))
    for trial in range((3, 5, 7)[index]):
        tick(True, (1, 63, 32)[trial] if trial < 3 else rng.randrange(1, 64))
        for _ in range(rng.randrange(69, 91)):
            tick(False, rng.randrange(64))
    return 'pwm', ['out'], ''.join(lines) + TAIL, expected


SPECS = {
    'divider': '''With synchronous active-low reset, both divider outputs start low.
The square-wave output toggles every half-period. The enable output pulses
for one system clock at the end of each full divided-clock period. Verify
regular operation, isolated reset assertions, and restart from a full period.
The simulation uses exact integer input/output frequency ratios.''',
    'pwm': '''The PWM counter free-runs modulo 64. Duty starts at zero and captures
its new six-bit value only on an enabled input clock. The binary output is
high when the current counter value is strictly below the retained duty.
Observe startup and full wraps with several retained duty settings.''',
    'network': '''The three-layer integrate-and-fire accelerator accepts weights
as bytes in increasing layer and neuron order, least-significant bit first
within each byte. Each layer consumes its own weight region. With execution
low, control bit zero selects a weight upload or the eight-bit source vector.
Execution enables updating each neuron, which integrates the currently active
signed contributions (+1 or -1 according to the weight), saturates its signed
register, and subtracts the layer threshold when firing. Layer thresholds are
3, 7, and 9. The later layers consume the preceding layer's clocked firing
vectors. Observe all eight final-layer spike pins after each input-bus edge.''',
    'timer': '''The timer divides the clock by CLOCK_FREQ/TIMER_RATE and increments a
64-bit time register once every full divider period. A synchronous active-high
reset clears the time and restarts the divider. The bus uses byte-reversed
32-bit words. Addresses BFF8 and BFFC access the low and high time halves.
A write replaces its addressed half, and simultaneous timer increments still
apply to any half untouched by that write. Observe clocked elapsed time,
64-bit carry across low-word wrap, independent comparison-register readback
at 4000 and 4004, and zero returned from unimplemented addresses.''',
    'irq': '''The UART's interrupt identification nibble starts at zero on active-low
reset. On each clock, a clear mask clears selected previously latched causes
and prevents a new cause being selected on that edge. Otherwise the first
eligible event in priority order is parity error (12), RX occupancy reaching
the selected threshold (8), or empty TX (4). Each requires its enable bit.
With no event, the previous cause stays latched. The RX thresholds are
1, 4, 8 and 14 characters. Interrupt is asserted exactly when bit 2 or bit 3
of that latched nibble is set.''',
}
BUILDERS = {'timer': timer, 'irq': irq, 'network': network, 'divider': divider, 'pwm': pwm}


def digest(content):
    return sha256(content).hexdigest()


def git(repo, *args):
    return subprocess.check_output(['git','--no-replace-objects','-c','protocol.allow=never',
        '-C',str(repo),*args])


def checked_blob(repo, rev, path):
    spec = f'{rev}:{path}'
    content = git(repo, 'cat-file', 'blob', spec)
    object_id = git(repo, 'rev-parse', spec).decode().strip()
    actual = sha1(f'blob {len(content)}\0'.encode() + content, usedforsecurity=False).hexdigest()
    if object_id != actual:
        raise ValueError('Git object checksum mismatch')
    return content, {'blob': actual, 'sha256': digest(content)}


def generate(out, roots):
    out.mkdir(mode=0o700)
    (out/'licenses').mkdir()
    (out/'export').mkdir()
    blobs = {}
    projects = {}
    for case in read_selection('b'):
        uid = case['id']
        entry = {key: case[key] for key in ('repo','kind','fix','parent','paths')}
        projects[uid] = entry
        repo = repository(HERE, roots, entry['repo'])
        if git(repo, 'rev-parse', entry['fix']+'^1').decode().strip() != entry['parent']:
            raise ValueError('Incorrect parent revision')
        ancestry = git(repo, 'rev-list', '--first-parent', case['tip'])
        if entry['fix'].encode() not in ancestry.splitlines():
            raise ValueError('Fix absent from first-parent history')
        root = out/uid
        blobs[uid] = {'tip': case['tip'], 'first_parent': entry['parent']}
        for folder, rev in (('public','parent'), ('private/rtl','fix')):
            target = root/folder
            target.mkdir(mode=0o700, parents=True)
            blobs[uid][rev] = {}
            for path in entry['paths']:
                content, receipt = checked_blob(repo, entry[rev], path)
                (target/Path(path).name).write_bytes(content)
                blobs[uid][rev][path] = receipt
        content, receipt = checked_blob(repo, case.get('license_rev',entry['fix']), case['license'])
        (out/'licenses'/f'{uid}.txt').write_bytes(content)
        blobs[uid]['license'] = {'file': case['license'], 'spdx': case['spdx'], **receipt}
        (root/'spec.md').write_text(SPECS[case['bench']]+'\n')
        names = [Path(path).name for path in entry['paths']]
        for index, split in enumerate(SPLITS):
            top, outputs, bench, expected = BUILDERS[case['bench']](index)
            target = root/split
            target.mkdir(mode=0o700, exist_ok=True)
            (target/'bench.sv').write_text(bench)
            headers = [name for name in names if name.endswith(('.vh','.svh'))]
            save(target/'case.json', dict(files=[name for name in names if name not in headers],
                 headers=headers, top=top, observe=outputs[0], outputs=outputs, expected=expected))
    save(out/'ids.json', list(projects))
    save(out/'export'/'projects.json', projects)
    save(out/'export'/'blobs.json', blobs)


def preflight(out, report_path):
    report = {}
    for case in read_selection('b'):
        uid = case['id']
        try:
            row = qualify(out/uid, observer=record, strict_replay=False)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            stderr = getattr(exc, 'stderr', None)
            detail = stderr.decode(errors='replace') if isinstance(stderr, bytes) else str(stderr or exc)
            row = {'profile': 'blocked', 'error': type(exc).__name__, 'detail': detail[-1000:]}
        row['seeds'] = dict(zip(SPLITS, SEEDS, strict=True))
        report[uid] = row
        print(uid, row['profile'], flush=True)
    report_path.write_text(json.dumps(report, indent=2)+'\n')
    return report


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('generate','qualify'))
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--repos', type=Path, action='append')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if args.action == 'generate':
        generate(args.out, args.repos)
    verify_data(args.out, 'b')
    if args.action == 'qualify':
        if args.report is None:
            parser.error('--report is required for qualification')
        report = preflight(args.out, args.report)
        if any(row['profile'] == 'blocked' for row in report.values()):
            parser.exit(1, 'One or more frozen fixtures were blocked.\n')
