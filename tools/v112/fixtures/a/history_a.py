"""Reproduce five frozen public historical RTL revisions and qualify both controls."""
import argparse
from hashlib import sha1, sha256
import json
from pathlib import Path
from random import Random
import subprocess

from tools.v112.fixtures.common import read_selection, repository, verify_data

ROOT = Path(__file__).resolve().parent
SPLITS = ('public', 'private', 'stress')
HEADER = "`timescale 1ns/1ps\nmodule tb; integer i=0; reg clk=0; always #5 clk=~clk;\n"
TIMEOUT = 'initial #2000000 $fatal(1,"testbench timeout");\n'
TAIL = '$finish(0); end\n' + TIMEOUT + 'endmodule\n'
OBS = '$display("OBS %0d %b",i,obs); i=i+1;'

SPECS = {
    'jalr': """An indirect jump (JALR) redirects the next instruction fetch to the
sum of the source register and sign-extended immediate with the least significant
bit cleared. A preceding AUIPC instruction captures its own PC as the source.
The test varies positive and negative offsets, even and odd sums, and memory
latency. It observes the three fetch addresses. The simulation initializes the
unreset shift countdown to its idle value so the original reset sequence can
leave the ALU wait state.""",
    'tag_stage': """The texture front end forms four tag read addresses from a
two-by-two group of texels. With clamping disabled, neighboring texels are at
successive X and Y coordinates. Select their banks by the parity of the top-left
texel group and row. For 8, 16 and 32 bits per texel, the group covers 32, 16 and
8 columns respectively. The read-address register changes only after synchronous
consumers have sampled the previous values. Observe all four addresses both
before nonblocking commits and after the rising edge settles. Drive coordinates
and format continuously, including changes in bank selection.""",
    'video_valid': """Frame reset clears both the emitted valid flag and pending
valid for the delayed output. The first two lines after reset accumulate history.
Beginning on the third line, output validity follows the previous eligible
input-valid sample. If a frame is reset directly after valid data, the next
frame must not emit an old valid sample as its third line starts. Observe the
validity pin only. The line-memory dependency uses a behavioral dual-port RAM
model in the testbench.""",
    'card_caps': """A native SD CMD6 check returns a 64-byte function-status
packet from the link. Its capability fields contain the 50 mA current value,
mandatory default and no-change masks for all six function groups, and group
one's optional high-speed bit as configured at reset. The six result nibbles
report the requested functions, with unsupported selections reported as 15.
The fixture activates the card via CMD55/ACMD41, CMD2, CMD3 and CMD7 before
querying. Sample the registered response payload and transfer length when the
physical interface receives the data request.""",
    'regfile': """The two-port register file has an independently enabled
write clock and read clock. A write updates its addressed word. An enabled read
samples the selected word into the output register on that read edge with no
additional delay. When edges coincide, the read samples the pre-edge word.
Asynchronous resets zero the write array and read output independently, and a
disabled read holds its output. For deterministic digital observations the
test changes controls between edges. The testbench contains functional models
of the upstream generated register and synchronizer dependencies.""",
}


