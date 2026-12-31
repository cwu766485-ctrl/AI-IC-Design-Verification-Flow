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

SELECTION = """V1.10 并行历史队列 B。四个公开 RTL 项目，维护者账号首字母 N–Z。
根据公开提交的功能修复、第一父提交、模块接口及可独立验证的行为预先选择。
冻结时未运行仿真、未访问求解器。保留所有预检失败。
1bd2f3dd5c4e2da7 no2fpga/no2usb 97caf1fe84f5655b61044c89096ee5a8ac36b236 46f81a0ad19176bc90a479d771ce47be27e7be5e rtl/usb_tx_ll.v rtl/usb_defs.vh
cc5c7363a24da013 Sipeed/TangPrimer-20K-example 65e5888af4574d582d0cbc4d2f9b0c807b133551 e5da52fb619b105ac2287f32b95a705197448f4c RGB_lcd/800x480_5inch_lcd/src/vga_timing.v
618ab2100fbd35dd TimRudy/uart-verilog cee44e1a9f6454df2497a830235709fd76ef766b 453e51c2eae7aa82e6eaacc436e734d5b44ba34f Uart8Receiver.v UartStates.vh
8dcbd5be5c3c2321 ryomuk/TangNanoDCJ11MEM 6524f350bfe4c334a76bb9d204215fc99892aca3 c3d734b86df1db1f6c148492a0a22b58b9d04aff TangNanoDCJ11MEM_project/src/sdtape.v
"""
SEAL = '25a489c166e3c8063e23244d416100d2a4eb7ae42a54dfdebb2695c7d2ca5e31'
SPLITS = ('public', 'private', 'stress')
SPECS = [
    """USB full-speed low-level transmit path, with one symbol every four clocks.
Start a packet while idle. An initial J symbol precedes the first driven data symbol.
Encode bits LSB first as supplied by the upstream producer. A zero toggles the data
line state and a one holds it. After every six consecutive ones, emit one additional
zero symbol before continuing with input bits or emitting the end of packet. The
insertion does not acknowledge or consume an input. Acknowledge each consumed data
bit for one clock. The end of packet is two SE0 symbols and a J before release.
Compare the output enable, input acknowledgment, and driven line pair each cycle.
Mask the line pair when the transmitter is idle.""",
    """Raster sync generator with independently configured horizontal and vertical polarities.
Each line has front porch, sync, back porch and active pixels. Vertical timing counts lines
in the same order, advancing on the horizontal sync leading edge. Both sync outputs start
at zero on reset. From their first pulse onward each stays at its own configured level for
the entire sync interval and its opposite level outside the pulse. Display enable is high
only where horizontal and vertical active intervals overlap. Observe {hs,vs,de} per clock.
Use small legal raster dimensions and exercise reset both at startup and between frames.""",
    """A UART receiver accepts eight data bits LSB first with a low start and high stop,
at 16 input sample clocks per nominal bit. Idle input is high. After a valid frame,
done indicates valid output data for one bit time. The next start can arrive before,
at, or after the prior done interval ends, after a valid stop. Receive both bytes
in order without a framing error. The bench sends independent pairs with slightly
varied stop lengths and observes the number of done edges, the two received bytes,
and whether an error occurred. Drive enable low between pairs.""",
    """SPI initialization sequencer for SD and SDHC media. Drive a card peer through
MISO after each MOSI command. Start with CMD0 and CMD8. An echoed CMD8 check pattern
identifies the newer protocol, otherwise use the legacy protocol. CMD55 precedes
each ACMD41 attempt. In every ACMD41, the HCS argument bit is set for the newer
protocol and clear for the legacy protocol. After readiness use CMD58 to obtain
OCR on newer high-capacity cards, or CMD16 with 512 bytes on legacy cards.
Capture each 48-bit command at the SPI pins, then check the ready indication.
Exercise varied response delays and repeat both card types after reset.""",
]


