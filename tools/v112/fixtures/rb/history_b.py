"""Rebuild the frozen natural history cohort from locally supplied public Git mirrors."""
from argparse import ArgumentParser
from hashlib import sha1, sha256
import json
from pathlib import Path
from random import Random
import subprocess
from tempfile import NamedTemporaryFile

from tools.v14r2.isolation import save
from tools.v110.preflight import qualify
from tools.v110.replica.observer import record
from tools.v161.fresh import HEADER, OBS, TAIL

HERE = Path(__file__).resolve().parent
SPLITS = ("public", "private", "stress")
SEEDS = (34117, 50363, 61781)
SEAL = "5bd8018dadbca7d46d5f2195c53a5a23fc149b851e33f2e144ebd7423cf00b4e"
WORD_MASK = (1 << 32) - 1
DOUBLE_MASK = (1 << 64) - 1

SPECS = {
    "spi": """This byte-oriented SPI controller accepts a transfer when ready and valid
are both high on a rising host clock. Hold the outgoing byte through the
following host clock. The serial clock idles low and starts one host clock
after the first outgoing bit is presented. It alternates high and low for
eight bits. Send the most significant bit first and capture incoming bits
on the falling serial clock edges, also most significant bit first. Ready
and the newly received byte appear on the next host clock after the eighth
falling serial edge. Synchronous reset takes precedence over valid, makes
the controller ready, clears its received data, and sets the serial pins
to clock low and data high.""",
    "decision": """This two-phase handshake distributes each toggle of its fire input
to one of two output channels. Active-low reset puts both output phases
at zero. A channel's output toggles once when there is both a new fire
toggle and a pending acknowledgement phase on that channel. Either input
can arrive first. Submit one fire and one selected acknowledgement per
transaction. The unselected channel's phase stays unchanged. Exercise the
two input orderings, concurrent arrivals, alternation, and reset, allowing
for gate propagation before each observation.""",
    "bridge": """The host accepts a command DWORD while idle. The low byte is the
command, bits 15:8 specify the number of following payload DWORDs, and
bit 16 selects the bus width. Once it has the complete request, the host
remains busy until the slower memory controller accepts and executes the
command. The trigger must remain pending while the memory clock makes
no progress. In single-bit mode, a write-enable transaction sends byte
06. A write to the volatile configuration register sends byte 61
followed by the low byte of its sole payload. Each transaction occupies
one chip-select interval with most significant bit first. The bench
supplies the vendor clock and configuration-pin primitives and captures
the serial bits while chip select is active.""",
    "timer": """This synchronous 64-bit elapsed-time counter starts disabled at zero.
Addresses 00, 04, 08, 0c and 10 map to enable, counter low, counter high,
compare low and compare high. Reads return the state before the current
clock's updates. The counter increments each enabled clock unless a valid
write replaces a counter half. It continues counting on writes to other
addresses, including writes that change the enable for future cycles.
Accepted write strobes are 1, 3 and 15. The interrupt compares the
pre-clock counter against the pre-clock compare value on every clock.
Active-low reset clears enable, counter, interrupt, readback, and response
flags and initializes compare to all ones. The 64-bit counter wraps.""",
}