def jalr(seed, split):
    rng = Random(seed)
    base = (0x420, 0x23C0, 0x6A10)[split]
    bench = [HEADER, f"""
localparam [31:0] BASE=32'h{base:08x};
reg reset=0, busy=0;
reg [31:0] jump=0;
wire [31:0] mem_addr;
wire mem_rstrb;
wire [31:0] mem_rdata = mem_addr==BASE ? 32'h00000097 :
                     (mem_addr==BASE+4 ? jump : 32'h00000013);
wire [31:0] obs=mem_addr;
FemtoRV32 #(.RESET_ADDR(BASE)) dut(
    .clk(clk), .mem_addr(mem_addr), .mem_rdata(mem_rdata),
    .mem_rstrb(mem_rstrb), .mem_rbusy(busy), .mem_wbusy(1'b0), .reset(reset));
task fetch(input integer delay_cycles); begin
    @(negedge clk);
    while (mem_rstrb !== 1'b1) @(negedge clk);
    {OBS}
    // The bus accepts the fetch, then holds off instruction retirement.
    busy=1;
    repeat (delay_cycles+1) @(negedge clk);
    busy=0;
end endtask
initial begin
    // An uninitialized, inactive shifter otherwise blocks the reset wait state.
    dut.aluShamt=0;
    repeat (2) @(negedge clk);
"""]
    expected = []
    required = (-1003, -2, -1, 0, 1, 7, 1023)
    for test in range((12, 21, 42)[split]):
        offset = required[test] if test < len(required) else rng.randrange(-1024, 1024)
        jump = ((offset & 4095) << 20) | (1 << 15) | (2 << 7) | 0x67
        latency_first = rng.randrange(1, 4 + split)
        latency_second = rng.randrange(1, 4 + split)
        bench.append(f"""
reset=0; repeat ({2+rng.randrange(4)}) @(negedge clk);
jump=32'h{jump:08x}; reset=1;
fetch({latency_first}); fetch({latency_second}); fetch(0);
""")
        expected.extend((base, base + 4, (base + offset) & ~1))
    return 'FemtoRV32', ['mem_addr'], ''.join(bench) + TAIL, expected


def tag_stage(seed, split):
    rng = Random(seed)
    bench = [HEADER, f"""
reg [10:0] u=0,v=0;
reg [2:0] bpt=5;
wire [4:0] ee_tag_adr_rd,eo_tag_adr_rd,oe_tag_adr_rd,oo_tag_adr_rd;
wire [19:0] obs={{ee_tag_adr_rd,eo_tag_adr_rd,oe_tag_adr_rd,oo_tag_adr_rd}};
de3d_tc_addr_in dut(.de_clk(clk), .bpt_d(bpt), .tfmt_d(5'b0), .pal_mode_d(1'b0),
    .push_uv(1'b1), .ul_u(u), .ul_v(v), .clamp_x(1'b0), .clamp_y(1'b0),
    .bitmask_x(9'h1ff), .bitmask_y(9'h1ff), .current_clip(1'b0),
    .current_mipmap(4'b0), .current_exact(1'b0), .ee_tag_adr_rd(ee_tag_adr_rd),
    .eo_tag_adr_rd(eo_tag_adr_rd), .oe_tag_adr_rd(oe_tag_adr_rd), .oo_tag_adr_rd(oo_tag_adr_rd));
task tick(input [10:0] x,y,input [2:0] format); begin
    u=x; v=y; bpt=format;
    // Inactive region samples after active processes and before NBA commits.
    @(posedge clk); #0; {OBS}
    @(negedge clk); {OBS}
end endtask
initial begin repeat (3) @(negedge clk);
"""]
    expected = []
    previous_coordinates = (0, 0)
    registered = 0

    def tags(x, y, bits):
        group_width = {3: 32, 4: 16, 5: 8}[bits]
        x_parity = x // group_width % 2
        y_parity = y % 2
        address_bits_from_x = bits - 3
        bank_tags = [0] * 4
        for column in range(2):
            for row in range(2):
                texel_x, texel_y = (x + column) % 512, (y + row) % 512
                x_index = texel_x // (2 * group_width) % (1 << address_bits_from_x)
                y_index = texel_y // 2 % (1 << (5 - address_bits_from_x))
                bank = ((column ^ x_parity) << 1) + (row ^ y_parity)
                bank_tags[bank] = (y_index << address_bits_from_x) | x_index
        return sum(tag << (5 * (3 - bank)) for bank, tag in enumerate(bank_tags))

    def step(x, y, bits):
        nonlocal previous_coordinates, registered
        bench.append(f'tick({x},{y},{bits});\n')
        expected.append(registered)
        registered = tags(*previous_coordinates, bits)
        expected.append(registered)
        previous_coordinates = (x, y)

    for x, y, bits in ((0, 2, 5), (0, 4, 5), (0, 6, 5), (31, 7, 3),
                       (32, 8, 4), (127, 511, 5), (511, 511, 5)):
        step(x, y, bits)
    for _ in range((28, 64, 144)[split]):
        step(rng.randrange(512), rng.randrange(512), rng.choice((3, 4, 5)))
    return 'de3d_tc_addr_in', ['ee_tag_adr_rd', 'eo_tag_adr_rd', 'oe_tag_adr_rd', 'oo_tag_adr_rd'], ''.join(bench) + TAIL, expected


