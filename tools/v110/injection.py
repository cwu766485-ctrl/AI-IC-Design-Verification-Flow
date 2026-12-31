"""Separate preselected challenge, with deliberately injected timing errors in upstream RTL."""
import argparse
from collections import deque
from dataclasses import dataclass
from hashlib import sha1, sha256
from pathlib import Path
from random import Random
import shutil
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import identity, measure, sources
from tools.v16 import precheck
from tools.v161.fresh import HEADER, OBS, TAIL

ROOT = Path(__file__).resolve().parent
SPLITS = ('public', 'private', 'stress')
SEEDS = (75421, 98317, 173611)


@dataclass(frozen=True)
class Design:
    source: str
    license_file: str
    dependencies: tuple
    mutation: str
    changes: tuple
    spec: str


FACTORY = Design(
    'factory.v', 'factory.LICENSE', (), 'delay-counter-output-one-clock',
    (
        ('  reg [7:0] cnt;', '  reg [7:0] cnt;\n  reg [7:0] cnt_pipe;'),
        ('  assign uo_out  = ~rst_n ? ui_in : ui_in[0] ? cnt : uio_in;',
         '  always @(posedge clk or negedge rst_n_i)\n'
         "    if (~rst_n_i) cnt_pipe <= 8'h00;\n"
         '    else cnt_pipe <= cnt;\n\n'
         '  assign uo_out  = ~rst_n ? ui_in : ui_in[0] ? cnt_pipe : uio_in;'),
    ),
    'The factory-test counter clears when reset is asserted and starts counting one clock '
    'after reset release. In counter mode the dedicated outputs show the current 8-bit count. '
    'During reset the dedicated outputs mirror the dedicated inputs. When released with '
    'mode low, the dedicated outputs mirror the bidirectional inputs. Under counter mode, '
    'check increment timing, clearing, and 8-bit rollover.',
)

RAM = Design(
    'RAM_1Port.v', 'RAM_1Port.LICENSE', (), 'delay-read-data-relative-to-valid-one-clock',
    (
        ('  reg [WIDTH-1:0] r_Mem [DEPTH-1:0];',
         '  reg [WIDTH-1:0] r_Mem [DEPTH-1:0];\n  reg [WIDTH-1:0] r_Rd_Pipe;'),
        ('    o_Rd_Data <= r_Mem[i_Addr];',
         '    r_Rd_Pipe <= r_Mem[i_Addr];\n    o_Rd_Data <= r_Rd_Pipe;'),
    ),
    'A single clocked RAM reads the old memory at the selected address while concurrently '
    'committing a write to that same address. The read-data output is registered at each '
    'edge. The data-valid output registers the read enable on the same edge. Prefill all '
    'addresses, then exercise reads, writes, and read-during-write at the shared address.',
)

DEBOUNCE = Design(
    'debounce.v', 'debounce.LICENSE', ('clk_en.v',), 'bypass-registered-press-decision',
    (
        ('    assign press = debounced & ~delayed;',
         '    assign press = ce_sample & (&shift_reg) & ~debounced;'),
    ),
    'The debouncer observes a two-clock synchronized input on every second clock. '
    'The stable output is updated after four equal previous samples, and the press output '
    'is high in the same cycle in which the stable output rises. Short bounces leave the '
    'stable level unchanged. Drive rising and falling stable intervals and reset interruptions.',
)

DESIGNS = (FACTORY, RAM, DEBOUNCE)


def factory(n):
    rng = Random(SEEDS[n])
    bench = [HEADER, f"""
reg [7:0] pin_a=0, pin_b=0;
reg rst_n=0;
wire [7:0] obs;
tt_um_factory_test dut(.clk(clk),.rst_n(rst_n),.ena(1'b1),.ui_in(pin_a),.uio_in(pin_b),
    .uo_out(obs),.uio_out(),.uio_oe());
task tick(input r, input [7:0] a,b); begin
  rst_n=r; pin_a=a; pin_b=b; @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""]
    expected = []
    released = False
    count = 0
    for duration in (45, 92, 280)[n], (23, 41, 59)[n]:
        stimuli = [(False, k % 2) for k in range(3)] + [(True, 0)] * (2+n)
        stimuli += [(True, 1)] * duration + [(True, 0)] * (3+n) + [(True, 1)] * (4+n)
        for active, mode in stimuli:
            a, b = (rng.randrange(128) << 1) | mode, rng.randrange(256)
            count = (count + 1) % 256 if active and released else 0
            expected.append(a if not active else count if mode else b)
            released = active
            bench.append(f"tick({int(active)},8'd{a},8'd{b});\n")
    return 'tt_um_factory_test', ['uo_out'], ''.join(bench)+TAIL, expected


def ram(n):
    rng = Random(SEEDS[n] + 17)
    width, depth = ((5, 8), (9, 16), (13, 32))[n]
    aw = (depth-1).bit_length()
    bench = [HEADER, f"""
reg [{aw-1}:0] address=0;
reg [{width-1}:0] value=0;
reg read_en=0, write_en=0;
wire dv;
wire [{width-1}:0] data;
wire [{width}:0] obs={{dv,data}};
RAM_1Port #(.WIDTH({width}),.DEPTH({depth})) dut(
    .i_Clk(clk),.i_Addr(address),.i_Wr_DV(write_en),.i_Wr_Data(value),
    .i_Rd_En(read_en),.o_Rd_DV(dv),.o_Rd_Data(data));