def spi(index):
    rng = Random(SEEDS[index])
    lines = [HEADER, f"""
reg reset=1, valid=0, spi_in=0;
reg [7:0] tx=0;
wire ready, spi_clk, spi_out;
wire [7:0] rx;
wire [10:0] obs={{ready,spi_clk,spi_out,rx}};
SPIController dut(.clk(clk),.reset(reset),.spiOut(spi_out),.spiIn(spi_in),
 .spiClk(spi_clk),.dataTx(tx),.dataRx(rx),.ready(ready),.valid(valid));
task step(input bit r, input bit v, input [7:0] data, input bit bit_in); begin
  reset=r; valid=v; tx=data; spi_in=bit_in;
  @(negedge clk); {OBS}
end endtask
initial begin
  repeat(2) @(negedge clk);
"""]
    expected = []
    last = 0
    serial_out = 1

    def sample(r, valid, data, bit_in, ready, serial_clock):
        lines.append(f"step({r},{valid},8'h{data:02x},{bit_in});\n")
        expected.append((ready << 10) | (serial_clock << 9) | (serial_out << 8) | last)

    for trial in range((9, 17, 32)[index]):
        if trial % 4 == 0:
            last, serial_out = 0, 1
            sample(1, 1, rng.randrange(256), 1, 1, 0)
        for _ in range(rng.randrange(5)):
            sample(0, 0, rng.randrange(256), rng.randrange(2), 1, 0)
        outgoing = (0x96, 0x01, 0x80, 0xff, 0)[trial] if trial < 5 else rng.randrange(256)
        incoming = rng.randrange(256)
        sample(0, 1, outgoing, 0, 0, 0)
        serial_out = outgoing >> 7
        sample(0, 0, outgoing, 0, 0, 0)
        abort_after = rng.randrange(1, 7) if trial % 7 == 6 else 8
        for bit in range(7, 7 - abort_after, -1):
            sample(0, rng.randrange(2), rng.randrange(256), rng.randrange(2), 0, 1)
            serial_out = (outgoing << (8 - bit) >> 7) & 1
            sample(0, rng.randrange(2), rng.randrange(256), incoming >> bit & 1, 0, 0)
        if abort_after < 8:
            last, serial_out = 0, 1
            sample(1, 1, 0, 1, 1, 0)
        else:
            last = incoming
            sample(0, 0, rng.randrange(256), 0, 1, 0)
    return "SPIController", ["ready", "spiClk", "spiOut", "dataRx"], "".join(lines) + TAIL, expected


def decision(index):
    rng = Random(SEEDS[index])
    lines = ["`timescale 1ns/1ns\n", HEADER, f"""
reg reset_n=1, fire=0;
reg [1:0] acknowledgements=0;
wire z1,z2;
wire [1:0] obs={{z2,z1}};
decision_wait dut(.rstn(reset_n),.fire(fire),.a1(acknowledgements[0]),
 .a2(acknowledgements[1]),.z1(z1),.z2(z2));
task step(input bit r, input bit event_phase, input [1:0] phases, input integer delay_ns); begin
  reset_n=r; fire=event_phase; acknowledgements=phases;
  #(delay_ns); {OBS}
end endtask
initial begin
  repeat(2) @(negedge clk);
"""]
    expected = []
    fire = acknowledgements = output = 0

    def sample(reset_n):
        lines.append(f"step({reset_n},{fire},{acknowledgements},{rng.randrange(11, 24)});\n")
        expected.append(output)

    for trial in range((21, 38, 67)[index]):
        if trial % 8 == 0:
            fire = acknowledgements = output = 0
            sample(0)
            sample(1)
        route = 1 << (trial % 2 if trial < 6 else rng.randrange(2))
        order = trial % 3 if trial < 6 else rng.randrange(3)
        if order == 0:
            acknowledgements ^= route
            sample(1)
            fire ^= 1
        elif order == 1:
            fire ^= 1
            sample(1)
            acknowledgements ^= route
        else:
            fire ^= 1
            acknowledgements ^= route
        output ^= route
        sample(1)
        if trial % 4 == 0:
            sample(1)
    return "decision_wait", ["z1", "z2"], "".join(lines) + TAIL, expected


BRIDGE_ENVIRONMENT = """
module clk_for_spi(input clk_in1, reset, output clk_out1, clk_out2);
  assign clk_out1=tb.memory_clock;
  assign clk_out2=~clk_out1;
endmodule
module STARTUPE2 #(
  parameter PROG_USR="FALSE", parameter real SIM_CCLK_FREQ=10.0
)(
  output CFGCLK, CFGMCLK, EOS, PREQ,
  input CLK, GSR, GTS, KEYCLEARB, PACK, USRCCLKO, USRCCLKTS, USRDONEO, USRDONETS
);
  assign {CFGCLK,CFGMCLK,EOS,PREQ}=4'b0010;
endmodule
"""