LINE_RAM = """
// Model the line RAM boundary without requiring vendor simulation libraries.
module line_ram_dp(input [9:0] WrAddress,RdAddress, input [39:0] Data,
    input WE,RdClock,RdClockEn,Reset,WrClock,WrClockEn, output reg [39:0] Q);
reg [39:0] words [0:1023];
initial begin
    for (integer word=0;word<1024;word=word+1) words[word]=0;
end
always @(posedge WrClock) if (WrClockEn && WE) words[WrAddress] <= Data;
always @(posedge RdClock or posedge Reset)
    if (Reset) Q <= 0; else if (RdClockEn) Q <= words[RdAddress];
endmodule
"""


def video_valid(seed, split):
    rng = Random(seed)
    bench = [HEADER, f"""
reg reset=0,line=0,valid=0;
reg [39:0] data=0;
wire output_valid_o;
wire [1:0] obs=output_valid_o === 1'b0 ? 0 : output_valid_o === 1'b1 ? 1 : 2;
debayer_filter dut(.clk_i(clk),.reset_i(reset),.line_valid_i(line),
    .data_i(data),.data_valid_i(valid),.output_valid_o(output_valid_o));
task tick(input r,l,v,input [39:0] sample); begin
    reset=r; line=l; valid=v; data=sample;
    @(negedge clk); {OBS}
end endtask
initial begin repeat (2) @(negedge clk);
"""]
    expected = []
    active_line = 0
    last_line = False
    pending = 0
    output = 0

    def step(reset, line, data_valid):
        nonlocal active_line, last_line, pending, output
        if reset:
            active_line = pending = output = 0
        elif line and not last_line:
            active_line += 1
        if not reset and active_line >= 3:
            output, pending = pending, data_valid
        last_line = line
        data = rng.getrandbits(40)
        bench.append(f"tick({reset},{line},{data_valid},40'h{data:010x});\n")
        expected.append(output)

    for frame in range((5, 10, 16)[split]):
        for _ in range(1 + rng.randrange(3)):
            step(1, 0, rng.randrange(2))
        for _ in range(1 + rng.randrange(4)):
            step(0, 0, 0)
        line_count = 3 + rng.randrange(2 + split)
        for line_number in range(line_count):
            count = 3 + rng.randrange(8 + split)
            for sample in range(count):
                valid = 0 if line_number == 2 and sample == 0 else rng.randrange(2)
                if line_number + 1 == line_count and sample + 1 == count:
                    valid = 1
                step(0, 1, valid)
            if line_number + 1 < line_count:
                for _ in range(1 + rng.randrange(3)):
                    step(0, 0, 0)
    return 'debayer_filter', ['output_valid_o'], ''.join(bench) + TAIL + LINE_RAM, expected


