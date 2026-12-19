"""Validate the V1 diagnostic extension without changing the M4 score schema."""
import math
from pathlib import Path


class DiagnosisError(ValueError):
    pass


def validate_details(details, evidence_root=None):
    required = {"first_failure_cycle", "failure_time", "root_cause",
                "causal_propagation", "related_signals", "supporting_evidence",
                "proposed_fix", "confidence"}
    if not isinstance(details, dict) or set(details) != required:
        raise DiagnosisError("diagnosis_details fields missing or unexpected")
    cycle = details["first_failure_cycle"]
    if cycle != "UNKNOWN" and (type(cycle) is not int or cycle < 0):
        raise DiagnosisError("first_failure_cycle must be a nonnegative cycle or UNKNOWN")
    timestamp = details["failure_time"]
    if timestamp != "UNKNOWN":
        if (not isinstance(timestamp, dict) or set(timestamp) != {"value", "unit"} or
                type(timestamp["value"]) not in (int, float) or
                not math.isfinite(timestamp["value"]) or timestamp["value"] < 0 or
                timestamp["unit"] not in ("fs", "ps", "ns", "us", "ms", "s")):
            raise DiagnosisError("invalid simulator timestamp")
    for key in ("root_cause", "proposed_fix"):
        if not isinstance(details[key], str) or not details[key].strip():
            raise DiagnosisError(f"{key} must be nonempty")
    for key in ("causal_propagation", "related_signals"):
        values = details[key]
        if not isinstance(values, list) or not values or not all(
                isinstance(value, str) and value.strip() for value in values):
            raise DiagnosisError(f"{key} must be a nonempty string array")
    confidence = details["confidence"]
    if type(confidence) not in (int, float) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
        raise DiagnosisError("confidence must be between 0 and 1")
    evidence = details["supporting_evidence"]
    if not isinstance(evidence, list) or not evidence:
        raise DiagnosisError("supporting evidence is required")
    for item in evidence:
        if not isinstance(item, dict) or set(item) != {"path", "start_line", "end_line", "excerpt"}:
            raise DiagnosisError("invalid evidence reference")
        if not isinstance(item["path"], str):
            raise DiagnosisError("invalid evidence path")
        relative = Path(item["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise DiagnosisError("evidence path must remain inside the packet")
        start, end, excerpt = item["start_line"], item["end_line"], item["excerpt"]
        if (type(start) is not int or type(end) is not int or not 1 <= start <= end or
                not isinstance(excerpt, str) or not excerpt.strip()):
            raise DiagnosisError("invalid evidence line range or excerpt")
        if evidence_root is not None:
            root = Path(evidence_root).resolve()
            path = root / relative
            if not path.is_file() or not path.resolve().is_relative_to(root):
                raise DiagnosisError("referenced evidence is unavailable")
            lines = path.read_text(errors="replace").splitlines()
            if end > len(lines) or excerpt not in "\n".join(lines[start - 1:end]):
                raise DiagnosisError("excerpt does not match the cited evidence")
    return details


def cycle_accuracy(details, expected_cycle):
    if type(expected_cycle) is not int or type(details["first_failure_cycle"]) is not int:
        return "UNKNOWN"
    return details["first_failure_cycle"] == expected_cycle
