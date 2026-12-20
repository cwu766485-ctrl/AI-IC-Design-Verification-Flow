"""Deterministic finite-language behavioral contracts, with conservative ambiguity."""
import hashlib
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Family:
    interface: str
    trigger: str
    obligation: str
    boundary: str
    positive: str
    opposite: str


FAMILIES = {
    "command": Family("command", "request_accepted", "use_captured_parameters", "during_execution",
        r"(?:latched|captured|accepted)\s+(?:command\s+)?(?:parameters|configuration)|(?:settings|parameters)\s+sampled\s+(?:at|when)|sampled when the operation starts",
        r"live\s+(?:command\s+)?inputs|real.time\s+inputs"),
    "drain": Family("read", "request_accepted", "all_accepted_reads_retired", "before_completion",
        r"drain\b.*(?:reads?|responses?).*(?:completion|done)|wait\b.*(?:read reply|read response|read replies|read responses).*(?:success|completion)|(?:all|every).*read responses?.*(?:before|prior to).*complet|(?:all|every).*read responses?.*(?:return|retir).*(?:complet|finish)",
        r"complet\w*\s+(?:while|with|before)\b.*(?:outstanding|pending|responses?)|提前完成"),
    "startup": Family("input", "reset_asserted", "block_acceptance", "during_reset",
        r"block\w*\s+(?:input\s+)?acceptance.*reset|(?:input|handshake).*block\w*.*reset|(?:input|handshake).*disabl\w*.*reset|(?:do not|must not|shall not)\s+accept\w*.*reset",
        r"accept\w*\s+(?:(?:requests?|transfers?)\s+)?(?:even\s+)?during reset"),
    "transport": Family("fifo", "word_accepted", "preserve_order_and_data", "at_delivery",
        r"fifo.*(?:in order|sequence).*(?:unchanged|data|bit)|(?:preserve|retain).*sequence.*(?:data|bit).*fifo|fifo.*preserves?.*sequence.*bit",
        r"reorder\w*\s+(?:or\s+modify\s+)?fifo|modify\w*\s+fifo|(?:out of order)"),
    "residency": Family("cache", "request_accepted", "retain_resident_object", "until_completion",
        r"(?:preserve|retain|keep)\w*.*(?:resident|cached) lines.*(?:completion|complete|finish|end of the request|intact)|(?:preserve|retain|keep)\w*.*(?:resident|cached) lines",
        r"evict\w*\s+(?:resident|cached) lines.*(?:completion|complete|request)"),
}

REQUIRED = re.compile(r"\b(?:must|shall|required|obliged|always)\b", re.I)
PERMISSION = re.compile(r"\b(?:may|permitted|optionally|need not|no obligation|no requirement|needn't)\b|无须|可以", re.I)
NEGATION = re.compile(r"\b(?:not|never|no)\b", re.I)
EXCEPTION = re.compile(r"\b(?:unless|except when)\s+cancellation is confirmed|\bif cancellation is not confirmed|\bwhen cancellation is absent", re.I)
CONDITION = re.compile(r"\b(?:unless|except|if|when)\b", re.I)
UNCLEAR = re.compile(r"\b(?:unspecified|unclear|unknown|whether)\b", re.I)


def sentences(text):
    for line, raw in enumerate(text.splitlines(), 1):
        for clause in re.split(r"(?<=[.!?。！？])\s+|[;；]", raw):
            if clause.strip():
                yield line, clause.strip()


def classify(clause, family):
    pos = re.search(family.positive, clause, re.I)
    opp = re.search(family.opposite, clause, re.I)
    if not pos and not opp:
        return None
    exception = bool(EXCEPTION.search(clause))
    cleaned = EXCEPTION.sub("", clause)
    explicit_prohibition = bool(re.search(r"\b(?:do not|must not|shall not)\s+accept\w*.*reset", cleaned, re.I))
    if explicit_prohibition:
        opp = None
    if UNCLEAR.search(clause) or (pos and opp):
        return "UNKNOWN", "UNKNOWN", []
    if PERMISSION.search(clause):
        modality = "NOT_REQUIRED" if re.search(r"need not|no obligation|no requirement|无须", clause, re.I) else "MAY"
        return modality, "RESOLVED", []
    # A negated prohibition is a positive obligation only for a known
    # predicate with inverse behavior, not for arbitrary negation in prose.
    if NEGATION.search(cleaned) and not explicit_prohibition:
        if pos and re.search(r"\b(?:must not|shall not|do not|never)\b", cleaned, re.I):
            return "MUST_NOT", "RESOLVED", []
        return "UNKNOWN", "UNKNOWN", []
    if CONDITION.search(cleaned):
        # Known temporal conditions are part of the proposition, rather than
        # an extra unbound applicability predicate.
        if re.search(r"\b(?:if|unless|except)\b", cleaned, re.I):
            return "UNKNOWN", "UNKNOWN", []
    if not (REQUIRED.search(cleaned) or explicit_prohibition or re.match(r"^(?:[\w ]+:\s*)?(?:(?:at launch|at start)\s+)?(?:use|drain|wait|block|keep|return|preserve|retain)\b|^the FIFO returns\b", cleaned, re.I)):
        return "UNKNOWN", "UNKNOWN", []
    return ("MUST" if pos else "MUST_NOT"), "RESOLVED", ["cancellation_confirmed"] if exception else []


def parse(text, document_id="design_spec.md"):
    records = []
    inherited_scope = {}
    for line, clause in sentences(text):
        # Scope is explicit only when the source names an interface. Other
        # scopes remain unbound until the hardware verifier proves identity.
        scope_match = re.match(r"Interface\s+(\w+)\s*:", clause, re.I)
        if scope_match:
            inherited_scope[line] = scope_match[1].lower()
        explicit_scope = inherited_scope.get(line)
        for name, family in FAMILIES.items():
            parsed = classify(clause, family)
            if parsed is None:
                continue
            modality, status, exceptions = parsed
            records.append({"family": name, "source": {"document_id": document_id,"start_line": line,"end_line": line,"sha256": hashlib.sha256(clause.encode()).hexdigest()},
                "scope": {"interface": explicit_scope or family.interface, "instance": None, "clock": None, "explicit": explicit_scope is not None},
                "modality": modality, "trigger": family.trigger,"obligation": family.obligation,"boundary": family.boundary,"exceptions": exceptions,
                "parse_status": status,"binding_status": "UNBOUND","witness_status": "UNKNOWN","promote": False})
    for row in records:
        conflicting = any(other is not row and other["family"] == row["family"] and other["scope"] == row["scope"] and
                          other["modality"] != row["modality"] for other in records)
        if conflicting:
            row["parse_status"] = "CONFLICT"
    return records


def enabled(record):
    return record["parse_status"] == "RESOLVED" and record["modality"] == "MUST" and not record["exceptions"]