def card_caps(seed, split):
    rng = Random(seed)
    bench = [HEADER, f"""
reg reset_n=0,hs=0,cmd_act=0,resp_done=0,data_out_done=0;
reg [47:0] cmd=0;
wire phy_resp_act, phy_data_out_act, phy_data_out_src;
wire [9:0] phy_data_out_len;
wire [511:0] phy_data_out_reg;
wire [148:0] obs={{phy_data_out_act,phy_data_out_src,phy_data_out_len,phy_data_out_reg[511:376],phy_data_out_reg[375]}};
sd_link dut(.clk_50(clk), .reset_n(reset_n), .phy_cmd_in(cmd),
    .phy_cmd_in_crc_good(1'b1), .phy_cmd_in_act(cmd_act), .phy_spi_sel(1'b0),
    .phy_data_in_busy(1'b0), .phy_data_in_done(1'b0), .phy_data_in_crc_good(1'b1),
    .phy_resp_act(phy_resp_act), .phy_resp_done(resp_done),
    .phy_data_out_act(phy_data_out_act), .phy_data_out_busy(1'b0), .phy_data_out_done(data_out_done),
    .phy_data_out_src(phy_data_out_src), .phy_data_out_len(phy_data_out_len),
    .phy_data_out_reg(phy_data_out_reg), .block_read_go(1'b0), .block_write_done(1'b0),
    .opt_enable_hs(hs));
task command(input [5:0] op,input [31:0] arg,input integer latency); begin
    cmd={{2'b01,op,arg,8'h01}}; cmd_act=1;
    repeat (7) @(negedge clk); cmd_act=0;
    while (phy_resp_act !== 1'b1) @(negedge clk);
    repeat (latency) @(negedge clk); resp_done=1;
    repeat (7) @(negedge clk); resp_done=0;
    repeat (6) @(negedge clk);
end endtask
initial begin repeat (2) @(negedge clk);
"""]
    expected = []

    for session in range((4, 8, 14)[split]):
        high_speed = (session & 1) if session < 2 else rng.randrange(2)
        bench.append(f"""
hs={high_speed}; reset_n=0; repeat ({12+rng.randrange(4)}) @(negedge clk);
reset_n=1; repeat ({10+rng.randrange(4)}) @(negedge clk);
""")
        for op, arg in ((55, 0), (41, 0x40FF8000), (2, 0), (3, 0), (7, 0x13370000)):
            bench.append(f"command({op},32'h{arg:08x},{1+rng.randrange(3+split)});\n")
        nibbles = [rng.choice((0, 1, 2, 15)) for _ in range(6)]
        argument = sum(choice << (4 * group) for group, choice in enumerate(nibbles))
        bench.append(f"""
command(6,32'h{argument:08x},{1+rng.randrange(3+split)});
while (phy_data_out_act !== 1'b1) @(negedge clk);
{OBS}
data_out_done=1; repeat (8) @(negedge clk);
data_out_done=0; repeat (9) @(negedge clk);
""")
        caps = 50 << 96
        for group in range(6):
            caps |= 0x8001 << (16 * group)
        caps |= high_speed << 1
        status = sum((1 if group == 0 and choice == 1 else 0 if choice in (0, 15) else 15)
                     << (4 * group) for group, choice in enumerate(nibbles))
        expected.append((((3 << 10) | 64) << 137) | (caps << 25) | (status << 1))
    return 'sd_link', ['phy_data_out_reg', 'phy_data_out_len', 'phy_data_out_act'], ''.join(bench) + TAIL, expected


REGISTER_MODELS = """
// Behavioral models of generated upstream register and synchronizer dependencies.
module iob_reg #(parameter DATA_W=1, parameter [DATA_W-1:0] RST_VAL=0)
   (input clk_i,cke_i,arst_i, input [DATA_W-1:0] data_i, output reg [DATA_W-1:0] data_o);
always @(posedge clk_i or posedge arst_i)
    if (arst_i) data_o <= RST_VAL; else if (cke_i) data_o <= data_i;
endmodule
module iob_reg_e #(parameter DATA_W=1, parameter [DATA_W-1:0] RST_VAL=0)
   (input clk_i,cke_i,arst_i,en_i, input [DATA_W-1:0] data_i, output reg [DATA_W-1:0] data_o);
always @(posedge clk_i or posedge arst_i)
    if (arst_i) data_o <= RST_VAL; else if (cke_i && en_i) data_o <= data_i;
endmodule
module iob_sync #(parameter DATA_W=1, parameter [DATA_W-1:0] RST_VAL=0)
   (input clk_i,arst_i, input [DATA_W-1:0] signal_i, output reg [DATA_W-1:0] signal_o);
reg [DATA_W-1:0] intermediate;
always @(posedge clk_i or posedge arst_i)
    if (arst_i) begin intermediate <= RST_VAL; signal_o <= RST_VAL; end
    else begin intermediate <= signal_i; signal_o <= intermediate; end
endmodule
"""


