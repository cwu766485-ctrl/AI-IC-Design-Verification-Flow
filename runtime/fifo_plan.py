"""Public contract, elaborated bindings and deterministic synchronous FIFO plans."""

import hashlib
import json
import re
from collections import deque
from itertools import product

from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.rtl_ast import compile_rtl, source_span

MAX_RTL_BYTES = 32_768
PORTS = ("clock", "reset", "push", "pop", "data_in", "data_out", "full", "empty")
TAPS = ("wr_ptr", "rd_ptr", "occupancy")
OBSERVED = ("full", "empty", "data_out", *TAPS)
CONTRACT_FIELDS = {
    "top", "width", "depth", "clock_edge", "reset", "data", "full_policy",
    "empty_policy", "pointer_policy", "ports", "storage", "taps",
}


class UnsupportedFIFO(ValueError):
    """The input is outside the public FIFO profile or has ambiguous bindings."""


def json_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def load_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"duplicate JSON key: {key}")
            result[key] = value
        return result

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def require(condition, message):
    if not condition:
        raise UnsupportedFIFO(message)


def require_rtl(rtl):
    require(isinstance(rtl, str) and 0 < len(rtl.encode()) <= MAX_RTL_BYTES,
            f"expected 1 to {MAX_RTL_BYTES} bytes of SystemVerilog")
    # This profile uses one self-contained module and ordinary RTL expressions.
    source = re.sub(r"/\*.*?\*/|//[^\n]*", " ", rtl, flags=re.S)
    require(not re.search(r'[`$"\\]', source),
            "preprocessor directives, system calls, strings and escaped identifiers are unsupported")


def validate_contract(spec):
    require(isinstance(spec, dict) and spec.keys() == CONTRACT_FIELDS, "invalid contract fields")
    for field, minimum, maximum in (("depth", 2, 256), ("width", 1, 64)):
        require(type(spec[field]) is int and minimum <= spec[field] <= maximum,
                f"{field} must be between {minimum} and {maximum}")
    choices = {
        "clock_edge": ("posedge",), "reset": ("sync-high",), "data": ("show-ahead",),
        "pointer_policy": ("advance-on-accept",), "full_policy": ("replace", "pop-only"),
        "empty_policy": ("bypass", "leave-one"),
    }
    for field, allowed in choices.items():
        require(spec[field] in allowed, f"unsupported {field}")
    ports, taps = spec["ports"], spec["taps"]
    require(isinstance(ports, dict) and ports.keys() == set(PORTS), "invalid port role mapping")
    require(isinstance(taps, dict) and taps.keys() <= set(TAPS), "invalid optional tap mapping")
    names = [spec["top"], spec["storage"], *ports.values(), *taps.values()]
    require(all(isinstance(name, str) and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name)
                for name in names), "bindings require simple SystemVerilog identifiers")
    require(len(set(names)) == len(names), "duplicate binding")


def _vector(data_type, width):
    return (data_type.isSimpleBitVector and data_type.isFourState and not data_type.isSigned
            and data_type.bitWidth == width)


def _direct_signal(expression, symbol):
    return expression.kind.name == "NamedValue" and expression.symbol == symbol


def _clock_and_reset(proc, clock, reset):
    require(proc.procedureKind.name in ("Always", "AlwaysFF") and proc.body.kind.name == "Timed",
            "expected a clocked process")
    event = proc.body.timing
    require(event.kind.name == "SignalEvent" and event.edge.name == "PosEdge"
            and event.iffCondition is None and _direct_signal(event.expr, clock),
            "expected a single rising edge of the mapped clock")
    statement = proc.body.stmt
    while statement.kind.name == "Block":
        statement = statement.body
    require(statement.kind.name == "Conditional" and statement.ifFalse is not None
            and len(statement.conditions) == 1 and statement.conditions[0].pattern is None
            and _direct_signal(statement.conditions[0].expr, reset),
            "expected a leading synchronous active-high reset and an else branch")
    supported = {"Block", "List", "Conditional", "Case", "ExpressionStatement", "Empty"}

    from pyslang.ast import Statement

    def visit(node):
        if isinstance(node, Statement):
            require(node.kind.name in supported, "unsupported clocked statement")
            if node.kind.name == "Block":
                require(node.blockKind.name == "Sequential", "expected a sequential statement block")

    statement.visit(visit)


