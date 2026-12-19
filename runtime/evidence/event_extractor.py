"""Classify parsed log records without inferring a clock period."""
import re


def extract(records, clock_edges=None):
    for number, row in enumerate(records, 1):
        row = dict(row, event_id=f"EVT_{number:06d}")
        message = row["message"]
        severity = row["severity"]
        if severity == "SUMMARY" or (row["tag"] and "SUMMARY" in row["tag"]):
            kind = "SUMMARY"
        elif severity in {"UVM_ERROR", "UVM_FATAL", "ERROR", "FATAL"} or (severity and severity.startswith("ASSERTION")):
            if re.search(r"mismatch|expected.*actual", message + " " + (row["tag"] or ""), re.I):
                kind = "SCOREBOARD_MISMATCH"
            elif re.search(r"assertion", message + " " + severity, re.I):
                kind = "ASSERTION_FAILURE"
            else:
                kind = "FAILURE"
        elif severity in {"UVM_WARNING", "WARNING"}:
            kind = "WARNING"
        elif severity == "COMPILE":
            kind = "COMPILE"
        elif severity:
            kind = "TRANSACTION"
        else:
            kind = "OTHER"
        row["event_type"] = kind
        for key, pattern in (("expected", r"\b(?:expected|exp)\s*[=:]\s*([^\s,;]+)"),
                             ("actual", r"\b(?:actual|act|observed|got)\s*[=:]\s*([^\s,;]+)")):
            match = re.search(pattern, message, re.I)
            row[key] = match[1] if match else None
        # Explicit signal annotations are reliable. General prose is not.
        row["related_signals"] = re.findall(r"\bsignal\s*[=:]\s*([\w.\[\]:]+)", message)
        if clock_edges and row["time_ns"] in clock_edges:
            row["clock_domain"], row["cycle"] = clock_edges[row["time_ns"]]
        yield row
