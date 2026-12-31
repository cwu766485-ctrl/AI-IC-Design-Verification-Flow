"""Build and qualify frozen public historical RTL fixtures from local Git mirrors."""
import argparse
from collections import deque
from hashlib import sha1, sha256
import json
from pathlib import Path
from random import Random
import re
import subprocess

ROOT = Path(__file__).resolve().parent
SPLITS = ('public', 'private', 'stress')
HEADER = "`timescale 1ns/1ps\nmodule tb; integer i=0; reg clk=0; always #5 clk=~clk;\n"
TAIL = '$finish(0); end\ninitial #3000000 $fatal(1,"testbench timeout");\nendmodule\n'
OBS = '$display("OBS %0d %b",i,obs); i=i+1;'

SPECS = {
    'divide': '''The synchronous active-high reset drives the divided clock low and
restarts the phase, even when it coincides with a scheduled toggle. For an even
DIVIDER value, the output toggles every DIVIDER/2 input rising edges outside reset.
Observe the output between input edges, including divisions at and above the
1024-cycle half-period boundary and repeated resets partway through a cycle.''',
    'queue': '''The default FIFO has 8192 storage addresses with one address reserved
to distinguish full from empty, for a usable capacity of 8191 words. Reset clears
the queue and read output. A read or write transfers only when its corresponding
empty or full flag was low before the edge. A simultaneous accepted read and write
returns the prior front and appends the new value. A rejected read holds its output.
Observe flags and registered data together after the clock edge.''',
    'lane_flag': """Bit 72 of each input symbol pair carries the lane-switch flag.
The output forwards that flag one clock later, with the registered symbol group.
A downstream register therefore sees the previous flag on the sampling edge.
Attribute insertion changes payload symbols and preserves the lane-switch flag.
The test sends blank-start and vertical-blank identifiers to exercise both
normal symbol forwarding and insertion. The test encodes an unassigned flag
as a separate observation value.""",
    'packet_word': """The receive buffer wrapper preserves all 32 bits of each
written word. A write requires both write qualifiers. An enabled read obtains
the addressed stored word and a disabled read retains the previous output.
The fixture independently drives read and write clock edges and supplies a
behavioral model of the downstream dual-port memory dependency.""",
    'register_ack': '''An I2C write to the matching target address contains a register
index byte and a value byte. This early target stores indices 0–15. It acknowledges
the address, index and completed in-range value on the ninth bit of each byte.
The last ACK advances to the address-receive state, whose debug state code is 2.
Observe the debug state and the SDA level of each ninth bit while the controller
has released SDA. Cases vary target address, data, index and clock rate.''',
}


