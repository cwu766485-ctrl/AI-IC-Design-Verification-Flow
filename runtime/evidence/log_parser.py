"""Recognize UVM, VCS, assertion, transaction and simulation summary records."""
import re
from decimal import Decimal

UVM = re.compile(r"^(UVM_INFO|UVM_WARNING|UVM_ERROR|UVM_FATAL)\s+(.+?)\((\d+)\)\s+@\s*([\d.]+)\s*(fs|ps|ns|us|ms|s)?\s*:\s*(.*?)\s+\[([^]]+)\]\s*(.*)$")
VCS = re.compile(r'^(Fatal|Error|Warning|Assertion[^:]*):\s*"([^"]+)",\s*(\d+):\s*(.*?)(?:at time\s+([\d.]+)\s*(fs|ps|ns|us|ms|s))?\s*$',
                 re.IGNORECASE)
UVM_NO_LOC = re.compile(r"^(UVM_INFO|UVM_WARNING|UVM_ERROR|UVM_FATAL)\s+@\s*([\d.]+)\s*(fs|ps|ns|us|ms|s)?\s*:\s*(.*?)\s+\[([^]]+)\]\s*(.*)$")
UNIT_NS = {"fs": "0.000001", "ps": "0.001", "ns": "1", "us": "1000", "ms": "1000000", "s": "1000000000"}


def parse(lines, uvm_time_unit=None):
    if uvm_time_unit is not None and uvm_time_unit not in UNIT_NS:
        raise ValueError("invalid UVM timestamp unit")
    records = []
    index = 0
    while index < len(lines):
        line = lines[index]
        row = {"start_line": index + 1, "end_line": index + 1, "source": None,
               "line": None, "time_ns": None, "clock_domain": None, "cycle": None,
               "severity": None, "tag": None, "message": line.strip()}
        match = UVM.match(line)
        if match:
            severity, source, number, time, unit, scope, tag, message = match.groups()
            row.update(severity=severity, source=source, line=int(number),
                       scope=scope, tag=tag, message=message)
            unit = unit or uvm_time_unit
        elif match := UVM_NO_LOC.match(line):
            severity, time, unit, scope, tag, message = match.groups()
            row.update(severity=severity, scope=scope, tag=tag, message=message)
            unit = unit or uvm_time_unit
        else:
            match = VCS.match(line)
            if match:
                severity, source, number, message, time, unit = match.groups()
                row.update(severity=severity.upper(), source=source, line=int(number), message=message)
                if index + 1 < len(lines) and not lines[index+1].startswith(("$finish", "Time:", "UVM_", "Fatal:", "Error:")):
                    index += 1
                    row["end_line"] = index + 1
                    row["message"] += "\n" + lines[index].strip()
            else:
                time = unit = None
                if re.match(r"^UVM_(INFO|WARNING|ERROR|FATAL)\s*:\s*\d+", line):
                    row.update(severity="SUMMARY", tag=line.split(":")[0].strip())
                elif re.match(r"^\[.*\]\s+\d+\s*$", line):
                    row.update(severity="SUMMARY", tag=line.split("]")[0] + "]")
                elif re.search(r"\b(?:SUMMARY|Simulation Report|CPU Time|Time:|\$finish)\b", line, re.I) or "_SUMMARY" in line:
                    row.update(severity="SUMMARY", tag=line.split()[0])
                elif re.match(r"^(?:UVM_ERROR|UVM_FATAL|Error[-:]|Fatal[: ]|Assertion.*(?:fail|violat))", line, re.I):
                    row.update(severity="ERROR")
                elif re.search(r"\b(?:assertion.*(?:fail|violat)|mismatch|fatal|failed|timed out|timeout)\b", line, re.I):
                    row.update(severity="ERROR")
                elif re.match(r"^(Warning|Warning-)", line, re.I):
                    row.update(severity="WARNING")
                elif re.match(r"^(?:Compiling|Parsing|Chronologic|Compiler version)", line):
                    row.update(severity="COMPILE")
                elif re.match(r"^[A-Z][A-Z0-9_]+:", line):
                    row.update(severity="INFO", tag=line.split(":")[0])
        if time is not None and unit in UNIT_NS:
            row["time_ns"] = float(Decimal(time) * Decimal(UNIT_NS[unit]))
        records.append(row)
        index += 1
    return records