def regfile(seed, split):
    rng = Random(seed)
    width = (9, 13, 17)[split]
    address_width = (2, 3, 4)[split]
    bench = [HEADER, f"""
reg w_clk=0,r_clk=0,w_rst=0,r_rst=0,w_cke=0,r_cke=0;
reg [{address_width-1}:0] w_addr=0,r_addr=0;
reg [{width-1}:0] w_data=0;
wire [{width-1}:0] r_data_o;
wire [{width-1}:0] obs=r_data_o;
iob_regfile_at2p #(.ADDR_W({address_width}),.DATA_W({width})) dut(
    .w_clk_i(w_clk), .w_cke_i(w_cke), .w_arst_i(w_rst), .w_addr_i(w_addr), .w_data_i(w_data),
    .r_clk_i(r_clk), .r_cke_i(r_cke), .r_arst_i(r_rst), .r_addr_i(r_addr), .r_data_o(r_data_o));
task tick(input w_edge,r_edge,w_reset,r_reset,w_enable,r_enable,
    input [{address_width-1}:0] wa,ra,input [{width-1}:0] data); begin
    w_rst=w_reset; r_rst=r_reset; w_cke=w_enable; r_cke=r_enable;
    w_addr=wa; r_addr=ra; w_data=data;
    #2; w_clk=w_edge; r_clk=r_edge;
    #2; {OBS}
    w_clk=0; r_clk=0; #2;
end endtask
initial begin #1;
"""]
    expected = []
    words = [0] * (1 << address_width)
    output = 0

    def step(w_edge=1, r_edge=1, w_reset=0, r_reset=0,
             w_enable=1, r_enable=1, write=0, read=0, data=0):
        nonlocal output
        if w_reset:
            words[:] = [0] * len(words)
        if r_reset:
            output = 0
        elif r_edge and r_enable:
            output = words[read]
        if w_edge and w_enable and not w_reset:
            words[write] = data
        args = (w_edge, r_edge, w_reset, r_reset, w_enable, r_enable, write, read, data)
        bench.append(f"tick({','.join(map(str, args))});\n")
        expected.append(output)

    step(w_reset=1, r_reset=1)
    for _ in range((7, 12, 24)[split]):
        address = rng.randrange(len(words))
        step(r_edge=0, write=address, data=rng.randrange(1, 1 << width))
        step(w_edge=0, read=address)
        step(w_edge=0, read=address)
        for _ in range(5 + rng.randrange(5)):
            step(w_edge=rng.randrange(2), r_edge=rng.randrange(2), w_enable=rng.randrange(2),
                 r_enable=rng.randrange(2), write=rng.randrange(len(words)),
                 read=rng.randrange(len(words)), data=rng.getrandbits(width))
        step(w_reset=rng.randrange(2), r_reset=rng.randrange(2), w_enable=0, read=address)
    return 'iob_regfile_at2p', ['r_data_o'], ''.join(bench) + TAIL + REGISTER_MODELS, expected


BUILDERS = {
    'jalr': jalr, 'tag_stage': tag_stage, 'video_valid': video_valid, 'card_caps': card_caps,
    'regfile': regfile,
}


def digest(content):
    return sha256(content).hexdigest()