def divide(seed, split):
    rng = Random(seed)
    half = rng.choice(((1103, 1164, 1201), (1350, 1445, 1689), (2013, 2201, 2402))[split])
    bench = [HEADER, f"""
reg reset=1;
wire clk_out;
wire obs=clk_out;
clk_divider #(.DIVIDER({2*half})) dut(.reset(reset), .clk_in(clk), .clk_out(clk_out));
task tick(input integer count, input do_reset); begin
    reset=do_reset;
    repeat (count) @(negedge clk);
    {OBS}
end endtask
initial begin @(negedge clk);
"""]
    expected = []
    age = 0

    def step(cycles, reset=0):
        nonlocal age
        bench.append(f'tick({cycles},{reset});\n')
        age = 0 if reset else age + cycles
        expected.append((age // half) % 2)

    step(1, 1)
    for run in range((5, 8, 13)[split]):
        step(half - 1)
        step(1)
        step(half - 1)
        if run % 2 == 0:
            step(1, 1)
        else:
            step(1)
            step(rng.randrange(1, half))
            step(1, 1)
        step(1 + rng.randrange(3), 1)
    return 'clk_divider', ['clk_out'], ''.join(bench) + TAIL, expected


def queue(seed, split):
    rng = Random(seed)
    width = (8, 11, 15)[split]
    capacity = 8191
    bench = [HEADER, f"""
reg reset_n=0, write_en=0, read_en=0;
reg [{width-1}:0] data=0;
wire o_empty,o_full;
wire [{width-1}:0] o_data;
wire [{width+1}:0] obs={{o_full,o_empty,o_data}};
fifo #(.DATA_WIDTH({width})) dut(
    .i_clk(clk),.i_res_n(reset_n),.i_wen(write_en),.i_ren(read_en),.i_data(data),
    .o_empty(o_empty),.o_full(o_full),.o_data(o_data));
task burst(input integer count, input rst_n,wr,rd,
           input [{width-1}:0] base,increment); begin
    reset_n=rst_n; write_en=wr; read_en=rd;
    data=base;
    repeat (count) begin @(negedge clk); data=data+increment; end
    {OBS}
end endtask
initial begin @(negedge clk);
"""]
    items = deque()
    output = 0
    expected = []

    def step(count, write=0, read=0, reset_n=1):
        nonlocal output
        base = rng.getrandbits(width)
        increment = rng.getrandbits(width) | 1
        bench.append(f'burst({count},{reset_n},{write},{read},{base},{increment});\n')
        for position in range(count):
            if not reset_n:
                items.clear()
                output = 0
                continue
            accepted_write = write and len(items) != capacity
            if read and items:
                output = items.popleft()
            if accepted_write:
                items.append((base + increment * position) % (1 << width))
        expected.append(((2 * (len(items) == capacity) + (not items)) << width) | output)

    step(1, 1, 1, 0)
    for run in range((2, 4, 6)[split]):
        step(1, read=1)
        step(2047, write=1)
        step(1, write=1)
        step(rng.randrange(7, 40), read=1, write=1)
        total = len(items)
        step(capacity - total - 1, write=1)
        step(1, write=1)
        step(6, write=1)
        step(1, read=1, write=1)
        step(rng.randrange(15, 80), read=1, write=1)
        step(capacity - 2, read=1)
        step(3, read=1)
        step(1, 1, 1, 0)
    return 'fifo', ['o_data', 'o_full', 'o_empty'], ''.join(bench) + TAIL, expected


def register_ack(seed, split):
    rng = Random(seed)
    bench = [HEADER, f"""
reg hold_sda=0,scl=1,rst_n=1;
reg [6:0] address=0;
tri1 sda;
assign sda=hold_sda ? 1'b0 : 1'bz;
wire [3:0] dbg_state_o;
wire [4:0] obs={{dbg_state_o,sda}};
i2c_target dut(.clk_i(clk),.rst_ni(rst_n),.assigned_address_i(address),
    .scl_i(scl),.sda_io(sda),.dbg_state_o(dbg_state_o));
task byte_out(input [7:0] data,input integer pause); begin
    for (integer bit_idx=7; bit_idx>=0; bit_idx=bit_idx-1) begin
        scl=0;
        hold_sda=~data[bit_idx];
        repeat (pause) @(negedge clk);
        scl=1;
        repeat (pause) @(negedge clk);
    end
    scl=0; hold_sda=0;
    repeat (pause) @(negedge clk);
    scl=1;
    repeat (pause) @(negedge clk);
    {OBS}
end endtask
task write_register(input [6:0] addr,input [7:0] idx,value,input integer pause); begin
    address=addr;
    hold_sda=1;
    repeat (pause) @(negedge clk);
    byte_out({{addr,1'b0}},pause);
    byte_out(idx,pause);
    byte_out(value,pause);
    scl=0; hold_sda=1;
    repeat (pause) @(negedge clk);
    scl=1;
    repeat (pause) @(negedge clk);
    hold_sda=0;
    repeat (pause) @(negedge clk);
end endtask
initial begin repeat (5) @(negedge clk);
"""]
    expected = []
    for transaction in range((6, 12, 21)[split]):
        addr = rng.randrange(8, 120)
        index = transaction if transaction < 4 else rng.randrange(16)
        value = rng.getrandbits(8)
        pulse_span = rng.randrange(3, 6 + 2 * split)
        bench.append(f'write_register({addr},{index},{value},{pulse_span});\n')
        # In the ACK cycle the target has advanced to the next message phase.
        expected.extend([4 << 1, 5 << 1, 2 << 1])
    return 'i2c_target', ['dbg_state_o'], ''.join(bench) + TAIL, expected


def lane_flag(seed, split):
    rng = Random(seed)
    bench = [HEADER, f"""
reg active=1;
reg [72:0] data=0;
wire [72:0] out_data;
wire [1:0] obs = (out_data[72] === 1'b0) ? 0 :
                 (out_data[72] === 1'b1) ? 1 : 2;
insert_main_stream_attrbutes_four_channels dut(.clk(clk),.active(active),
    .M_value(24'h81a91b),.N_value(24'h080803),.H_visible(12'd800),
    .V_visible(12'd600),.H_total(12'd1056),.V_total(12'd628),
    .H_sync_width(12'd128),.V_sync_width(12'd4),.H_start(12'd216),
    .V_start(12'd26),.H_vsync_active_high(1'b1),.V_vsync_active_high(1'b1),
    .flag_sync_clock(1'b0),.flag_YCCnRGB(1'b0),.flag_422n444(1'b0),
    .flag_range_reduced(1'b0),.flag_interlaced_even(1'b0),.flag_YCC_colour_709(1'b0),
    .flags_3d_Indicators(2'b00),.bits_per_colour(5'd8),.in_data(data),.out_data(out_data));
task tick(input [72:0] symbols, input ena); begin
    data=symbols; active=ena;
    @(posedge clk); #0; {OBS}
    @(negedge clk); {OBS}
end endtask
initial begin repeat (2) @(negedge clk);
"""]
    expected = []
    previous = 0

    def step(flag, lower_symbols, active):
        nonlocal previous
        in_data = (flag << 72) | (rng.getrandbits(54) << 18) | lower_symbols
        bench.append(f"tick(73'h{in_data:019x},{active});\n")
        expected.extend((previous, flag))
        previous = flag

    blank_start = 0b110111100
    for run in range((5, 10, 20)[split]):
        step(1, blank_start, 1)
        step(0, ((run % 2) << 9) | blank_start, 1)
        step(1, (1 << 9) | blank_start, 1)
        for _ in range(9 + rng.randrange(9)):
            first, second = rng.getrandbits(8), rng.getrandbits(8)
            step(rng.randrange(2), (first << 9) | second, rng.randrange(2))
    return ('insert_main_stream_attrbutes_four_channels', ['out_data'],
            ''.join(bench) + TAIL, expected)


RAM_MODEL = """
module DataBuffer_1k_x36 #(parameter ARCH="MODEL") (
    input WrClk,WrEna,WrWea,input [7:0] WrAddress,input [35:0] WrData,
    input RdClk,RdEna,input [7:0] RdAddress,output reg [35:0] RdData);
reg [35:0] words [0:255];
always @(posedge WrClk) if (WrEna && WrWea) words[WrAddress] <= WrData;
always @(posedge RdClk) if (RdEna) RdData <= words[RdAddress];
endmodule
"""


def packet_word(seed, split):
    rng = Random(seed)
    bench = [HEADER, f"""
reg wclk=0,rclk=0,wen=0,wea=0,ren=0;
reg [7:0] wa=0,ra=0;
reg [31:0] wdata=0;
wire [31:0] RdData;
wire [31:0] obs=RdData;
ICMP_PING_RAM_DataBuffer_x32 #(.ARCH("MODEL"),.BUFFER_COUNT_1K(1)) dut(
    .WrClk(wclk),.WrEna(wen),.WrWea(wea),.WrAddress(wa),.WrData(wdata),
    .RdClk(rclk),.RdEna(ren),.RdAddress(ra),.RdData(RdData));
task tick(input w_edge,r_edge,write_en,write_qual,read_en,
          input [7:0] w_addr,r_addr,input [31:0] data); begin
    wen=write_en; wea=write_qual; ren=read_en; wa=w_addr; ra=r_addr; wdata=data;
    #2; wclk=w_edge; rclk=r_edge; #2; {OBS}
    wclk=0; rclk=0; #2;
end endtask
initial begin
wen=1; wea=1; #2; wclk=1; #2; wclk=0;
ren=1; #2; rclk=1; #2; rclk=0;
"""]
    memory = {0: 0}
    expected = []
    latched = 0

    def step(wedge, redge, wen, wea, ren, wa, ra, value):
        nonlocal latched
        if redge and ren:
            latched = memory[ra]
        if wedge and wen and wea:
            memory[wa] = value
        bench.append(f"tick({wedge},{redge},{wen},{wea},{ren},{wa},{ra},32'h{value:08x});\n")
        expected.append(latched)

    for trial in range((12, 26, 51)[split]):
        address = rng.randrange(256)
        payload = (trial % 2 == 0) << 31 | rng.getrandbits(31)
        step(1, 0, 1, 1, 0, address, 0, payload)
        step(0, 1, 0, 0, 1, 0, address, 0)
        step(1, 1, 1, 0, 0, address, address, payload ^ 0xffffffff)
        step(1, 1, 0, 1, 1, address, address, payload ^ 0xffffffff)
        previous = rng.choice(list(memory))
        step(1, 1, 1, 1, 1, address, previous, rng.getrandbits(32))
        step(0, 1, 0, 0, 1, address, address, 0)
    return ('ICMP_PING_RAM_DataBuffer_x32', ['RdData'],
            ''.join(bench) + TAIL + RAM_MODEL, expected)


BUILDERS = {'divide': divide, 'queue': queue, 'register_ack': register_ack,
            'lane_flag': lane_flag, 'packet_word': packet_word}


def git(repo, *args):
    return subprocess.check_output(['git', '--no-replace-objects', '-c', 'protocol.allow=never',
                                    '-C', str(repo), *args])


def encoded(obj):
    return (json.dumps(obj, sort_keys=True, indent=2) + '\n').encode()


def sha(data):
    return sha256(data).hexdigest()


def verify_or_write(path, content, replay):
    if not replay:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open('xb') as stream:
            stream.write(content)
    if path.read_bytes() != content:
        raise ValueError(f'artifact drift at {path.name}')


def blob(repo, commit, path):
    revpath = f'{commit}:{path}'
    data = git(repo, 'cat-file', 'blob', revpath)
    oid = sha1(f'blob {len(data)}\0'.encode() + data, usedforsecurity=False).hexdigest()
    if git(repo, 'rev-parse', revpath).decode().strip() != oid:
        raise ValueError(f'Git blob verification failed at {revpath}')
    return data, {'blob': oid, 'bytes': len(data), 'sha256': sha(data)}


def build(data, mirrors, replay):
    locked = (ROOT / 'selection.json').read_bytes()
    if sha(locked) != (ROOT / 'selection.sha256').read_text().strip():
        raise ValueError('selection checksum mismatch')
    selection = json.loads(locked)
    projects = {}
    receipts = {}
    licenses = {}
    for uid, row in selection.items():
        project = row['project']
        projects[uid] = project
        repo = mirrors / project['repo']
        expected_origin = f"https://github.com/{project['repo']}.git".casefold()
        if expected_origin != git(repo, 'remote', 'get-url', 'origin').decode().strip().casefold():
            raise ValueError('mirror origin mismatch')
        if project['fix'].encode() not in git(repo, 'rev-list', '--first-parent', row['head']).splitlines():
            raise ValueError('fix missing from pinned first-parent history')
        if project['parent'] != git(repo, 'rev-parse', project['fix']+'^1').decode().strip():
            raise ValueError('first parent mismatch')
        paths = project['paths']
        names = [Path(path).name for path in paths]
        if len(set(names)) != len(names):
            raise ValueError('DUT paths require unique basenames')
        receipts[uid], licenses[uid] = {}, {}
        for side, revision in (('public', 'parent'), ('private/rtl', 'fix')):
            commit = project[revision]
            receipts[uid][revision] = {}
            for path, name in zip(paths, names, strict=True):
                content, receipts[uid][revision][path] = blob(repo, commit, path)
                verify_or_write(data / uid / side / name, content, replay)
            content, identity = blob(repo, commit, row['license']['path'])
            if identity['blob'] != row['license'][revision]:
                raise ValueError('license blob drift')
            verify_or_write(data / 'licenses' / f'{uid}-{revision}.txt', content, replay)
            licenses[uid][revision] = {'path': row['license']['path'], 'spdx': row['license']['spdx'],
                                       **identity}
        builder = row['builder']
        verify_or_write(data / uid / 'spec.md', (SPECS[builder].rstrip()+'\n').encode(), replay)
        for index, side in enumerate(SPLITS):
            top, outputs, bench, expected = BUILDERS[builder](row['seeds'][index], index)
            files = [name for name in names if name not in row.get('headers', [])]
            case = dict(files=files, headers=row.get('headers', []), top=top, observe=outputs[0],
                        outputs=outputs, expected=expected)
            verify_or_write(data / uid / side / 'bench.sv', bench.encode(), replay)
            verify_or_write(data / uid / side / 'case.json', encoded(case), replay)
    verify_or_write(data / 'ids.json', encoded(list(projects)), replay)
    verify_or_write(data / 'export' / 'projects.json', encoded(projects), replay)
    from tools.v112.fixtures.common import PREFLIGHT, verify_data
    if receipts != json.loads((PREFLIGHT / 'ra-blobs.json').read_bytes()):
        raise ValueError('Git source receipt drift')
    verify_data(data, 'ra')
    verify_or_write(ROOT / 'license-blobs.json', encoded(licenses), True)
    return projects


def qualify_all(data, projects, report):
    from tools.v110.preflight import qualify
    from tools.v110.replica.observer import record

    checks = {}
    for uid in projects:
        try:
            checks[uid] = qualify(data / uid, observer=record, strict_replay=False)
        except Exception as error:
            detail = getattr(error, 'stderr', None) or str(error)
            if isinstance(detail, bytes):
                detail = detail.decode(errors='replace')
            detail = re.sub(r'/tmp/[^\s\047\042)]+', '<temporary>', detail)
            checks[uid] = dict(profile='blocked', error=type(error).__name__, detail=detail[-3500:])
    verify_or_write(report, encoded(dict(checks=checks)), False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mirrors', required=True, type=Path, help='directory of bare public Git mirrors arranged as owner/repository')
    parser.add_argument('--data', type=Path, default=ROOT / 'data')
    parser.add_argument('--replay', action='store_true')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    projects = build(args.data, args.mirrors, args.replay)
    if args.report:
        qualify_all(args.data, projects, args.report)


if __name__ == '__main__':
    main()
