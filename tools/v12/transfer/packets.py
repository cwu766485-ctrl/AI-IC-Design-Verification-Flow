"""Build only the public side of a synthetic challenge packet."""
import json
import re
from pathlib import Path

from runtime.phase16 import digest


def seal(root, rtl, top, seed, failure, *, checker=None, spec=None, wave=None, bindings=None):
    (root / "source").mkdir(parents=True)
    (root / "source/unit.sv").write_text(rtl)
    (root / "failure.log").write_text(failure + "\n")
    if checker:
        (root / "source/monitor.sv").write_text(checker)
    if spec:
        (root / "design_spec.md").write_text(spec + "\n")
    argv = ["vcs", "unit.sv"]  # compile manifest grammar; pyslang does the elaboration
    config = {"compile": {"argv": argv, "top": top, "rtl_files": ["unit.sv"]},
              "signals": [top + "." + seed], "ranking_mode": "R11", "evidence_mode": "E5"}
    if wave:
        # Remove the simulator wall-clock header only. Preserve all value changes.
        data = Path(wave).read_bytes()
        data = re.sub(rb"\A\$date\s+.*?\$end", b"$date synthetic $end", data, count=1, flags=re.S)
        (root / "trace.vcd").write_bytes(data)
        config.update(waveform={"path": "trace.vcd", "domains": {"s": {"signal": "tb.dut.clk"}}},
                      aliases={name: "tb.dut." + name.rpartition(".")[2]
                               for name in [*bindings["signals"].values(), top + ".clk"]},
                      role_map=bindings)
    (root / "config.json").write_text(json.dumps(config, sort_keys=True))
    inputs = {p.relative_to(root).as_posix(): digest(p) for p in sorted(root.rglob("*")) if p.is_file()}
    (root / "challenge.json").write_text(json.dumps({"inputs": inputs, "commands": [argv]}, sort_keys=True))
    return config


def static_packet(root, *, rtl, top, seed, request, wait, message):
    """Expose an instrumented monitor, never a testbench, reference or fault line.

    The typed timeout and the two public interface roles are additional
    observations. A historical unstructured timeout need not supply either.
    """
    if "\n" in message or "\r" in message:
        raise ValueError("failure must be single line")
    checker = f"""module monitor;
{top} dut();
integer elapsed = 0;
initial begin
  @(posedge dut.{request});
  while (dut.{wait}) begin
    #1; elapsed = elapsed + 1;
    if (elapsed >= 100) $error("wait expired");
  end
end
endmodule
"""
    line = next(i for i, s in enumerate(checker.splitlines(), 1) if "$error" in s)
    return seal(root, rtl, top, seed, f"UVM_ERROR monitor.sv({line}) @ 100 ns: env [TIMEOUT] {message}",
                checker=checker)