task tick(input we,re,show, input [{aw-1}:0] a,input [{width-1}:0] d); begin
  write_en=we; read_en=re; address=a; value=d;
  @(negedge clk); if (show) begin {OBS} end
end endtask
initial begin @(negedge clk);
"""]
    mem = [rng.randrange(1<<width) for _ in range(depth)]
    expected = []

    def tick(write, valid, show, address, data):
        bench.append(f"tick({int(write)},{int(valid)},{int(show)},{aw}'d{address},{width}'d{data});\n")
        if show:
            expected.append((int(valid)<<width) | mem[address])
        if write:
            mem[address] = data

    for a, d in enumerate(mem):
        tick(True, False, False, a, d)
    for _ in range(2):
        tick(False, False, False, 0, 0)
    for j in range((56, 107, 199)[n]):
        a = j % depth if j < depth else rng.randrange(depth)
        tick(j % 3 != 0, j % 7 != 0, True, a, rng.randrange(1<<width))
    return 'RAM_1Port', ['o_Rd_DV', 'o_Rd_Data'], ''.join(bench)+TAIL, expected


def debounce(n):
    rng = Random(SEEDS[n]+67)
    bench = [HEADER, f"""
reg rst=1, pin=0;
wire stable,press;
wire [1:0] obs={{stable,press}};
debounce dut(.clk(clk),.rst(rst),.pin(pin),.state(stable),.press(press));
task tick(input r,p); begin rst=r; pin=p; @(negedge clk); {OBS} end endtask
initial begin @(negedge clk);
"""]
    expected = []
    state = 0
    past = []
    samples = deque([0] * 4, maxlen=4)
    for frame in range(n+3):
        seq = [(True, 0)] * (2 + frame % 2)
        for _ in range(n+2):
            for level in (1, 0):
                seq += [(False, rng.randrange(2)) for _ in range(3 + rng.randrange(6))]
                seq += [(False, level)] * (17 + rng.randrange(13))
        for rst, pin in seq:
            bench.append(f'tick({int(rst)},{pin});\n')
            old = state
            if rst:
                past.clear()
                samples = deque([0] * 4, maxlen=4)
                state = 0
            else:
                past.append(pin)
                age = len(past)
                if age >= 3 and age % 2:
                    if len(set(samples)) == 1:
                        state = samples[0]
                    samples.append(past[-3])
            expected.append(state << 1 | int(old == 0 and state == 1))
    return 'debounce', ['state', 'press'], ''.join(bench)+TAIL, expected


def upstream_blob(content):
    return sha1(f'blob {len(content)}\0'.encode() + content, usedforsecurity=False).hexdigest()


def mutate(content, design):
    mutated = content
    for old, new in design.changes:
        require(mutated.count(old) == 1, 'upstream mutation anchor drift')
        mutated = mutated.replace(old, new, 1)
    require(mutated != content, 'no mutation')
    return mutated


def tree_hashes(folder):
    return {str(p.relative_to(folder)): sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob('*')) if p.is_file()
            and p.name not in ('precheck.json', 'selection.json')}


def owners(cohorts):
    def owner(repo):
        return repo.split('/', 1)[0].casefold()
    current = [r['repo'] for r in cohorts['projects'].values()]
    current += list(cohorts['development'].values())
    current += cohorts['ownership']['published_repositories'] + cohorts['ownership']['hwe_repositories']
    return {owner(repo) for repo in current}


def generate(upstream, out, cohorts_path):
    pins = read(upstream/'pins.json')
    prior = owners(read(cohorts_path))
    selected = set()
    projects = {}
    out.mkdir(mode=0o700)
    (out/'export/licenses').mkdir(mode=0o700, parents=True)
    for design, build in zip(DESIGNS, (factory, ram, debounce), strict=True):
        source = pins[design.source]
        owner = source['repo'].split('/', 1)[0].casefold()
        require(owner not in prior and owner not in selected, 'upstream owner overlap')
        selected.add(owner)
        uid = sha256(encoded([source['repo'], source['ref'], design.mutation])).hexdigest()[:16]
        filenames = (design.source, *design.dependencies)
        files = {name: (upstream/name).read_bytes() for name in filenames}
        license_content = (upstream/design.license_file).read_bytes()
        for name, content in [*files.items(), (design.license_file, license_content)]:
            require(pins[name]['ref'] == source['ref'] and pins[name]['repo'] == source['repo']
                    and upstream_blob(content) == pins[name]['blob'], 'upstream Git object drift')
        project = out/uid
        (project/'private/rtl').mkdir(mode=0o700, parents=True)
        (project/'public').mkdir(mode=0o700)
        (project/'stress').mkdir(mode=0o700)
        for name, content in files.items():
            (project/'private/rtl'/name).write_bytes(content)
            mutant = mutate(content.decode(), design).encode() if name == design.source else content
            (project/'public'/name).write_bytes(mutant)
        (out/'export/licenses'/f'{uid}.txt').write_bytes(license_content)
        (project/'spec.md').write_text(design.spec+'\n')
        for n, split in enumerate(SPLITS):
            top, outputs, bench, expected = build(n)
            (project/split/'bench.sv').write_text(bench)
            save(project/split/'case.json', dict(files=list(filenames), headers=[], top=top,
                 observe=outputs[0], outputs=outputs, expected=expected))
        projects[uid] = dict(kind='injected-temporal', cohort='post-freeze-alignment', id=uid,
            repo=source['repo'], reference=source['ref'], upstream_blob=source['blob'],
            paths=[pins[name]['path'] for name in filenames], mutation=design.mutation,
            license=f'licenses/{uid}.txt', source_sha256=sha256(files[design.source]).hexdigest(),
            mutant_sha256=sha256((project/'public'/design.source).read_bytes()).hexdigest(),
            upstream={name:pins[name] for name in filenames})
    save(out/'ids.json', list(projects))
    save(out/'export/projects.json', projects)


def verify(out, frozen):
    require(read(frozen)['files'] == tree_hashes(out), 'challenge data drift')


def qualify(out, frozen, checks_path):
    verify(out, frozen)
    checks = {}
    precheck.BASE = out
    for uid in read(out/'ids.json'):
        item = checks[uid] = dict(splits={})
        for split in SPLITS:
            for revision in ('mutant', 'upstream'):
                label = f'{split}_{revision}'
                with TemporaryDirectory(dir=ROOT) as temp:
                    folder = Path(temp)/'packet'
                    shutil.copytree(out/uid/'public', folder)
                    for name in ('case.json', 'bench.sv'):
                        shutil.copyfile(out/uid/split/name, folder/name)
                    case = read(folder/'case.json')
                    if revision == 'upstream':
                        for name in sources(case):
                            shutil.copyfile(out/uid/'private/rtl'/name, folder/name)
                    try:
                        values, width = measure(folder)
                        errors = sum(a != b for a, b in zip(values, case['expected'], strict=True))
                        item['splits'][label] = dict(points=len(values), width=width, errors=errors,
                            match_control=(errors == 0) == (revision == 'upstream'),
                            tree=identity(folder), observed=sha256(encoded(values)).hexdigest())
                    except Exception as error:
                        item['splits'][label] = dict(match_control=False, error=type(error).__name__)
        try:
            precheck.check(uid)
            item['v16_precheck'] = 'PASS'
        except Exception as error:
            item['v16_precheck'] = 'BLOCKED'
            item['precheck_error'] = f'{type(error).__name__}: {error}'
    verify(out, frozen)
    save(checks_path, checks)
    require(all(d['v16_precheck'] == 'PASS' and all(r['match_control'] for r in d['splits'].values())
                for d in checks.values()), 'one or more frozen cases failed qualification')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('freeze', 'qualify'))
    parser.add_argument('--cohorts', type=Path, required=True)
    args = parser.parse_args()
    out, frozen = ROOT/'data', ROOT/'freeze.json'
    if args.mode == 'freeze':
        generate(ROOT/'upstream', out, args.cohorts)
        save(frozen, dict(kind='post-freeze-injected-temporal', files=tree_hashes(out),
                          recipe=sha256(Path(__file__).read_bytes()).hexdigest(),
                          cohorts_sha256=sha256(args.cohorts.read_bytes()).hexdigest(),
                          pins=sha256((ROOT/'upstream/pins.json').read_bytes()).hexdigest()))
    else:
        qualify(out, frozen, ROOT/'checks.json')
