"""Separate capacity check with a large observable cone, excluded from challenge means."""


def stress_case(n):
    # Parallel telemetry branches behind one status port. Arbitration and
    # progress belong to a separate, explicitly monitored state machine.
    names = [f"w{i}" for i in range(n)]
    branches = "\n".join(f"wire {name};\nassign {name} = payload[{i}] & gate;" for i, name in enumerate(names))
    rtl = f"""module pipeline(input clk, input issue, input gate, input clear,
input [{n-1}:0] payload, output report, output reg busy);
{branches}
assign report = ^{{{','.join(names)}}};
always @(posedge clk) begin
  if (clear) busy <= 0;
  else if (issue) busy <= 1;
  else if (gate) busy <= 1;
end
endmodule
"""
    target = next(i for i, s in enumerate(rtl.splitlines(), 1) if "if (gate)" in s)
    bench = f"""module tb;
reg clk, issue, gate, clear; wire busy, report;
pipeline dut(clk, issue, gate, clear, {n}'d0, report, busy);
initial begin
  clk=0; issue=0; gate=0; clear=1; #5; clk=1; #5;
  clk=0; issue=1; clear=0; #5; clk=1; #5;
  clk=0; issue=0; gate=1; #5; clk=1; #5;
  if (busy === 1) $display("STUCK"); else if (busy === 0) $display("EXIT");
  $finish(0);
end
endmodule
"""
    return dict(top="pipeline", rtl=rtl, request="issue", wait="busy", seed="report",
                target=target, corrected=rtl.replace("if (gate) busy <= 1", "if (gate) busy <= 0"),
                stimulus=bench, message="No response within deadline", family="stress", variant="plain", pair=str(n))