def bridge(index):
    rng = Random(SEEDS[index])
    # Observe the number and trailing word of serial bits, together with the host status.
    lines = ["`timescale 1ns/1ns\n", HEADER, f"""
reg reset=1, wr=0, memory_clock=0, memory_running=1;
reg [31:0] data=0;
wire busy,error,selected_n;
tri [3:0] dq;
wire [7:0] readout;
reg [15:0] captured=0;
reg [8:0] bit_count=0;
wire [27:0] obs={{busy,error,selected_n,bit_count,captured}};
dword_interface dut(.clk_in(clk),.reset(reset),.wr(wr),.data_from_PC(data),
 .busy(busy),.error(error),.readout(readout),.DQio(dq),.S(selected_n));
always #10 memory_clock=memory_running ? ~memory_clock : 1'b0;
always @(negedge memory_clock) begin
  if (reset) begin
    captured <= 0;
    bit_count <= 0;
  end else if (!selected_n) begin
    captured <= {{captured[14:0],dq[0]}};
    bit_count <= bit_count + 1'b1;
  end
end
task word(input [31:0] payload); begin
  data=payload; wr=1;
  @(negedge clk); wr=0;
end endtask
task idle(input integer cycles); begin
  repeat(cycles) @(negedge clk);
end endtask
task sample; begin
  #1; {OBS}
end endtask
initial begin
  idle(8); reset=0; idle(12);
"""]
    expected = []
    last = count = 0

    def sample(busy):
        lines.append("sample(); @(negedge clk);\n")
        expected.append((busy << 27) | (1 << 25) | (count << 16) | last)

    sample(0)
    for trial in range((5, 8, 13)[index]):
        uninterrupted = trial % 4 == 1
        configured = trial % 2 != 0
        payload_last = rng.randrange(256)
        lines.append(f"idle({rng.randrange(2, 9)});\n")
        if not uninterrupted:
            lines.append("memory_running=0; idle(3);\n")
        if configured:
            lines.append(f"word(32'h00000161); idle({rng.randrange(1, 6)}); "
                         f"word(32'h{rng.getrandbits(24):06x}{payload_last:02x});\n")
        else:
            lines.append("word(32'h00000006);\n")
        if not uninterrupted:
            lines.append(f"idle({rng.randrange(10, 26)});\n")
            sample(1)
            lines.append("memory_running=1;\n")
        lines.append(f"idle({rng.randrange(74, 96)});\n")
        if configured:
            count += 16
            last = (0x61 << 8) | payload_last
        else:
            count += 8
            last = ((last << 8) | 6) & 65535
        sample(0)
    return "dword_interface", ["busy", "error", "S"], "".join(lines) + TAIL + BRIDGE_ENVIRONMENT, expected


