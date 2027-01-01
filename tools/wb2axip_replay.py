"""Prepare the WB2AXIP stream-master case from its pinned public CSV."""

import csv
import hashlib
import json
from pathlib import Path


CASE = "axi-stream-s2"
TOP = "xlnxstream_2018_3"
RTL = f"{TOP}.v"
BUGGY = f"{TOP}_bug_s2.v"
INPUTS = {
    RTL: "77b5424a27115161ab3c898c4b8bc2ea3677f4dfa5eeca55f4ec3e25f6cba781",
    BUGGY: "152d3ac4fc8f179efd16fbde4f72a7cda8c25a487ce04dc22211b238fa16a715",
    "tb.csv": "dc2abe39ef841b3e478d42af2f6592c5b9f75ef3fa1d6473ead2c6d40e1101a3",
}
SIGNALS = ("M_AXIS_ARESETN", "M_AXIS_TREADY", "M_AXIS_TVALID",
           "M_AXIS_TDATA", "M_AXIS_TSTRB", "M_AXIS_TLAST")
OUTPUTS = SIGNALS[2:]
HOLDOUT = Path(__file__).with_name("wb2axip_stream_holdout.sv").resolve()


def prepare(artifact, output):
    case = artifact / "benchmarks/fpga-debugging" / CASE
    output.mkdir()
    for name, digest in INPUTS.items():
        data = (case / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"WB2AXIP input digest mismatch: {name}")
        if name != "tb.csv":
            (output / name).write_bytes(data)
    with (case / "tb.csv").open(newline="") as stream:
        rows = csv.reader(stream, skipinitialspace=True)
        if tuple(next(rows)) != SIGNALS:
            raise ValueError("unexpected WB2AXIP CSV header")
        vectors = [tuple(map(int, row)) for row in rows]
    if vectors[0][:2] != (0, 0):
        raise ValueError("first CSV row must assert reset")
    # Row zero initializes the Verilog simulation; its pre-reset outputs are undefined.
    with (output / "tb.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(SIGNALS)
        writer.writerows(vectors[1:])
    (output / "tb.v").write_text(stimulus(vectors))
    return output


def stimulus(vectors, observe=False):
    drive = "\n".join(f"    step({reset}, {ready});" for reset, ready, *_ in vectors[1:])
    sample = ('$display("OBS %0d %b", index, observation);' if observe else
              '$fdisplay(trace, "%0d,%0d,%0d,%0d,%0d,%0d", '
              'rst_n, ready, M_AXIS_TVALID, M_AXIS_TDATA, M_AXIS_TSTRB, M_AXIS_TLAST);')
    return f"""module tb;
reg clk = 0, rst_n = 0, ready = 0;
wire M_AXIS_TVALID, M_AXIS_TLAST;
wire [31:0] M_AXIS_TDATA;
wire [3:0] M_AXIS_TSTRB;
wire [37:0] observation = {{M_AXIS_TVALID, M_AXIS_TDATA, M_AXIS_TSTRB, M_AXIS_TLAST}};
integer index = 0, trace;
{TOP} dut (.M_AXIS_ACLK(clk), .M_AXIS_ARESETN(rst_n), .M_AXIS_TREADY(ready),
  .M_AXIS_TVALID(M_AXIS_TVALID), .M_AXIS_TDATA(M_AXIS_TDATA),
  .M_AXIS_TSTRB(M_AXIS_TSTRB), .M_AXIS_TLAST(M_AXIS_TLAST));
task step(input reg r, input reg y);
begin
    rst_n = r; ready = y;
    #5;
    {sample}
    index = index + 1;
    clk = 1; #5; clk = 0;
end
endtask
initial begin
    trace = $fopen("output.txt", "w");
    $fdisplay(trace, "{",".join(SIGNALS)}");
    #5; clk = 1; #5; clk = 0;
{drive}
    $fclose(trace); $finish(0);
end
endmodule
"""


def write_packet(case, output, source):
    with (case / "tb.csv").open(newline="") as stream:
        rows = csv.reader(stream)
        next(rows)
        vectors = [(0, 0, 0, 0, 15, 0)] + [tuple(map(int, row)) for row in rows]
    expected = [
        (valid << 37) | (data << 5) | (strb << 1) | last
        for _, _, valid, data, strb, last in vectors[1:]
    ]
    output.mkdir()
    (output / RTL).write_bytes(source.read_bytes())
    (output / "bench.sv").write_text(stimulus(vectors, observe=True))
    (output / "case.json").write_text(json.dumps({
        "top": TOP, "observe": OUTPUTS[0], "outputs": list(OUTPUTS),
        "files": [RTL], "expected": expected,
    }))
