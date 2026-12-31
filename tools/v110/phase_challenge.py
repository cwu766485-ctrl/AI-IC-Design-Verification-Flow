"""Frozen positive control for removing exactly one useful output register stage."""
import argparse
from collections import deque
from dataclasses import dataclass
from hashlib import sha1, sha256
from pathlib import Path
from random import Random
import re
import shutil
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import identity, measure
from tools.v16 import precheck
from tools.v161.fresh import HEADER, OBS, TAIL

ROOT = Path(__file__).resolve().parent
SPLITS = ('public', 'private', 'stress')
SEEDS = (24773, 90103, 365201)
CLASS = 'remove-one-output-register-stage'


@dataclass(frozen=True)
class Case:
    file: str
    license: str
    top: str
    output: str
    domain: str
    changes: tuple
    spec: str


def pwm(n):
    rng = Random(SEEDS[n])
    bench = [HEADER, f"""
reg nrst=0, en=0;
reg [31:0] period=0, duty=0;
wire obs;
pwm_core dut(.rst_n(nrst),.clk(clk),.en(en),.period(period),.pulse_width(duty),.pwm(obs));
task tick(input r,e,input [31:0] p,d); begin
  nrst=r; en=e; period=p; duty=d; @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""]
    counter, expected = 0, []
    for _ in range(3+n*2):
        period = rng.randrange(4+n, 12+3*n)
        duty = rng.randrange(1, period)
        for r,e in [(0,0),(1,0),*([(1,1)]*(period+1)*(2+n))]:
            expected.append(int(r and e and counter<duty))
            counter = 0 if not r or not e or counter==period else counter+1
            bench.append(f'tick({r},{e},{period},{duty});\n')
    return ''.join(bench)+TAIL, expected


def sync(n):
    rng = Random(SEEDS[n]+31)
    width, stages = ((5,3),(9,4),(12,6))[n]
    bench = [HEADER, f"""
reg reset=1;
reg [{width-1}:0] data=0;
wire [{width-1}:0] obs;
synchronizer #(.Width({width}),.Stages({stages}),.Init(1),.InitValue(0))
    dut(.clk(clk),.reset(reset),.in(data),.out(obs));
task tick(input r,input [{width-1}:0] d); begin
    reset=r; data=d; @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""]
    previous = deque([0]*stages, maxlen=stages)
    expected = []
    for i in range((77,149,319)[n]):
        reset = i % (23+n*9) < 2
        value = rng.randrange(1<<width)
        if reset:
            previous = deque([0]*stages, maxlen=stages)
        else:
            previous.append(value)
        expected.append(previous[0])
        bench.append(f"tick({int(reset)},{width}'d{value});\n")
    return ''.join(bench)+TAIL, expected


def fir(n):
    rng = Random(SEEDS[n]+73)
    co = [rng.randint(-32768,32767) for _ in range(16)]
    pins = ','.join(f".coeff{i}(16'h{c&65535:04x})" for i,c in enumerate(co))
    bench = [HEADER, f"""
reg reset=1;
reg [255:0] samples=0;
wire [35:0] obs;
fir16_mac_core dut(.clk(clk),.reset(reset),.samples_flat(samples),{pins},.y_out(obs));
task tick(input r,input [255:0] data); begin
    reset=r; samples=data; @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""]
    expected, previous = [], 0
    for i in range((61,113,227)[n]):
        reset = i % (23+9*n) == 0
        vec = [rng.randint(-32768,32767) for _ in co]
        packed = sum((sample&65535)<<(16*k) for k,sample in enumerate(vec))
        expected.append(0 if reset else previous&((1<<36)-1))
        previous = 0 if reset else sum(a*b for a,b in zip(vec,co,strict=True))
        bench.append(f"tick({int(reset)},256'h{packed:064x});\n")
    return ''.join(bench)+TAIL, expected


def spi(n):
    rng = Random(SEEDS[n]+139)
    width, polarity = ((5,0),(8,1),(11,0))[n]
    bench = [HEADER, f"""
reg reset=1, en=0, go=0, miso=0;
reg [{width-1}:0] tx=0;
wire obs;
SPI_Master #(.DATA_W({width})) dut(.clk_i(clk),.rst_i(reset),.ena_i(en),.start_i(go),
    .tx_i(tx),.rx_o(),.busy_o(),.irq_o(),.ack_i(1'b1),.cpol_i(1'b{polarity}),
    .dord_i(1'b{n%2}),.cpha_i(1'b{n%2}),.sclk_o(obs),.miso_i(miso),.mosi_en_o(),.mosi_o());
task tick(input r,e,s,m,input [{width-1}:0] data); begin
    reset=r; en=e; go=s; miso=m; tx=data;
    @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
