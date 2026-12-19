"""Freeze arm-neutral diagnosis review receipts against a preregistered rubric.

The trusted reviewer supplies semantic judgments. This module does not
infer correctness from a lexical match or from regression success.
"""
import hashlib
import json
from pathlib import Path

CRITERIA = ("module_localization", "signal_localization", "root_cause", "proposed_fix")
STATUSES = {"PASS", "FAIL", "UNKNOWN"}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def anonymize(records, rubric_path, destination):
    """Produce neutral records and a separately stored identity mapping."""
    import secrets
    root = Path(destination)
    root.mkdir(mode=0o700)
    mapping = {}
    for record in records:
        path = Path(record["diagnosis"])
        token = secrets.token_hex(10)
        data = json.loads(path.read_text())
        # Exclude arbitrary model-generated paths and all experiment metadata.
        details = data["diagnosis_details"]
        neutral = {"review_id": token, "challenge_id": data["challenge_id"],
                   "root_cause_class": data["root_cause_class"],
                   "primary_module": data["primary_module"],
                   "primary_signal": data["primary_signal"], "causal_facts": data["causal_facts"],
                   "root_cause": details["root_cause"], "causal_propagation": details["causal_propagation"],
                   "proposed_fix": details["proposed_fix"], "patch_invariants": data["patch_invariants"],
                   "supporting_evidence": details["supporting_evidence"]}
        (root / f"{token}.json").write_text(json.dumps(neutral, indent=2))
        mapping[token] = {**record, "diagnosis_sha256": digest(path),
                          "neutral_sha256": digest(root / f"{token}.json")}
    return {"rubric_sha256": digest(rubric_path), "records": mapping}


def record_judgment(neutral_path, rubric_path, criteria, rationale, reviewer, *, rubric_sha256):
    if digest(rubric_path) != rubric_sha256:
        raise ValueError("preregistered rubric changed")
    if set(criteria) != set(CRITERIA) or any(value not in STATUSES for value in criteria.values()):
        raise ValueError("all semantic dimensions need an explicit judgment")
    if (set(rationale) != set(CRITERIA) or
            any(not isinstance(value, str) or not value.strip() for value in rationale.values())):
        raise ValueError("each semantic dimension needs a rationale")
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError("reviewer identity required")
    neutral = json.loads(Path(neutral_path).read_text())
    rubric = json.loads(Path(rubric_path).read_text())
    if neutral["challenge_id"] not in rubric["tasks"]:
        raise ValueError("task has no preregistered rubric")
    return {"review_id": neutral["review_id"], "challenge_id": neutral["challenge_id"],
            "neutral_sha256": digest(neutral_path), "rubric_sha256": rubric_sha256,
            "judgments": criteria, "rationale": rationale, "reviewer": reviewer}


def join_judgments(mapping, neutral_dir, judgment_dir, rubric_path):
    """Unblind only after review and verify rubric, diagnosis and record identities."""
    if digest(rubric_path) != mapping["rubric_sha256"]:
        raise ValueError("rubric hash changed since anonymization")
    result = []
    for review_id, original in mapping["records"].items():
        neutral = Path(neutral_dir) / f"{review_id}.json"
        judgment = Path(judgment_dir) / f"{review_id}.json"
        if digest(neutral) != original["neutral_sha256"] or digest(original["diagnosis"]) != original["diagnosis_sha256"]:
            raise ValueError("review input changed")
        if not judgment.is_file():
            result.append({**original, "review_id": review_id, "status": "NOT_RUN"})
            continue
        receipt = json.loads(judgment.read_text())
        neutral_record = json.loads(neutral.read_text())
        if (receipt.get("review_id") != review_id or
                receipt.get("challenge_id") != neutral_record["challenge_id"] or
                receipt.get("neutral_sha256") != original["neutral_sha256"] or
                receipt.get("rubric_sha256") != mapping["rubric_sha256"] or
                set(receipt.get("judgments", {})) != set(CRITERIA) or
                set(receipt.get("rationale", {})) != set(CRITERIA) or
                any(not isinstance(value, str) or not value.strip() for value in receipt["rationale"].values()) or
                not isinstance(receipt.get("reviewer"), str) or not receipt["reviewer"].strip() or
                any(value not in STATUSES for value in receipt["judgments"].values())):
            raise ValueError("review receipt disagrees with blinded input")
        result.append({**original, "review_id": review_id, "status": "REVIEWED",
                       "judgments": receipt["judgments"], "judgment_sha256": digest(judgment)})
    return result
