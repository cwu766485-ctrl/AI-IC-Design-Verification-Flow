"""Post-freeze RTL transfer corpus. Keep this module on the evaluator side.

The semantic sample is a family, then a design, never an identifier variant.
Only the faulty RTL, interface and symptom are public. Each oracle comprises
one replacement line and a bounded, self-checking request/response scenario.
"""
import random
import re


MESSAGES = (
    "Timeout waiting for the operation to finish",
    "The transaction timed out",
    "Deadline expired with an outstanding operation",
    "No response within the permitted interval",
    "Operation did not finish in the allotted time",
    "等待操作完成时超时",
)
TB = """module tb;
  logic clk, reset, request;
  wire pending, monitor;
  engine dut(clk, reset, request, pending, monitor);
  always #5 clk = ~clk;
  initial begin
    clk = 0;
    reset = 1;
    request = 0;
    repeat (2) @(negedge clk);
    if (pending !== 1'b0) begin $display("INVALID"); $finish(0); end
    reset = 0;
    request = 1;
    @(negedge clk);
    request = 0;
    if (pending !== 1'b1) begin $display("INVALID"); $finish(0); end
    repeat (40) begin
      @(negedge clk);
      if (pending === 1'b0) begin $display("EXIT"); $finish(0); end
      if (pending !== 1'b1) begin $display("INVALID"); $finish(0); end
    end
    $display("STUCK");
    $finish(0);
  end
endmodule
"""
CELL = """module locker(input logic tick, flush, take, retire, output logic locked);
  always @(posedge tick)
    if (flush) locked <= 0;
    else if (take) locked <= 1;
    else if (retire) locked <= 0;
endmodule
"""
# Fault and correction are delimited in the template only. Neither the label
# nor any special syntax appears in the generated public source.
FAMILIES = ("pipeline", "credit", "sequencer", "join", "banks", "fifo", "arbiter", "ram")


def _logic(family, n, i):
    if family == "pipeline":
        stages = [f"    pipe[{k}] <= pipe[{k-1}];" for k in range(1, n)]
        stages[i-1] = f"    pipe[{i}] <= {{|pipe[{i-1}] | pipe[{i}]|:pipe[{i-1}]|}};"
        return f"""logic [{n-1}:0] pipe;
always @(posedge clk)
  if (reset) pipe <= 0;
  else begin
    pipe[0] <= request;
{chr(10).join(stages)}
  end
assign pending = |pipe;"""
    if family == "credit":
        stride = 1 + i % 3
        return f"""logic [{(stride*n).bit_length()-1}:0] remaining;
wire can_retire;
assign can_retire = remaining {{|>|:>=|}} {stride};
always @(posedge clk)
  if (reset) remaining <= 0;
  else if (request) remaining <= {stride*n};
  else if (can_retire) remaining <= remaining - {stride};
assign pending = remaining != 0;"""
    if family == "sequencer":
        transitions = [f"      {k}: state <= {k+1};" for k in range(1, n)]
        transitions[i-1] = f"      {i}: state <= {{|{i-1 if i>1 else 1}|:{i+1}|}};"
        return f"""logic [{n.bit_length()-1}:0] state;
always @(posedge clk)
  if (reset) state <= 0;
  else
    case (state)
      0: if (request) state <= 1;
{chr(10).join(transitions)}
      default: state <= 0;
    endcase
assign pending = |state;"""
    if family == "join":
        updates = [f"    if (pulse[{k}]) outstanding[{k}] <= 0;" for k in range(n)]
        updates[i] = f"    if (pulse[{i}]) outstanding[{i}] <= {{|1|:0|}};"
        return f"""logic [{n-1}:0] outstanding, pulse;
always @(posedge clk)
  if (reset) begin
    outstanding <= 0;
    pulse <= 0;
  end else if (request) begin
    outstanding <= {n}'d{2**n-1};
    pulse <= 1;
  end else begin
    pulse <= pulse << 1;
{chr(10).join(updates)}
  end
assign pending = |outstanding;"""
    if family == "banks":
        instances = [f"locker u{k}(clk, reset, issued[{k}], retire[{k}], held[{k}]);"
                     for k in range(n)]
        ack = [f"assign retire[{k}] = delayed[{k}];" for k in range(n)]
        ack[i] = f"assign retire[{i}] = delayed[{{|{(i+1)%n}|:{i}|}}];"
        return f"""wire [{n-1}:0] issued, retire, held;
logic [{n-1}:0] delayed;
assign issued = request ? {n}'d{1<<i} : 0;
always @(posedge clk)
  if (reset) delayed <= 0;
  else delayed <= issued;
{chr(10).join(ack)}
{chr(10).join(instances)}
assign pending = |held;"""
    if family == "fifo":
        return f"""logic [{n-1}:0] head, tail;
wire enable;
assign enable = head {{|==|:!=|}} tail;
always @(posedge clk)
  if (reset) begin
    head <= 0;
    tail <= 0;
  end else if (request) tail <= tail + {i};
  else if (enable) head <= head + {i};
assign pending = |(head ^ tail);"""
    if family == "arbiter":
        return f"""logic [{n-1}:0] valid, turn;
wire grant;
assign grant = {{|&|:| |}}(turn & valid);
always @(posedge clk)
  if (reset) begin
    valid <= 0;
    turn <= 1;
  end else begin
    turn <= {{turn[{n-2}:0], turn[{n-1}]}};
    if (request) valid <= {n}'d{1<<i};
    else if (grant) valid <= valid & ~turn;
  end
assign pending = |valid;"""
    if family == "ram":
        clear = [f"    slots[{k}] <= 0;" for k in range(n)]
        return f"""logic slots [0:{n-1}];
logic [{(n-1).bit_length()-1}:0] index;
logic writeback;
always @(posedge clk)
  if (reset) begin
{chr(10).join(clear)}
    index <= 0;
    writeback <= 0;
  end else begin
    writeback <= request;
    if (request) begin
      slots[{i}] <= 1;
      index <= {i};
    end else if (writeback) slots[{{|index - 1|:index|}}] <= 0;
  end
assign pending = slots[{i}];"""
    raise ValueError("unknown circuit family")