def elaborate(root, spec):
    """Use the V2.4 pyslang adapter on dut.sv and validate explicit bindings."""
    manifest = CompileManifest.from_vcs(root, ["dut.sv"], spec["top"], rtl_files=["dut.sv"])
    driver, compilation, summary = compile_rtl(root, manifest)
    if summary["errors"]:
        return summary
    require(len(driver.syntaxTrees) == 1, "expected one source")
    tree = driver.syntaxTrees[0]
    require(tree.root.kind.name == "ModuleDeclaration" or (
        tree.root.kind.name == "CompilationUnit" and len(tree.root.members) == 1
        and tree.root.members[0].kind.name == "ModuleDeclaration"), "expected one module declaration")
    instances = compilation.getRoot().topInstances
    require(len(instances) == 1 and instances[0].name == spec["top"], "ambiguous elaborated top")
    body = instances[0].body
    ports = {port.name: port for port in body.portList}
    require(ports.keys() == set(spec["ports"].values()), "mapped ports do not match elaborated ports")
    bindings = {}
    for role, name in spec["ports"].items():
        port = ports[name]
        direction = "Out" if role in ("data_out", "full", "empty") else "In"
        width = spec["width"] if role in ("data_in", "data_out") else 1
        require(port.direction.name == direction and _vector(port.type, width),
                f"port {role} ({name}) must be {direction} with unsigned four-state width {width}")
        bindings[role] = {"name": name, "direction": direction, "width": width,
                          "location": source_span(driver.sourceManager, root, port)}

    allowed = {"Port", "Net", "Variable", "Parameter", "ContinuousAssign", "ProceduralBlock"}
    require(all(member.kind.name in allowed for member in body),
            "unsupported module member (expected flat synchronous RTL)")
    processes = [member for member in body if member.kind.name == "ProceduralBlock"]
    require(processes, "no clocked state, or unsupported RTL structure")
    for proc in processes:
        _clock_and_reset(proc, ports[spec["ports"]["clock"]].internalSymbol,
                         ports[spec["ports"]["reset"]].internalSymbol)

    storage = body.find(spec["storage"])
    depth = spec["depth"]
    require(storage is not None and storage.kind.name == "Variable", "storage binding must be a variable")
    storage_type = storage.type.canonicalType
    require(storage_type.kind.name == "FixedSizeUnpackedArrayType"
            and storage_type.fixedRange.lower == 0 and storage_type.fixedRange.width == depth
            and _vector(storage_type.elementType, spec["width"]),
            "storage must be a zero-based unpacked array with the declared depth and word width")

    taps = {}
    for role, name in spec["taps"].items():
        tap = body.find(name)
        width = depth.bit_length() if role == "occupancy" else (depth - 1).bit_length()
        require(tap is not None and tap.kind.name in ("Net", "Variable") and _vector(tap.type, width),
                f"tap {role} ({name}) must have unsigned four-state width {width}")
        taps[role] = {"name": name, "width": width,
                      "location": source_span(driver.sourceManager, root, tap)}

    summary["bindings"] = {
        "ports": bindings, "storage": {"name": storage.name, "depth": depth, "width": spec["width"],
                                       "location": source_span(driver.sourceManager, root, storage)},
        "clock_edge": spec["clock_edge"], "reset": spec["reset"],
        "clocked_processes": len(processes), "taps": taps,
        "undeclared_taps": [role for role in TAPS if role not in taps],
    }
    return summary


