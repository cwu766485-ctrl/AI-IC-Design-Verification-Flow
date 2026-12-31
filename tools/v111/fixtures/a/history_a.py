"""Build the frozen A–M historical RTL cases and compare both Git revisions."""
import argparse
from hashlib import sha1, sha256
import json
from pathlib import Path
from random import Random
import subprocess

from tools.v110.replica.evaluate import preflight

ROOT = Path(__file__).resolve().parent
SPLITS = ('public', 'private', 'stress')
HEADER = 'module tb; integer i=0; reg clk=0; always #5 clk=~clk;\n'
TAIL = '\n$finish(0); end\ninitial #2000000 $fatal(1,"timeout"); endmodule\n'
OBS = '$display("OBS %0d %b",i,obs); i=i+1;'
SPECS = (
    '''The USB transmitter drives a full-speed NRZI packet while transmit is asserted.
It starts with the standard synchronization field, then transfers each accepted byte
least significant bit first. USB J drives D+ high and D- low. Encoding a zero toggles
J/K; encoding a one retains the previous symbol. After six consecutive one bits,
insert one zero symbol before continuing, including immediately before end-of-packet.
End-of-packet drives both wires low for two full symbols, then J for one symbol before
releasing transmit enable. Each symbol occupies four input clock cycles. These cases
disable optional CRC generation. Observe transmit enable and both pins at each cycle.''',
    '''Each eight-way set uses a binary tree to choose a pseudo-LRU victim. A fill reads
the way selected by following the stored directions from root to leaf. A fill also
marks that victim recently used, as does an access followed by a valid update on the
next clock. Marking a way recently used points all directions on its path away from
that leaf. Other nodes and sets retain their directions. An arriving fill wins over a
simultaneous access request. A fill may use an update committed on the same edge.
Initialize each tree through accesses. On fill cycles observe whether the victim is in
ways four through seven and its index if it is. The test does not distinguish ways
zero through three.''',
    '''A palette request reads one 32-byte memory block. When the block is returned,
the cache receives eight consecutive words from low to high, with indices 0 to 7.
The outstanding read uses one slot from request acceptance through the eighth word.
Read space becomes available on the clock that completes the last word. Check the
memory command, palette write index and value, and slot-availability output while the
request is outstanding and after it completes. A busy external bus delays acceptance
of the memory command; response data is driven after that command is accepted.''',
)


def usb_packet(seed, split):
    rng = Random(seed)
    bench = [HEADER, f'''
reg rst_n=0, transmit=0;
reg [7:0] data=0;
wire usb_dp, usb_dn, usb_tx_en;
wire [2:0] obs={{usb_tx_en,usb_dp,usb_dn}};
usb_tx dut(.rst_n(rst_n),.clk_48(clk),.usb_dp(usb_dp),.usb_dn(usb_dn),
    .usb_tx_en(usb_tx_en),.transmit(transmit),.data(data),.update_crc16(1'b0),
    .send_crc16(1'b0),.data_strobe());
task tick(input r,input active,input [7:0] d); begin
    rst_n=r; transmit=active; data=d; @(negedge clk); {OBS}
end endtask
initial begin repeat (4) @(negedge clk);
''']
    expected = []

    def tick(reset, active, data, enable, j, k):
        bench.append(f"tick({reset},{int(active)},8'h{data:02x});\n")
        expected.append((enable << 2) | (j << 1) | k)

    for frame_index in range((4, 7, 12)[split]):
        for _ in range(2 + rng.randrange(4)):
            tick(0, False, 0, 0, 1, 0)
        if frame_index < 3:
            payload = ([0xFC], [0x00], [0xFF, 0x00, 0xFC])[frame_index]
        else:
            payload = [rng.getrandbits(8) for _ in range(1 + rng.randrange(4))]
            if frame_index % 2:
                payload[-1] = 0xFC
        logical = [(bit, True, payload[0]) for bit in (0, 0, 0, 0, 0, 0, 0, 1)]
        for byte_index, byte in enumerate(payload):
            more = byte_index + 1 < len(payload)
            next_byte = payload[byte_index + 1] if more else 0
            logical += [((byte >> bit) & 1, more or bit != 7, next_byte) for bit in range(8)]
        j = 1
        ones = 0
        previous_active, previous_data = True, payload[0]

        def line_bit(bit, active, data):
            nonlocal j, ones, previous_active, previous_data
            if bit:
                ones += 1
            else:
                j ^= 1
                ones = 0
            tick(1, previous_active, previous_data, 1, j, 1-j)
            for _ in range(3):
                tick(1, active, data, 1, j, 1-j)
            previous_active, previous_data = active, data

        for bit, active, data in logical:
            if ones == 6:
                line_bit(0, active, data)
            line_bit(bit, active, data)
        if ones == 6:
            line_bit(0, False, 0)
        for _ in range(8):
            tick(1, False, 0, 1, 0, 0)
        for _ in range(4):
            tick(1, False, 0, 1, 1, 0)
        for _ in range(3 + rng.randrange(9)):
            tick(1, False, 0, 0, 1, 0)
    return 'usb_tx', ['usb_tx_en', 'usb_dp', 'usb_dn'], ''.join(bench) + TAIL, expected