def _monitor(depth, connected):
    rows = [f"  sample{k} <= reset ? 0 : sample{k-1};" for k in range(1, depth)]
    return f"""logic {', '.join(f'sample{k}' for k in range(depth))};
always @(posedge clk) begin
  sample0 <= reset ? 0 : request;
{chr(10).join(rows)}
end
assign monitor = sample{depth-1} ^ {'pending' if connected else 'sample0'};"""


_IDENTIFIER = re.compile(r"(?<![\w'])[A-Za-z_]\w*")
_KEYWORDS = set("module endmodule logic input output wire always posedge if else "
                "begin end assign case endcase default".split())


def _variants(rng, template):
    # Leave literal tokens and the external testbench entry point untouched.
    prefix, marker = template.split("{|")
    defective, patch = marker.split("|:")
    correct, suffix = patch.split("|}")
    rtl, fixed = prefix + defective + suffix, prefix + correct + suffix
    names = sorted(set(_IDENTIFIER.findall(rtl)) - _KEYWORDS)
    fresh = rng.sample(range(10**8), len(names))
    for variant, mapping in (("plain", {}), ("renamed", dict(zip(names, (f"p{x}" for x in fresh))))):
        def rename(text):
            return _IDENTIFIER.sub(lambda m: mapping.get(m[0], m[0]), text)

        yield dict(variant=variant, rtl=rename(rtl), corrected=rename(fixed), stimulus=rename(TB),
                   target=prefix.count("\n") + 1, request=rename("request"), wait=rename("pending"),
                   top=rename("engine"), seed=rename("monitor"))


def cases(seed: int):
    """Generate 96 one-line mutations and their 96 alpha-renamed controls."""
    rng = random.Random(seed)
    for family in FAMILIES:
        for index in range(12):
            n = index + 3
            i = rng.randrange(1, n)
            parts = [_logic(family, n, i), _monitor(rng.randrange(6, 14), index % 2 == 0)]
            rng.shuffle(parts)
            source = ("module engine(input logic clk, reset, request, output logic pending, monitor);\n"
                      + "\n".join(parts) + "\nendmodule\n" + (CELL if family == "banks" else ""))
            message = MESSAGES[index % len(MESSAGES)]
            for row in _variants(rng, source):
                yield dict(row, family=family, pair=f"{family}-{index}", message=message)