def build_plan(spec, strategy="compact"):
    """Deterministic queue oracle and obligation witnesses, indexed by pre-edge cycle."""
    validate_contract(spec)
    require(strategy in ("isolated", "compact"), "unsupported plan strategy")
    depth = spec["depth"]
    queue = deque()
    wp = rp = offered = 0
    rows = []
    witnesses = {}

    def step(reset=0, push=0, pop=0):
        nonlocal wp, rp, offered
        cycle = len(rows)
        size = len(queue)
        # Introduce a different word on consecutive writes, even on one-bit FIFOs.
        data_in = (offered * 37 + 11) % (1 << spec["width"])
        offered += push
        write = int(not reset and push and (size < depth or pop and spec["full_policy"] == "replace"))
        read = int(not reset and pop and (size > 0 or push and spec["empty_policy"] == "bypass"))
        expected = {
            "full": int(size == depth), "empty": int(size == 0),
            "data_out": queue[0] if size else data_in if read else None,
            "wr_ptr": wp, "rd_ptr": rp, "occupancy": size,
        }
        if cycle == 0:
            expected = dict.fromkeys(OBSERVED)
        for role in TAPS:
            if role not in spec["taps"]:
                expected[role] = None
        rows.append({
            "cycle": cycle, "reset": reset, "push": push, "pop": pop, "data_in": data_in,
            "accepted_push": write, "accepted_pop": read, "expected": expected,
        })
        if reset:
            queue.clear()
            wp = rp = 0
        else:
            if write:
                queue.append(data_in)
            if read:
                queue.popleft()
            wp, rp = (wp + write) % depth, (rp + read) % depth
        return cycle

    def witness(name, first, last):
        witnesses[name] = list(range(first, last + 1))

    step(reset=1)
    for state, size in (("empty", 0), ("middle", 1), ("full", depth)):
        for push, pop in product(range(2), repeat=2):
            if strategy == "isolated":
                step(reset=1)
            while len(queue) < size:
                step(push=1)
            while len(queue) > size:
                step(pop=1)
            first = step(push=push, pop=pop)
            # Check the immediate transition and any remaining word on show-ahead.
            witness(f"cross/{state}/{push}{pop}", first, first + 1)

    step(reset=1)
    first = step(push=1, pop=1)
    step(pop=1)
    witness("empty-priority/" + spec["empty_policy"], first, step())

    step(reset=1)
    first = len(rows)
    for _ in range(depth):
        step(push=1)
    step(push=1, pop=1)
    for _ in range(depth):
        step(pop=1)
    last = step()
    witness("full-priority/" + spec["full_policy"], first, last)
    witness("payload-order", first, last)

    first = len(rows)
    for _ in range(depth + 1):
        step(push=1)
        step(pop=1)
    last = step()
    witness("pointer-wrap", first, last)
    if depth & (depth - 1):
        witness("non-power-of-two-wrap", first, last)

    step(push=1)
    first = step(reset=1, push=1, pop=1)
    witness("reset-with-pending-data", first, step(pop=1))
    step()
    return {"version": 1, "strategy": strategy, "public_contract_sha256": sha256(json_bytes(spec)),
            "coverage_obligations": witnesses, "cycles": rows}


def render_bench(spec, plan):
    width = spec["width"]
    output_roles = ("full", "empty", "data_out", *TAPS)
    signals = [f"dut.{spec['taps'][role]}" if role in spec["taps"] else
               "1'bx" if role in TAPS else f"tb_{role}" for role in output_roles]
    connections = ", ".join(f".{spec['ports'][role]}(tb_{role})" for role in PORTS)
    calls = "\n".join(
        f"    tick({row['cycle']}, {row['reset']}, {row['push']}, {row['pop']}, "
        f"{width}'h{row['data_in']:x});" for row in plan["cycles"]
    )
    return f"""\x60timescale 1ns/1ps
module aic_fifo_tb;
  reg tb_clock, tb_reset, tb_push, tb_pop;
  reg [{width - 1}:0] tb_data_in;
  wire [{width - 1}:0] tb_data_out;
  wire tb_full, tb_empty;
  {spec['top']} dut ({connections});
  task tick(input integer cycle, input reg rst, push, pop,
            input reg [{width - 1}:0] data);
    begin
      tb_reset = rst;
      tb_push = push;
      tb_pop = pop;
      tb_data_in = data;
      #4 $display("AIC_FIFO %0d %b %b %b %b %b %b", cycle, {", ".join(signals)});
      #1 tb_clock = 1;
      #5 tb_clock = 0;
    end
  endtask
  initial begin
    tb_clock = 0;
{calls}
    $finish;
  end
endmodule
"""