def cache_ways(seed, split):
    rng = Random(seed)
    set_count = (2, 4, 8)[split]
    address_bits = (set_count-1).bit_length()
    bench = [HEADER, f'''
reg reset=1,fill_en=0,access_en=0,update_en=0;
reg [{address_bits-1}:0] fill_set=0,access_set=0;
reg [2:0] update_way=0;
wire [2:0] fill_way;
wire [2:0] obs=(fill_en && fill_way[2]) ? fill_way : 3'b0;
cache_lru #(.NUM_SETS({set_count}),.NUM_WAYS(8)) dut(.*);
task tick(input r,input f,input [{address_bits-1}:0] fs,
          input a,input [{address_bits-1}:0] as_,input u,input [2:0] uw); begin
    reset=r; fill_en=f; fill_set=fs; access_en=a; access_set=as_;
    update_en=u; update_way=uw; @(negedge clk); {OBS}
end endtask
initial begin repeat (3) @(negedge clk);
''']
    expected = []
    trees = [[0] * 8 for _ in range(set_count)]
    pending = None

    def touch(set_index, way):
        node = 1
        for level in (2, 1, 0):
            direction = (way >> level) & 1
            trees[set_index][node] = 1-direction
            node = node*2 + direction

    def step(fill=None, access=None, update=None, reset=0):
        nonlocal pending
        if pending is not None:
            op, previous_set, previous_victim = pending
            if op == 'fill':
                touch(previous_set, previous_victim)
            elif update is not None:
                touch(previous_set, update)
        victim = 0
        if fill is not None:
            node = 1
            while node < 8:
                node = node*2 + trees[fill][node]
            victim = node - 8
            pending = ('fill', fill, victim)
        elif access is not None:
            pending = ('access', access, None)
        else:
            pending = None
        bench.append(f'tick({reset},{int(fill is not None)},{fill or 0},'
                     f'{int(access is not None)},{access or 0},{int(update is not None)},{update or 0});\n')
        expected.append(victim if victim >= 4 else 0)

    step(reset=1)
    for set_index in range(set_count):
        warm = [0, 2, 4, 6]
        rng.shuffle(warm)
        for way in warm:
            step(access=set_index)
            step(update=way)
    for set_index in range(set_count):
        for way in (5, 6, 7):
            step(access=set_index)
            step(access=set_index, update=way)
            step(fill=set_index, update=0)
            step(fill=set_index, access=(set_index+1) % set_count)
    for _ in range((34, 111, 253)[split]):
        update = (rng.randrange(8) if pending is not None and pending[0] == 'access'
                  and rng.randrange(5) != 0 else None)
        access = rng.randrange(set_count) if rng.randrange(5) < 3 else None
        fill = rng.randrange(set_count) if rng.randrange(5) < 2 else None
        step(fill=fill, access=access, update=update)
    step()
    return 'cache_lru', ['fill_way'], ''.join(bench) + TAIL, expected