def timer(index):
    rng = Random(SEEDS[index])
    lines = [HEADER, f"""
reg reset_n=0, read_request=0, write_request=0;
reg [4:0] address=0;
reg [31:0] write_data=0;
reg [3:0] strobe=0;
wire [31:0] read_data;
wire read_response,write_response,irq;
wire [34:0] obs={{irq,write_response,read_response,read_data}};
rvx_timer dut(.clock(clk),.reset_n(reset_n),.rw_address(address),.read_data(read_data),
 .read_request(read_request),.read_response(read_response),.write_data(write_data),
 .write_strobe(strobe),.write_request(write_request),.write_response(write_response),
 .timer_irq(irq));
task step(input bit r, input bit rd, input bit wr, input [4:0] a,
          input [31:0] data, input [3:0] mask); begin
  reset_n=r; read_request=rd; write_request=wr; address=a; write_data=data; strobe=mask;
  @(negedge clk); {OBS}
end endtask
initial begin
  repeat(2) @(negedge clk);
"""]
    expected = []
    counter = readback = enabled = 0
    compare = DOUBLE_MASK

    def sample(address=4, read=1, data=None, mask=15, reset=0):
        nonlocal counter, readback, enabled, compare
        write = data is not None
        lines.append(f"step({1-reset},{read},{int(write)},5'd{address},32'h{data or 0:08x},4'd{mask});\n")
        if reset:
            counter = readback = enabled = 0
            compare = DOUBLE_MASK
            expected.append(0)
            return
        irq = counter >= compare
        values = {0: enabled, 4: counter & WORD_MASK, 8: counter >> 32,
                  12: compare & WORD_MASK, 16: compare >> 32}
        if read:
            readback = values.get(address, 0)
        update = address if write and mask in (1, 3, 15) else None
        if update == 4:
            counter = (counter & (WORD_MASK << 32)) | data
        elif update == 8:
            counter = (data << 32) | (counter & WORD_MASK)
        else:
            counter = (counter + enabled) & DOUBLE_MASK
        if update == 0:
            enabled = data & 1
        elif update == 12:
            compare = (compare & (WORD_MASK << 32)) | data
        elif update == 16:
            compare = (data << 32) | (compare & WORD_MASK)
        expected.append((int(irq) << 34) | (int(write) << 33) | (read << 32) | readback)

    for trial in range((3, 6, 11)[index]):
        limit = rng.randrange(3, 12)
        sample(reset=1, data=rng.getrandbits(32))
        sample(address=16, data=0)
        sample(address=12, data=limit)
        sample(address=0, data=1)
        for _ in range(limit + 3):
            sample(address=rng.choice((12, 20, 24, 28)), data=limit)
        sample()
        sample(address=4, data=WORD_MASK - rng.randrange(4))
        sample(address=8, data=WORD_MASK)
        for _ in range(6):
            sample(address=rng.choice((4, 8, 12, 16, 20)),
                   data=rng.getrandbits(32), mask=rng.choice((0, 2, 7, 8, 10)))
        for _ in range(rng.randrange(14, 33)):
            address = rng.choice((0, 4, 8, 12, 16, 20, 28))
            data = rng.getrandbits(32) if rng.randrange(3) else None
            sample(address, rng.randrange(2), data, rng.choice((1, 3, 6, 15)))
    return "rvx_timer", ["timer_irq", "write_response", "read_response", "read_data"], "".join(lines) + TAIL, expected


BUILDERS = {"spi": spi, "decision": decision, "bridge": bridge, "timer": timer}


def selection():
    content = (HERE / "selection.json").read_bytes()
    if sha256(content).hexdigest() != SEAL:
        raise ValueError("Frozen case selection hash mismatch")
    return json.loads(content)


def git(repository, *args):
    return subprocess.check_output([
        "git", "--no-replace-objects", "-c", "protocol.allow=never", "-C", str(repository), *args
    ])


def blob(repository, rev, path):
    ref = f"{rev}:{path}"
    content = git(repository, "cat-file", "blob", ref)
    oid = sha1(f"blob {len(content)}\0".encode() + content, usedforsecurity=False).hexdigest()
    if git(repository, "rev-parse", ref).decode().strip() != oid:
        raise ValueError(f"Blob object ID mismatch for {ref}")
    return content, {"blob": oid, "sha256": sha256(content).hexdigest()}


def mirror(case, roots):
    for root in roots:
        candidate = root / case["repo"]
        if not candidate.is_dir():
            continue
        refs = subprocess.run([
            "git", "--no-replace-objects", "-c", "protocol.allow=never", "-C", str(candidate),
            "cat-file", "-e", case["tip"] + "^{commit}"
        ], capture_output=True)
        if refs.returncode == 0:
            return candidate
    raise ValueError(f"No supplied mirror contains {case['repo']} at its locked tip")


