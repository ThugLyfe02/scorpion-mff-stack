"""Independent review receipts for cross-system execution learning.

A receipt attests a declared diagnostic conclusion and digest, not external
source authenticity, actual key custody, deployment, licensing or efficacy.
An importing system must pin its trusted key and expected plan out of band.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import institutional_execution_memory as memory
from . import institutional_execution_transfer as transfer
from .execution_meta_labels import _fields, _hex
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import canonical_json, stable_hash

if TYPE_CHECKING:
    from .institutional_asset_journal import Registry

POLICY = "scorpion.transfer-passport-policy.v1"
PREVIEW = "scorpion.transfer-passport-preview-input.v1"
FINALIZE = "scorpion.transfer-passport-finalize-input.v1"
EXPORT = "scorpion.transfer-passport-export-input.v1"
ENTRY = "scorpion.transfer-passport-entry.v1"
APPROVE = "ACCEPT_DIAGNOSTIC_ONLY"
REJECT = "REJECT_DIAGNOSTIC"


def register(policy: dict[str, Any], registry: Registry) -> tuple[int, str]:
    _fields(policy, {"schema", "authority", "transfer_plan_sha256", "reviewer_key",
                     "frozen_ns", "review_by_ns", "expires_ns"})
    if (policy["schema"], policy["authority"]) != (POLICY, "RESEARCH_ONLY"):
        raise ValueError("passport authority")
    pin = digest(policy["transfer_plan_sha256"])
    plan = registry.transfer_plans.get(pin)
    if plan is None or pin in registry.passport_transfer_pins or pin in registry.transfer_results:
        raise ValueError("passport requires unreviewed transfer")
    freeze = integer(policy["frozen_ns"], max(plan["frozen_ns"], registry.last_clock), MAX_NS)
    review_by = integer(policy["review_by_ns"], plan["deadline_ns"]+1, MAX_NS)
    integer(policy["expires_ns"], review_by+1, MAX_NS)
    key = _hex(policy["reviewer_key"], 32)
    for endpoint in ("source_policy_sha256", "target_policy_sha256"):
        capital = registry.capital_policies[plan[endpoint]]
        if key == _hex(capital["witness_key"], 32):
            raise ValueError("passport reviewer conflicts with capital witness")
        for rpin in capital["regret_plan_pins"]:
            regret = registry.regret_plans[rpin]
            parent_pin = regret["memory_plan_sha256"]
            parent = registry.execution_plans[parent_pin]
            if key in {_hex(parent[k], 32) for k in
                       ("supervisor_key", "observer_key", "archive_reviewer_key")} | {
                           _hex(regret["reviewer_key"], 32)}:
                raise ValueError("passport reviewer conflicts with execution reviewer")
            if endpoint == "target_policy_sha256":
                _, scenarios = memory.validate_plan(parent)
                if (parent_pin in registry.execution_entries
                        or freeze >= min(c.decision_ns for c in scenarios.values())):
                    raise ValueError("passport reviewer must be frozen before target observation")
    return freeze, pin


def signing_bytes(receipt: dict[str, Any]) -> bytes:
    return b"scorpion.transfer-passport-receipt.v1\0"+canonical_json(receipt).encode()


def receipt(policy: dict[str, Any], registry: Registry, *, reviewed_ns: int,
            decision: str) -> dict[str, Any]:
    pin = policy["transfer_plan_sha256"]
    plan = registry.transfer_plans[pin]
    result = registry.transfer_results.get(pin)
    if result is None:
        raise ValueError("passport requires finalized transfer")
    integer(reviewed_ns, max(result["as_of_ns"], policy["frozen_ns"]), policy["review_by_ns"])
    if (decision not in (APPROVE, REJECT)
            or (decision == APPROVE and result["status"] != transfer.PASS)):
        raise ValueError("passport decision inconsistent with transfer result")
    # Retain failure identity without sending account IDs, symbols, sizes, prices,
    # positions, capture paths, raw reports or keys to the receiving system.
    return {"schema": "scorpion.transfer-passport-receipt.v1", "authority": "RESEARCH_ONLY",
            "policy_sha256": stable_hash(policy), "transfer_plan_sha256": pin,
            "transfer_report_sha256": result["report_sha256"],
            "source_policy_sha256": plan["source_policy_sha256"],
            "target_policy_sha256": plan["target_policy_sha256"],
            "data_class": result["data_class"], "transfer_status": result["status"],
            "negative_findings_sha256": stable_hash(result["flags"]),
            "reviewed_ns": reviewed_ns, "expires_ns": policy["expires_ns"], "decision": decision,
            "authorizes_orders": False, "authorizes_training": False,
            "authorizes_model_promotion": False}


def verify_capsule(entry: dict[str, Any], *, trusted_key: str, expected_policy: str,
                   expected_plan: str, expected_data_class: str, as_of_ns: int) -> dict[str, Any]:
    """Outside journal: verify compact receipt against separately pinned trust.

    The caller still needs original evidence for economic validation and needs
    its own deduplication/revocation storage. A signature is not a license.
    """
    _fields(entry, {"schema", "authority", "receipt", "signature"})
    if (entry["schema"], entry["authority"]) != (ENTRY, "RESEARCH_ONLY"):
        raise ValueError("passport entry scope")
    r = entry["receipt"]
    _fields(r, {"schema", "authority", "policy_sha256", "transfer_plan_sha256",
                "transfer_report_sha256", "source_policy_sha256", "target_policy_sha256",
                "data_class", "transfer_status", "negative_findings_sha256", "reviewed_ns",
                "expires_ns", "decision", "authorizes_orders", "authorizes_training",
                "authorizes_model_promotion"})
    if (r["schema"], r["authority"], r["policy_sha256"], r["transfer_plan_sha256"],
            r["data_class"]) != ("scorpion.transfer-passport-receipt.v1", "RESEARCH_ONLY",
                                 digest(expected_policy), digest(expected_plan), expected_data_class):
        raise ValueError("passport external trust binding")
    if expected_data_class not in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER"):
        raise ValueError("passport data class")
    for f in ("transfer_report_sha256", "source_policy_sha256", "target_policy_sha256",
              "negative_findings_sha256"):
        digest(r[f])
    if r["source_policy_sha256"] == r["target_policy_sha256"]:
        raise ValueError("passport distinct endpoints")
    if any(r[k] is not False for k in ("authorizes_orders", "authorizes_training",
                                      "authorizes_model_promotion")):
        raise ValueError("passport authority escalation")
    if (r["transfer_status"] not in (transfer.PASS, transfer.FAIL)
            or r["decision"] not in (APPROVE, REJECT)
            or (r["decision"] == APPROVE and r["transfer_status"] != transfer.PASS)):
        raise ValueError("passport review status")
    reviewed = integer(r["reviewed_ns"], 1, MAX_NS)
    expires = integer(r["expires_ns"], reviewed+1, MAX_NS)
    integer(as_of_ns, reviewed, expires-1)
    try:
        Ed25519PublicKey.from_public_bytes(_hex(trusted_key, 32)).verify(
            _hex(entry["signature"], 64), signing_bytes(r))
    except InvalidSignature as exc:
        raise ValueError("passport signature") from exc
    return {"receipt_sha256": stable_hash(r), "decision": r["decision"],
            "transfer_report_sha256": r["transfer_report_sha256"],
            "source_authenticity_verified": False, "economic_validity_verified": False,
            "authorizes_orders": False, "authorizes_training": False,
            "authorizes_model_promotion": False}


def verify_entry(entry: dict[str, Any], registry: Registry) -> tuple[str, int]:
    supplied = entry["receipt"]
    pin = digest(supplied["policy_sha256"])
    policy = registry.passport_policies.get(pin)
    if policy is None or pin in registry.passport_entries:
        raise ValueError("passport policy unregistered or finalized")
    expected = receipt(policy, registry, reviewed_ns=supplied["reviewed_ns"],
                       decision=supplied["decision"])
    if canonical_json(expected) != canonical_json(supplied):
        raise ValueError("passport receipt replay differs")
    verify_capsule(entry, trusted_key=policy["reviewer_key"], expected_policy=pin,
                   expected_plan=policy["transfer_plan_sha256"],
                   expected_data_class=expected["data_class"], as_of_ns=supplied["reviewed_ns"])
    return pin, supplied["reviewed_ns"]