def usb(n):
    rng = Random((7841, 39103, 60293)[n])
    lengths = (4, 9, 15)
    packets = [
        [0] + [1] * 6,
        [1] * 6 + [0],
        [0, 1, 1, 0, 1],
    ]
    for count in range(lengths[n]):
        packets.append([rng.randrange(2) for _ in range(2 + rng.randrange(9))] +
                       [0] + [1] * (5 + count % 3) + [0] * (count % 2))
    bench = [HEADER, f"""
reg rst=1, start=0, bit_in=0, last=0;
wire dp,dn,en,ack;
wire [3:0] obs={{en,ack,en ? {{dp,dn}} : 2'b00}};
usb_tx_ll dut(.phy_tx_dp(dp),.phy_tx_dn(dn),.phy_tx_en(en),
    .ll_start(start),.ll_bit(bit_in),.ll_last(last),.ll_ack(ack),.clk(clk),.rst(rst));
task tick(input r,input s,input b,input l); begin
    rst=r; start=s; bit_in=b; last=l; @(negedge clk); {OBS}
end endtask
initial begin repeat (3) @(negedge clk);
"""]
    expected = []

    def emit(rst=0, start=0, bit=0, last=0, outcome=0):
        bench.append(f'tick({rst},{start},{bit},{last});\n')
        expected.append(outcome)

    for packet_number, bits in enumerate(packets):
        if packet_number in (0, len(packets) // 2):
            emit(rst=1)
            emit(rst=1)
        emit()
        emit(start=1, bit=bits[0])
        emit(bit=bits[0], outcome=10)
        symbols = []
        consecutive_ones = 0
        for bit in bits:
            symbols.append((bit, True))
            consecutive_ones = consecutive_ones + 1 if bit else 0
            if consecutive_ones == 6:
                symbols.append((0, False))
                consecutive_ones = 0

        level, accepted = 2, 0
        for bit, consume in symbols:
            if bit == 0:
                level ^= 3
            emit(bit=bits[accepted] if accepted < len(bits) else 0,
                 last=int(accepted == len(bits) - 1), outcome=8 | (int(consume) << 2) | level)
            accepted += int(consume)
            for _ in range(3):
                emit(bit=bits[accepted] if accepted < len(bits) else 0,
                     last=int(accepted == len(bits) - 1), outcome=8 | level)
        for _ in range(8):
            emit(outcome=8)
        emit(outcome=10)
        for _ in range(3 + rng.randrange(4)):
            emit()

    return 'usb_tx_ll', ['phy_tx_en','ll_ack','phy_tx_dp','phy_tx_dn'], ''.join(bench) + TAIL, expected



def display(n):
    ha, hf, hs, hb, va, vf, vs, vb = (
        (5, 2, 2, 2, 3, 1, 2, 1), (7, 3, 2, 1, 4, 2, 1, 2), (9, 2, 3, 4, 5, 3, 2, 1)
    )[n]
    hp, vp = (n % 2), (1 - n % 2)
    htotal, vtotal = ha + hf + hs + hb, va + vf + vs + vb
    bench = [HEADER, f"""
reg rst=1;
wire hs,vs,de;
wire [9:0] x,y;
wire [2:0] obs={{hs,vs,de}};
vga_timing #(.H_ACTIVE({ha}),.H_FP({hf}),.H_SYNC({hs}),.H_BP({hb}),
    .V_ACTIVE({va}),.V_FP({vf}),.V_SYNC({vs}),.V_BP({vb}),
    .HS_POL(1'b{hp}),.VS_POL(1'b{vp})) dut(
    .clk(clk),.rst(rst),.hs(hs),.vs(vs),.de(de),.active_x(x),.active_y(y));
task tick(input r); begin rst=r; @(negedge clk); {OBS} end endtask
integer j;
initial begin @(negedge clk);
"""]
    expected = []
    for frame_count, interruption in [(1, 3 * hf), (n+2, 0)]:
        bench.append("tick(1'b1);\n")
        expected.append(0)
        clocks = frame_count * htotal * vtotal + interruption
        bench.append(f"for (j=0; j<{clocks}; j=j+1) tick(1'b0);\n")
        for elapsed in range(1, clocks+1):
            col = elapsed % htotal
            passed_lines = (elapsed + htotal - hf) // htotal
            row = passed_lines % vtotal
            h_sync = (hp if hf <= col < hf+hs else 1-hp) if elapsed >= hf else 0
            v_sync = (vp if vf <= row < vf+vs else 1-vp) if passed_lines >= vf else 0
            video = row >= vf+vs+vb and col >= hf+hs+hb
            expected.append(h_sync << 2 | v_sync << 1 | video)
    return 'vga_timing', ['hs','vs','de'], ''.join(bench)+TAIL, expected



def uart(n):
    rng = Random((491, 24989, 97217)[n])
    pairs = [(0x96, 0x69), (0x19, 0x81), (0xff, 0)] + [
        (rng.getrandbits(8), rng.getrandbits(8)) for _ in range((2, 6, 12)[n])]
    bench = [HEADER, f"""
reg en=0, serial_in=1;
wire busy,done,err;
wire [7:0] data;
reg old_done=0, fault=0;
reg [3:0] words=0;
reg [7:0] first=0,second=0;
wire [20:0] obs={{fault,words,first,second}};
Uart8Receiver dut(.clk(clk),.en(en),.in(serial_in),
    .busy(busy),.done(done),.err(err),.out(data));
always @(negedge clk) begin
    if (!en) begin
        old_done <= 0; fault <= 0; words <= 0; first <= 0; second <= 0;
    end else begin
        old_done <= done;
        if (err === 1'b1) fault <= 1;
        if (done === 1'b1 && old_done === 1'b0) begin
            if (words == 0) first <= data;
            if (words == 1) second <= data;
            words <= words + 1;
        end
    end
end
task data_bits(input [7:0] payload); integer k; begin
    serial_in=0; repeat (16) @(negedge clk);
    for (k=0;k<8;k=k+1) begin
        serial_in=payload[k]; repeat (16) @(negedge clk);
    end
    serial_in=1;
end endtask
task pair(input [7:0] a,input [7:0] b,input integer gap);
    integer ticks;
    begin
        en=0; serial_in=1; repeat (21) @(negedge clk);
        en=1; repeat (9) @(negedge clk);
        data_bits(a);
        ticks=0;
        while (done !== 1'b1 && ticks < 32) begin @(negedge clk); ticks=ticks+1; end
        repeat (gap) @(negedge clk);
        data_bits(b);
        repeat (38) @(negedge clk); #1; {OBS}
        @(negedge clk);
    end
endtask
initial begin @(negedge clk);
"""]
    expected = []
    for j, (a, b) in enumerate(pairs):
        # Rising-edge serial sampling consumes the falling edge after two input flops.
        gap = 13 if j < 3 else (11, 12, 13, 14, 17)[rng.randrange(5)]
        bench.append(f'pair(8\'h{a:02x},8\'h{b:02x},{gap});\n')
        expected.append((2 << 16) | (a << 8) | b)
    return 'Uart8Receiver', ['done','out','err'], ''.join(bench)+TAIL, expected


def sd_card(n):
    rng = Random((1193, 5297, 37423)[n])
    divider = (8, 10, 12)[n]
    bench = [HEADER, f"""
reg rstn=0,miso=1;
wire mosi,cs_n,sclk,ready;
reg [48:0] obs=0;
sdtape #(.SYS_FRQ({1000*divider}),.MEM_FRQ(1000)) dut(
    .i_clk(clk),.i_reset_n(rstn),.i_sd_miso(miso),.o_sd_mosi(mosi),
    .o_sd_cs_n(cs_n),.o_sd_clk(sclk),.o_tape_punch_ready(ready),
    .i_tape_read(1'b0),.i_tape_punch(1'b0),.i_tape_clear_done(1'b0),
    .i_tape_punch_data(8'b0),.i_tape_flush(1'b0));
task capture;
    integer k;
    reg [47:0] command;
    begin
        @(posedge sclk);
        while (cs_n !== 1'b0 || mosi !== 1'b0) @(posedge sclk);
        command=0;
        for (k=1;k<48;k=k+1) begin
            @(posedge sclk);
            command={{command[46:0],mosi}};
        end
        obs={{1'b0,command}};
        {OBS}
    end
endtask
task respond(input integer bit_count,input [39:0] value,input integer gap);
    integer k;
    begin
        repeat (gap) @(negedge sclk);
        for (k=bit_count-1;k>=0;k=k-1) begin
            @(negedge sclk); miso=value[k];
        end
        @(negedge sclk); miso=1;
    end
endtask
initial begin @(negedge clk);
"""]
    expected = []
    cards = [True, False, True] if n == 1 else [False, True, False]
    if n == 2:
        cards += [True, True, False]

    def command(number, argument, crc, response, width=8):
        expected.append(((0x40 | number) << 40) | (argument << 8) | crc)
        bench.append(f"capture(); respond({width},40'h{response:010x},{rng.randrange(4)});\n")

    for j, high_capacity in enumerate(cards):
        bench.append("rstn=0; miso=1; repeat (8) @(negedge clk); rstn=1;\n")
        command(0, 0, 0x95, 1)
        command(8, 0x1aa, 0x87, 0x01000001aa if high_capacity else 0x05ffffffff, 40)
        for attempt in range(2 + ((j+n) % 3)):
            command(55, 0, 1, 1)
            last = attempt == 1 + ((j+n) % 3)
            command(41, (1 << 30) if high_capacity else 0, 1, 0 if last else 1)
        if high_capacity:
            command(58, 0, 1, 0x0040000000, 40)
        else:
            command(16, 512, 1, 0)
        bench.append(f"repeat ({divider*3}) @(negedge clk); obs={{ready,48'b0}}; {OBS}\n")
        expected.append(1 << 48)
    return 'sdtape', ['o_sd_mosi','o_sd_cs_n','o_sd_clk','o_tape_punch_ready'], ''.join(bench)+TAIL, expected


DESIGNS = [usb, display, uart, sd_card]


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
                        rows[label] = dict(failure=f'{type(error).__name__}: {error}')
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