def generate(out, mirror_roots, checksums):
    out.mkdir(mode=0o700)
    (out / "export").mkdir()
    (out / "licenses").mkdir()
    projects, receipts, checks = {}, {}, {}
    for case in selection():
        uid = case["id"]
        repository = mirror(case, mirror_roots)
        project = {key: case[key] for key in ("kind", "repo", "parent", "fix", "paths")}
        if git(repository, "rev-parse", case["fix"] + "^1").decode().strip() != case["parent"]:
            raise ValueError("Parent revision differs from locked selection")
        if case["fix"].encode() not in git(repository, "rev-list", "--first-parent", case["tip"]).splitlines():
            raise ValueError("Fix is absent from the locked first-parent history")
        projects[uid] = project
        root = out / uid
        receipts[uid] = {"tip": case["tip"], "first_parent": case["parent"]}
        checks[uid] = {}
        for folder, revision in (("public", "parent"), ("private/rtl", "fix")):
            target = root / folder
            target.mkdir(mode=0o700, parents=True)
            receipts[uid][revision] = {}
            checks[uid][revision] = {}
            for path in case["paths"]:
                content, receipt = blob(repository, case[revision], path)
                (target / Path(path).name).write_bytes(content)
                receipts[uid][revision][path] = receipt
                checks[uid][revision][path] = receipt
        content, receipt = blob(repository, case["fix"], case["license"])
        (out / "licenses" / f"{uid}.txt").write_bytes(content)
        receipts[uid]["license"] = {"file": case["license"], "spdx": case["spdx"], **receipt}
        (root / "spec.md").write_text(SPECS[case["bench"]] + "\n")
        names = [Path(path).name for path in case["paths"]]
        headers = [name for name in names if name.endswith((".vh", ".svh"))]
        sources = [name for name in names if name not in headers]
        for index, split in enumerate(SPLITS):
            top, outputs, bench, expected = BUILDERS[case["bench"]](index)
            target = root / split
            target.mkdir(mode=0o700, exist_ok=True)
            (target / "bench.sv").write_text(bench)
            save(target / "case.json", dict(files=sources, headers=headers, top=top,
                 observe=outputs[0], outputs=outputs, expected=expected))
    save(out / "ids.json", list(projects))
    save(out / "export" / "projects.json", projects)
    save(out / "export" / "blobs.json", receipts)
    from tools.v112.fixtures.common import PREFLIGHT, verify_data
    for uid, revisions in checks.items():
        for rev, files in revisions.items():
            for name, note in files.items():
                item = out / uid / ('public' if rev == 'parent' else 'private/rtl') / Path(name).name
                note['bytes'] = item.stat().st_size
    if checks != json.loads((PREFLIGHT/'rb-blobs.json').read_bytes()):
        raise ValueError("Git source receipt drift")
    verify_data(out, 'rb')
    if checksums:
        save(checksums, checks)


def preflight(out, report_path):
    report = {}
    for case in selection():
        uid = case["id"]
        try:
            row = qualify(out / uid, observer=record, strict_replay=False)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            stderr = getattr(exc, "stderr", None)
            detail = stderr.decode(errors="replace") if isinstance(stderr, bytes) else str(stderr or exc)
            row = {"profile": "blocked", "error": type(exc).__name__, "detail": detail[-1000:]}
        row["seeds"] = dict(zip(SPLITS, SEEDS, strict=True))
        report[uid] = row
        with NamedTemporaryFile(mode="w", dir=report_path.parent, delete=False) as temp:
            json.dump(report, temp, indent=2)
            temp.write("\n")
        Path(temp.name).replace(report_path)
    return report


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("generate", "qualify"))
    parser.add_argument("--out", type=Path, default=HERE / "data")
    parser.add_argument("--mirror-root", type=Path, action="append", default=[])
    parser.add_argument("--checksums", type=Path)
    parser.add_argument("--report", type=Path, default=HERE / "qualification.json")
    args = parser.parse_args()
    if args.action == "generate":
        if not args.mirror_root:
            parser.error("generate requires at least one --mirror-root")
        generate(args.out, args.mirror_root, args.checksums)
        return
    result = preflight(args.out, args.report)
    print(f"Qualified {sum(row['profile'] != 'blocked' for row in result.values())}/{len(result)}.")
    if any(row["profile"] == "blocked" for row in result.values()):
        parser.exit(1)


if __name__ == "__main__":
    main()