def palette_slots(seed, split):
    rng = Random(seed)
    bench = [HEADER, f'''
reg rst_n=0, request=0, busy=0, input_valid=0;
reg [14:0] address=0;
reg [255:0] input_data=0;
wire o_hasReadSpace, ClutCacheWrite, o_command, o_write;
wire [2:0] ClutWriteIndex, o_subadr;
wire [1:0] o_commandSize;
wire [14:0] o_adr;
wire [31:0] ClutCacheData;
reg [36:0] obs=0;
MemoryArbitratorFat dut(.gpuClk(clk),.busClk(clk),.i_nRst(rst_n),
    .memoryWriteCommand(56'b0),.o_hasReadSpace(o_hasReadSpace),
    .requTexCacheUpdateL(1'b0),.adrTexCacheUpdateL(17'b0),
    .requTexCacheUpdateR(1'b0),.adrTexCacheUpdateR(17'b0),
    .requClutCacheUpdate(request),.adrClutCacheUpdate(address),
    .ClutCacheWrite(ClutCacheWrite),.ClutWriteIndex(ClutWriteIndex),.ClutCacheData(ClutCacheData),
    .isBlending(1'b0),.saveAdr(15'b0),.saveBGBlock(2'b0),
    .exportedBGBlock(256'b0),.exportedMSKBGBlock(16'b0),.loadAdr(15'b0),
    .o_command(o_command),.i_busy(busy),.o_commandSize(o_commandSize),.o_write(o_write),
    .o_adr(o_adr),.o_subadr(o_subadr),.i_dataIn(input_data),.i_dataInValid(input_valid));
task show_status; begin obs={{o_hasReadSpace,ClutCacheWrite,o_command}}; {OBS} end endtask
task show_command; begin obs={{o_command,o_write,o_commandSize,o_adr,o_subadr}}; {OBS} end endtask
task show_word; begin obs={{ClutCacheWrite,o_hasReadSpace,ClutWriteIndex,ClutCacheData}}; {OBS} end endtask
initial begin repeat (3) @(negedge clk);
''']
    expected = []
    for frame in range((4, 7, 12)[split]):
        address = (0, 0x7fff)[frame] if frame < 2 else rng.getrandbits(15)
        words = [rng.getrandbits(32) for _ in range(8)]
        latency = 1 + rng.randrange(7 + split)
        stall = 2 + rng.randrange(7 + split)
        data = sum(word << (32*lane) for lane, word in enumerate(words))
        bench.append(f'''
rst_n=0; busy=1; repeat (3) @(negedge clk); show_status();
rst_n=1; request=1; address=15'h{address:04x}; @(negedge clk);
request=0; repeat ({stall}) begin @(negedge clk); show_status(); end
busy=0; #1; show_command(); @(negedge clk); busy=1;
repeat ({latency}) begin @(negedge clk); show_status(); end
input_valid=1; input_data=256'h{data:064x}; @(negedge clk);
input_valid=0; repeat (8) begin @(negedge clk); show_word(); end
@(negedge clk); show_status(); @(negedge clk); show_status();
''')
        expected += [4] + [0]*stall + [(1 << 21) | (1 << 18) | (address << 3)]
        expected += [0]*latency + [(1 << 36) | (lane << 32) | word
                                    for lane, word in enumerate(words)] + [4, 4]
    return ('MemoryArbitratorFat', ['o_hasReadSpace', 'ClutCacheWrite', 'ClutWriteIndex',
            'ClutCacheData', 'o_command', 'o_write', 'o_commandSize', 'o_adr', 'o_subadr'],
            ''.join(bench) + TAIL, expected)


DESIGNS = (usb_packet, cache_ways, palette_slots)


def sha(data):
    return sha256(data).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + '\n')


def selection():
    file = ROOT/'selection.json'
    raw = file.read_bytes()
    if sha(raw) != (ROOT/'selection.sha256').read_text().split()[0]:
        raise ValueError('selection seal mismatch')
    return json.loads(raw)


def inventory(frozen, repos):
    projects = frozen['projects']
    addendum = json.loads((ROOT/'dependency_completion.json').read_text())
    if addendum['frozen_selection_sha256'] != sha((ROOT/'selection.json').read_bytes()):
        raise ValueError('dependency addendum refers to a different selection')
    item = projects[addendum['fixture']]
    dependency = addendum['path']
    for revision in ('parent', 'fix'):
        repo = repos/item['repo']
        blob = git(repo, 'rev-parse', item[revision]+':'+dependency).decode().strip()
        if blob != addendum['blob']:
            raise ValueError('completed dependency changed between revisions')
    item['paths'].append(dependency)
    return projects


