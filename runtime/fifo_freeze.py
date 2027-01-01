"""Integrity checks for a public-pass handoff."""

from runtime.fifo_plan import json_bytes, require_rtl, sha256, validate_contract

PHASES = ("elaboration", "compile", "simulation", "coverage")


def _verify_public_pass(contract, rtl, evidence):
    validate_contract(contract)
    require_rtl(rtl)
    if (not isinstance(evidence, dict) or evidence.get("version") != 1
            or evidence.get("passed") is not True):
        raise ValueError("public pass required")
    if any(not isinstance(evidence.get(phase), dict) or evidence[phase].get("status") != "passed"
           for phase in PHASES):
        raise ValueError("public pass required")
    if (evidence.get("contract_sha256") != sha256(json_bytes(contract))
            or evidence.get("rtl_sha256") != sha256(rtl.encode())):
        raise ValueError("public evidence hash mismatch")


def freeze(contract, rtl, evidence):
    _verify_public_pass(contract, rtl, evidence)
    payload = {"version": 1, "contract": contract, "rtl": rtl, "public_evidence": evidence}
    return {**payload, "freeze_sha256": sha256(json_bytes(payload))}


def verify_frozen(frozen):
    if not isinstance(frozen, dict) or frozen.keys() != {
        "version", "contract", "rtl", "public_evidence", "freeze_sha256"
    } or frozen["version"] != 1:
        raise ValueError("invalid frozen artifact")
    if freeze(frozen["contract"], frozen["rtl"], frozen["public_evidence"]) != frozen:
        raise ValueError("frozen artifact hash mismatch")
