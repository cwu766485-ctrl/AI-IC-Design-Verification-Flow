"""Synthetic, executable read-drain scenarios. Never imported by prediction."""
import random
import re

from tools.v12.transfer.packets import seal
from tools.v12.transfer.simulate import run_sv

# Scenario order is independent of trace inspection. Scalars are sampled pre-edge.
RULE = "All read responses shall return before completion."
REPHRASED = "The controller must wait for every read reply prior to completion."
PERMITTED = "A controller may complete with outstanding reads."
EXCEPTION = RULE[:-1] + " unless cancellation is confirmed."
SCENARIOS = (
    ("live", "reset accept done", RULE, "VIOLATION"),
    ("reworded", "reset accept done", REPHRASED, "VIOLATION"),
    ("two_live", "reset accept another idle done", RULE, "VIOLATION"),
    ("partial", "reset accept another return+done", REPHRASED, "VIOLATION"),
    ("reuse", "reset accept return accept done", RULE, "VIOLATION"),
    ("other_cancelled", "reset accept another cancel done", EXCEPTION, "VIOLATION"),
    ("retired", "reset accept return done", RULE, "NO_VIOLATION"),
    ("same_edge", "reset accept return+done", RULE, "NO_VIOLATION"),
    ("reset_epoch", "reset accept reset done", RULE, "NO_VIOLATION"),
    ("cancelled", "reset accept cancel done", EXCEPTION, "NO_VIOLATION"),
    ("overlap", "reset accept accept done", RULE, "INSUFFICIENT"),
    ("no_reset", "idle accept done", RULE, "INSUFFICIENT"),
    ("x_id", "reset unknown done", RULE, "INSUFFICIENT"),
    ("permission", "reset accept done", PERMITTED, "UNBOUND"),
    ("conflict", "reset accept done", RULE + " " + PERMITTED, "UNBOUND"),
    ("qualifier", "reset accept done", RULE[:-1] + " if logging is enabled.", "UNBOUND"),
)
ROLES = ("reset", "accept", "accept_id", "retire", "retire_id", "cancel", "cancel_id", "complete")
RTL = """module reader(input wire clk, reset, accept, retire, cancel, finish,
  input wire [2:0] accept_id, retire_id, cancel_id, output wire complete);
reg [7:0] live;
always @(posedge clk) begin
  if (reset) live <= 0;
  else begin
    if (accept) live[accept_id] <= 1;
    if (retire) live[retire_id] <= 0;
    if (cancel) live[cancel_id] <= 0;
  end
end
assign complete = finish && !reset;
endmodule
"""


def scenario(kind, seed, index, out, sim):
    label, actions, spec, truth = SCENARIOS[kind]
    rng = random.Random(seed + index)
    a, b = rng.sample(range(8), 2)
    names = dict(zip(ROLES, [f"p{v}" for v in rng.sample(range(100, 999), len(ROLES))]))
    rtl = re.sub(r"\b\w+\b", lambda m: names.get(m[0], m[0]), RTL)
    connections = ", ".join(f".{name}({role})" for role, name in names.items())
    bench = f"""`timescale 1ns/1ps
module tb;
reg clk, reset, accept, retire, cancel, finish;
reg [2:0] accept_id, retire_id, cancel_id;
wire complete;
reader dut(.clk(clk), .finish(finish), {connections});
initial begin
  $dumpfile("trace.vcd"); $dumpvars(0, dut); clk=0;
"""
    steps = actions.split()
    # Vary the interval to the final completion without changing the truth.
    steps[-1:-1] = ["idle"] * index
    for step in steps:
        events = set(step.split("+"))
        flags = ["reset" in events, bool(events & {"accept", "another", "unknown"}),
                 "return" in events, "cancel" in events, "done" in events]
        aid = "3'bx" if "unknown" in events else str(b if "another" in events else a)
        bits = "".join(str(int(v)) for v in flags)
        bench += f"  {{reset,accept,retire,cancel,finish}}=5'b{bits}; accept_id={aid}; retire_id={a}; cancel_id={a};\n"
        bench += "  #5; clk=1; #5; clk=0;\n"
    bench += '  if(complete !== 1) $fatal(1); $display("OBSERVED"); $finish(0); end\nendmodule\n'
    result = run_sv(rtl, bench, sim)
    if not result["ok"] or result["stdout"].splitlines()[-1:] != ["OBSERVED"]:
        raise ValueError("dynamic simulation failed: " + result["error"])
    bindings = {"signals": {r: "reader." + n for r, n in names.items()},
                "interface": "read", "domain": "s", "reset_active": "1"}
    failure = f"UVM_ERROR @ {10*len(steps)-5} ns: env [CHECK] completion observed"
    seal(out, rtl, "reader", names["complete"], failure, spec=spec, wave=sim / "trace.vcd", bindings=bindings)
    return {"scenario": label, "truth": truth, "version": result["version"]}