def git(repo, *args):
    return subprocess.check_output(['git', '--no-replace-objects', '-c', 'protocol.allow=never',
                                    '-C', str(repo), *args])


def verify_blob(repo, rev_path, output, write):
    data = git(repo, 'cat-file', 'blob', rev_path)
    blob = git(repo, 'rev-parse', rev_path).decode().strip()
    own = sha1(f'blob {len(data)}\0'.encode() + data, usedforsecurity=False).hexdigest()
    if blob != own:
        raise ValueError(f'Git object identity failed for {output.name}')
    if write:
        output.write_bytes(data)
    if output.read_bytes() != data:
        raise ValueError(f'byte replay differed for {output.name}')
    return dict(blob=blob, sha256=sha(data), bytes=len(data))


def fixtures(repos, out, create):
    frozen = selection()
    projects = inventory(frozen, repos)
    if create:
        out.mkdir(mode=0o700, parents=True)
        (out/'export').mkdir()
        (out/'licenses').mkdir()
    receipts = {}
    for ((uid, item), build, spec) in zip(projects.items(), DESIGNS, SPECS, strict=True):
        folder = repos/item['repo']
        parent = git(folder, 'rev-parse', item['fix']+'^1').decode().strip()
        if parent != item['parent']:
            raise ValueError('first parent changed')
        history = git(folder, 'rev-list', '--first-parent', frozen['default_history'][uid]['head'])
        if item['fix'].encode() not in history.splitlines():
            raise ValueError('revision is absent from frozen default-branch first-parent history')
        root = out/uid
        names = [Path(path).name for path in item['paths']]
        if len(names) != len(set(names)):
            raise ValueError('source basename collision')
        notes = receipts[uid] = {}
        for label, rev in (('public', 'parent'), ('private/rtl', 'fix')):
            target = root/label
            if create:
                target.mkdir(mode=0o700, parents=True)
            notes[rev] = {path: verify_blob(folder, item[rev]+':'+path, target/name, create)
                          for path, name in zip(item['paths'], names, strict=True)}
        pin = frozen['licenses'][uid]
        notes['license'] = verify_blob(folder, pin['revision']+':'+pin['path'],
                                       out/'licenses'/f'{uid}.txt', create)
        if create:
            (root/'spec.md').write_text(spec+'\n')
        for index, split in enumerate(SPLITS):
            top, outputs, bench, expected = build(frozen['seeds'][uid][index], index)
            target = root/split
            manifest = dict(top=top, files=[n for n in names if n.endswith(('.v', '.sv'))],
                            headers=[n for n in names if n.endswith(('.vh', '.svh'))],
                            observe=outputs[0], outputs=outputs, expected=expected)
            if create:
                target.mkdir(mode=0o700, exist_ok=True)
                (target/'bench.sv').write_text(bench)
                save(target/'case.json', manifest)
            if (target/'bench.sv').read_text() != bench or json.loads((target/'case.json').read_text()) != manifest:
                raise ValueError('bench or oracle has drifted')
    if create:
        save(out/'ids.json', list(projects))
        save(out/'export/projects.json', projects)
    if json.loads((out/'ids.json').read_text()) != list(projects):
        raise ValueError('fixture IDs have drifted')
    if json.loads((out/'export/projects.json').read_text()) != projects:
        raise ValueError('exported project inventory has drifted')
    return receipts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repos', nargs='?', type=Path, default=ROOT/'repos')
    parser.add_argument('out', nargs='?', type=Path, default=ROOT/'data')
    parser.add_argument('checks', nargs='?', type=Path, default=ROOT/'v110_preflight.json')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--preflight-only', action='store_true')
    mode.add_argument('--generate-only', action='store_true')
    args = parser.parse_args()
    receipts = fixtures(args.repos, args.out, not args.preflight_only)
    save(ROOT/'history_a_blobs.json', receipts)
    if args.generate_only:
        return
    preflight(args.out, args.checks)
    results = json.loads(args.checks.read_text())['checks']
    if any(outcome['profile'] == 'blocked' for outcome in results.values()):
        parser.exit(1, 'at least one frozen fixture is blocked\n')


if __name__ == '__main__':
    main()