"""]
    expected = []

    def tick(r,e,s,edge_count):
        expected.append(polarity ^ (edge_count&1))
        bench.append(f"tick({r},{e},{s},{rng.randrange(2)},{width}'d{rng.randrange(1<<width)});\n")

    for transaction in range(5+n*3):
        if transaction in (0,2):
            tick(1,0,0,0)
            tick(1,0,0,0)
        tick(0,1,1,0)
        for half_edge in range(1,2*width+1):
            tick(0,1,0,half_edge)
        tick(0,1,0,0)
        for _ in range(1+rng.randrange(4)):
            tick(0,0,0,0)
    return ''.join(bench)+TAIL, expected


CASES = (
    (Case('pwm_core.v','inline','pwm_core','pwm','pulse-width modulation', (
        ('output reg pwm','output wire pwm',1),
        ("""always @ (posedge clk)
begin
    if (en == 1'b0 || rst_n == 1'b0)
        pwm <= 1'b0;
    else
        pwm <= (counter < pulse_width) ? 1'b1 : 1'b0;
end""",
         "assign pwm = (en && rst_n) && (counter < pulse_width);",1),
    ), 'On each rising edge, the output samples whether the pre-edge counter is below the pulse width. '
       'Disabled or reset outputs are zero and the counter is cleared. In active mode the counter wraps after period.'), pwm),
    (Case('synchronizer.v','sync.LICENSE','synchronizer','out','multicycle sampling', (
        ('    reg [Width*Stages-1:0] shiftreg;',
         '    localparam PIPE_STAGES = Stages > 1 ? Stages - 1 : Stages;\n'
         '    reg [Width*PIPE_STAGES-1:0] shiftreg;',1),
        ('{Stages{InitValue[Width-1:0]}}','{PIPE_STAGES{InitValue[Width-1:0]}}',2),
        ('{in, shiftreg[Width*Stages-1:Width]}',
         '((shiftreg >> Width) | ({{((PIPE_STAGES-1)*Width){1\'b0}}, in} << ((PIPE_STAGES-1)*Width)))',1),
    ), 'The parameter Stages sets the number of rising-edge sampling registers. '
       'The output is the oldest value in a queue of that depth. Reset fills the queue with the initial value.'), sync),
    (Case('fir16_mac_core.v','fir.NOTICE','fir16_mac_core','y_out','fixed-point signal processing', (
        ('output reg signed [35:0] y_out;', 'output wire signed [35:0] y_out;',1),
        ('            y_out <= 0;\n','',1),
        ('            // Stage 2: accumulated output\n            y_out <= final_sum;\n','',1),
        ('endmodule','    assign y_out = final_sum;\nendmodule',1),
    ), 'The signed FIR MAC registers sixteen products on one edge and their 36-bit sum on the next edge. '
       'Reset clears both stages. Compare the sum on every cycle after applying independent sample vectors.'), fir),
    (Case('spi_master.v','spi.LICENSE','SPI_Master','sclk_o','serial bus timing', (
        ('reg  sclk_r=0;\n','',1),
        ('     sclk_r <= 0;\n','',1),
        ('             sclk_r <= !sclk_r;\n','',2),
        ('assign sclk_o=sclk_r^cpol_i;',
         'wire sclk_before_output_stage = !rst_i &&\n'
         '    ((state == LEADING_SCLK && ena_i) || (state == TRAILING_SCLK && !ena_i));\n'
         'assign sclk_o=sclk_before_output_stage^cpol_i;',1),
    ), 'During a transfer, each enabled system clock advances one serial half-edge, starting one enabled '
       'edge after acceptance. The serial clock idles at CPOL. Check both edges for each transferred bit.'), spi),
)


def hashes(root):
    return {str(p.relative_to(root)):sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob('*')) if p.is_file()}


def blob(data):
    return sha1(f'blob {len(data)}\0'.encode()+data,usedforsecurity=False).hexdigest()


def mutate(text, case):
    for old,new,count in case.changes:
        require(text.count(old)==count,'mutation anchor drift')
        text=text.replace(old,new)
    return text


def excluded(docs, injection):
    manifests=[docs/'cohorts.json', docs/'selection_c.txt', docs/'pin_d.txt', injection]
    checked={p.name:sha256(p.read_bytes()).hexdigest() for p in manifests}
    text='\n'.join(p.read_text() for p in manifests)
    owners={m.group(1).casefold() for m in re.finditer(r'(?<![\w.-])([\w.-]+)/[\w.-]+',text)}
    return owners, checked


def generate(upstream, out, docs, injection):
    prior, manifests=excluded(docs,injection)
    pins=read(upstream/'pins.json')
    out.mkdir(mode=0o700)
    (out/'export/licenses').mkdir(mode=0o700,parents=True)
    projects={}
    for case, bench in CASES:
        pin=pins[case.file]
        owner=pin['repo'].casefold().split('/')[0]
        require(owner not in prior,'source ownership collision')
        prior.add(owner)
        raw=(upstream/case.file).read_bytes()
        require(blob(raw)==pin['blob'],'upstream blob drift')
        uid=sha256(encoded(['phase-positive-v1',pin['repo'],pin['ref'],pin['path']])).hexdigest()[:16]
        base=out/uid
        (base/'private/rtl').mkdir(parents=True,mode=0o700)
        (base/'public').mkdir(mode=0o700)
        (base/'stress').mkdir(mode=0o700)
        encoding = 'latin-1' if case.file == 'spi_master.v' else 'utf-8'
        result=mutate(raw.decode(encoding),case).encode()
        require(result!=raw,'empty mutation')
        (base/'private/rtl'/case.file).write_bytes(raw)
        (base/'public'/case.file).write_bytes(result)
        (base/'spec.md').write_text(case.spec+'\n')
        if case.license=='inline':
            notice=raw.split(b'`timescale',1)[0]
        else:
            notice=(upstream/case.license).read_bytes()
            license_pin=pins[case.license]
            require(blob(notice)==license_pin['blob'] and license_pin['ref']==pin['ref'],'license drift')
        (out/'export/licenses'/f'{uid}.txt').write_bytes(notice)
        for n,split in enumerate(SPLITS):
            tb,values=bench(n)
            (base/split/'bench.sv').write_text(tb)
            save(base/split/'case.json',dict(files=[case.file],headers=[],top=case.top,
                 observe=case.output,outputs=[case.output],expected=values))
        projects[uid]=dict(kind='injected-positive-control',cohort='separate-phase-positive-control',
            id=uid,repo=pin['repo'],reference=pin['ref'],paths=[pin['path']],blob=pin['blob'],
            mutation=CLASS,domain=case.domain,upstream_encoding=encoding,license=f'licenses/{uid}.txt',
            original_sha256=sha256(raw).hexdigest(),mutant_sha256=sha256(result).hexdigest())
    save(out/'ids.json',list(projects))
    save(out/'export/projects.json',projects)
    return manifests


def qualify(out, freeze, receipts):
    require(hashes(out)==freeze['files'],'frozen input drift')
    receipts.mkdir(mode=0o700)
    result={}
    with TemporaryDirectory(dir=ROOT) as temp:
        copied=Path(temp)/'data'
        shutil.copytree(out,copied)
        precheck.BASE=copied
        for uid in read(out/'ids.json'):
            item=result[uid]=dict(splits={})
            for split in SPLITS:
                for rev in ('mutant','upstream'):
                    label=f'{split}_{rev}'
                    try:
                        with TemporaryDirectory(dir=temp) as td:
                            folder=Path(td)/'packet'
                            shutil.copytree(copied/uid/'public',folder)
                            for f in ('case.json','bench.sv'):
                                shutil.copyfile(copied/uid/split/f,folder/f)
                            case=read(folder/'case.json')
                            if rev=='upstream':
                                for f in case['files']:
                                    shutil.copyfile(copied/uid/'private/rtl'/f,folder/f)
                            observed,width=measure(folder)
                            count=sum(a!=b for a,b in zip(observed,case['expected'],strict=True))
                            item['splits'][label]=dict(width=width,points=len(observed),errors=count,
                                observed=sha256(encoded(observed)).hexdigest(),tree=identity(folder),
                                discriminates=(count==0)==(rev=='upstream'))
                    except Exception as error:
                        item['splits'][label]=dict(discriminates=False,error=type(error).__name__)
            try:
                precheck.check(uid)
                item['v16']='PASS'
                (receipts/uid).mkdir()
                for f in ('precheck.json','selection.json'):
                    shutil.copyfile(copied/uid/f,receipts/uid/f)
            except Exception as error:
                item['v16']='BLOCKED'
                item['precheck_error']=f'{type(error).__name__}: {error}'
    require(hashes(out)==freeze['files'],'frozen input drift after qualification')
    save(receipts/'checks.json',result)
    require(all(i['v16']=='PASS' and all(s['discriminates'] for s in i['splits'].values())
                for i in result.values()),'preselected case failed qualification')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=('freeze','qualify'))
    parser.add_argument('--docs',type=Path)
    parser.add_argument('--injected-projects',type=Path)
    args=parser.parse_args()
    target=ROOT/'data'
    if args.mode=='freeze':
        provenance=generate(ROOT/'upstream',target,args.docs,args.injected_projects)
        save(ROOT/'freeze.json',dict(files=hashes(target),recipe=sha256(Path(__file__).read_bytes()).hexdigest(),
             upstream=hashes(ROOT/'upstream'),exclusions=provenance,kind='injected-positive-control'))
    else:
        seal=read(ROOT/'freeze.json')
        require(seal['recipe']==sha256(Path(__file__).read_bytes()).hexdigest(),'recipe drift')
        qualify(target,seal,ROOT/'checks')