def save(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open('x') as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write('\n')


def git(repo, *args):
    return subprocess.check_output(
        ['git', '--no-replace-objects', '-c', 'protocol.allow=never', '-C', str(repo), *args],
    )


def verify_blob(repo, revision, source, output, replay):
    rev_path = f'{revision}:{source}'
    content = git(repo, 'cat-file', 'blob', rev_path)
    blob_oid = git(repo, 'rev-parse', rev_path).decode().strip()
    local_oid = sha1(f'blob {len(content)}\0'.encode() + content, usedforsecurity=False).hexdigest()
    if local_oid != blob_oid:
        raise ValueError(f'mismatched Git blob at {rev_path}')
    if not replay:
        output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with output.open('xb') as stream:
            stream.write(content)
    if output.read_bytes() != content:
        raise ValueError(f'local source differs from Git blob at {rev_path}')
    return dict(blob=blob_oid, sha256=digest(content), size=len(content))


def verify_or_create(path, content, replay):
    if not replay:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open('x') as stream:
            stream.write(content)
    if path.read_text() != content:
        raise ValueError(f'artifact drift at {path}')


def build_cohort(data, roots, replay=False):
    frozen = read_selection("a")
    projects = frozen['projects']
    if not replay:
        data.mkdir(mode=0o700)
    receipts = {}
    for uid, project in projects.items():
        name = frozen['designs'][uid]['name']
        repo = repository(ROOT, roots, project['repo'])
        history = frozen['default_history'][uid]
        if git(repo, 'remote', 'get-url', 'origin').decode().strip().casefold() != history['origin'].casefold():
            raise ValueError('repository origin changed')
        if project['fix'].encode() not in git(repo, 'rev-list', '--first-parent', history['head']).splitlines():
            raise ValueError('fix absent from first-parent history')
        if git(repo, 'rev-parse', project['fix'] + '^1').decode().strip() != project['parent']:
            raise ValueError('incorrect first parent')
        names = [Path(source).name for source in project['paths']]
        if len(names) != len(set(names)):
            raise ValueError('source basename not unique')
        target = data / uid
        receipts[uid] = notes = {}
        pin = frozen['licenses'][uid]
        for location, revision in (('public', 'parent'), ('private/rtl', 'fix')):
            notes[revision] = {
                source: verify_blob(repo, project[revision], source, target / location / basename, replay)
                for source, basename in zip(project['paths'], names, strict=True)
            }
            notes[revision]['license'] = {
                **pin, **verify_blob(repo, project[revision], pin['path'],
                                     data / 'licenses' / f'{uid}-{revision}.txt', replay),
            }
        verify_or_create(target / 'spec.md', SPECS[name].rstrip() + '\n', replay)
        for index, side in enumerate(SPLITS):
            top, outputs, bench, expected = BUILDERS[name](frozen['seeds'][uid][index], index)
            folder = target / side
            manifest = dict(files=[source for source in names if source.endswith(('.v', '.sv'))],
                            headers=[source for source in names if source.endswith(('.vh', '.svh'))],
                            top=top, observe=outputs[0], outputs=outputs, expected=expected)
            verify_or_create(folder / 'bench.sv', bench, replay)
            verify_or_create(folder / 'case.json',
                             json.dumps(manifest, indent=2, sort_keys=True) + '\n', replay)
    verify_or_create(data / 'ids.json', json.dumps(list(projects), indent=2) + '\n', replay)
    verify_or_create(data / 'export' / 'projects.json',
                     json.dumps(projects, indent=2, sort_keys=True) + '\n', replay)
    return receipts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--repos', type=Path, action='append')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    build_cohort(args.out, args.repos)
    verify_data(args.out, 'a')
    if args.report:
        from tools.v110.preflight import qualify
        from tools.v110.replica.observer import record

        results = {}
        for uid in read_selection('a')['projects']:
            try:
                results[uid] = qualify(args.out / uid, observer=record, strict_replay=False)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                stderr = getattr(error, 'stderr', b'')
                if isinstance(stderr, bytes):
                    stderr = stderr.decode(errors='replace')
                results[uid] = dict(profile='blocked', error=type(error).__name__,
                                    detail=(stderr or str(error))[-2500:])
        save(args.report, dict(checks=results))


if __name__ == '__main__':
    main()
