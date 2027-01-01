"""Public RTL contract checks and candidate admission."""
from dataclasses import asdict, dataclass
from enum import Enum


class Status(str, Enum):
    STATIC_WARNING = "STATIC_WARNING"
    SIMULATION_VIOLATION = "SIMULATION_VIOLATION"
    FORMAL_COUNTEREXAMPLE = "FORMAL_COUNTEREXAMPLE"
    PROVEN = "PROVEN"
    INCONCLUSIVE = "INCONCLUSIVE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    TOOL_UNAVAILABLE = "TOOL_UNAVAILABLE"


@dataclass(frozen=True)
class Finding:
    rule_id: str
    status: Status
    severity: str
    location: dict | None
    evidence: dict
    explanation: str
    assumptions: tuple[str, ...] = ()

    def to_dict(self):
        return asdict(self)


def admission(findings):
    """Reject directly observed contract failures; retain advisory risks."""
    definitive = {Status.SIMULATION_VIOLATION, Status.FORMAL_COUNTEREXAMPLE}
    if any(f.status in definitive or f.severity == "error" for f in findings):
        return "REJECT"
    return "RETAIN_WITH_RISK" if any(f.status == Status.STATIC_WARNING for f in findings) else "RETAIN"
