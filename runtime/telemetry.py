"""Consume Codex JSONL events and enforce measurable trial limits."""
from dataclasses import dataclass, field


UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Budget:
    tokens: int
    tool_calls: int
    simulations: int
    wall_seconds: int

    def __post_init__(self):
        for name, value in vars(self).items():
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer")


@dataclass
class Telemetry:
    budget: Budget
    session_id: str | None = None
    input_tokens: int | str = UNKNOWN
    output_tokens: int | str = UNKNOWN
    cached_input_tokens: int | str = UNKNOWN
    calls: set = field(default_factory=set)
    simulations: int = 0
    eda_seconds: float = 0
    completed: bool = False
    failed: bool = False
    violation: str | None = None
    event_count: int = 0

    def consume(self, event):
        self.event_count += 1
        kind = event.get("type")
        if kind == "thread.started":
            session = event.get("thread_id")
            if not session or (self.session_id is not None and session != self.session_id):
                self.failed = True
            else:
                self.session_id = session
        elif kind in ("item.started", "item.completed"):
            item = event.get("item", {})
            tool_type = item.get("type")
            if tool_type in {"command_execution", "file_change", "mcp_tool_call", "web_search",
                             "dynamic_tool_call", "collab_tool_call"}:
                identifier = item.get("id")
                if identifier is None:
                    self.failed = True
                else:
                    self.calls.add(identifier)
                if tool_type in {"mcp_tool_call", "web_search", "collab_tool_call"}:
                    self.violation = "UNAPPROVED_TOOL"
                if len(self.calls) > self.budget.tool_calls:
                    self.violation = "TOOL_BUDGET"
        elif kind == "turn.completed":
            usage = event.get("usage", {})
            for key in ("input_tokens", "output_tokens", "cached_input_tokens"):
                value = usage.get(key)
                if type(value) is int and value >= 0:
                    previous = getattr(self, key)
                    setattr(self, key, value if previous == UNKNOWN else previous + value)
            self.completed = True
            if type(self.input_tokens) is int and type(self.output_tokens) is int:
                if self.input_tokens + self.output_tokens > self.budget.tokens:
                    self.violation = "TOKEN_BUDGET"
        elif kind == "turn.failed":
            self.failed = True

    def record(self, wall_seconds):
        return {"session_id": self.session_id or UNKNOWN,
                "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "cached_input_tokens": self.cached_input_tokens,
                "tool_calls": len(self.calls) if self.session_id else UNKNOWN,
                "simulation_count": self.simulations,
                "eda_runtime_seconds": round(self.eda_seconds, 3),
                "wall_clock_seconds": round(wall_seconds, 3),
                "event_count": self.event_count,
                "budget_violation": self.violation,
                "token_budget_enforcement": "post_turn",
                "tool_budget_enforcement": "stream_observed"}
