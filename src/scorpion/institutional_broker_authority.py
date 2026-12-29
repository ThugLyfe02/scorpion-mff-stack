"""Challenge-bound independent review of declared broker/ledger evidence.

Signatures authenticate configured observers, not the upstream broker server.
No network calls, orders, or authority over capital.
"""
from __future__ import annotations

from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .execution_meta_labels import _fields, _hex
from .institutional_filings import MAX_NS
from .institutional_solvency_twin import assess
from .market_intelligence_assets import digest, integer
from .provenance import canonical_json, stable_hash

INPUT = "scorpion.independent-broker-evidence-input.v1"
CHALLENGE = "scorpion.broker-evidence-challenge.v1"
FINALIZE = "scorpion.broker-evidence-finalize-input.v1"
ENTRY = "scorpion.broker-evidence-entry.v1"


def signing_bytes(receipt: dict[str, Any]) -> bytes:
    return b"scorpion.independent-broker-evidence.v1\0" + canonical_json(receipt).encode()


def validate_challenge(challenge: dict[str, Any]) -> int:
    _fields(challenge, {"account_pin", "data_class", "solvency_policy_sha256", "nonce_sha256",
                        "reviewer_key", "frozen_ns", "expires_ns", "journal_head"})
    for key in ("account_pin", "solvency_policy_sha256", "nonce_sha256", "journal_head"):
        digest(challenge[key])
    if challenge["data_class"] not in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER"):
        raise ValueError("broker evidence data class")
    _hex(challenge["reviewer_key"], 32)
    frozen = integer(challenge["frozen_ns"], 1, MAX_NS)
    integer(challenge["expires_ns"], frozen+1, MAX_NS)
    return frozen


def evaluate(manifest: dict[str, Any], *, head: str, as_of_ns: int) -> dict[str, Any]:
    _fields(manifest, {"schema", "authority", "challenge", "challenge_pin", "solvency",
                       "receipt", "signature"})
    if (manifest["schema"], manifest["authority"]) != (INPUT, "RESEARCH_ONLY"):
        raise ValueError("broker evidence scope")
    challenge = manifest["challenge"]
    validate_challenge(challenge)
    if stable_hash(challenge) != digest(manifest["challenge_pin"]):
        raise ValueError("broker challenge pin")
    digest(challenge["nonce_sha256"])
    frozen = integer(challenge["frozen_ns"], 1, as_of_ns)
    expires = integer(challenge["expires_ns"], as_of_ns+1, MAX_NS)
    solvency = manifest["solvency"]
    policy = solvency["policy"]
    if (challenge["account_pin"], challenge["data_class"], challenge["solvency_policy_sha256"],
            challenge["journal_head"]) != (policy["account_pin"], policy["data_class"],
                                           solvency["policy_sha256"], digest(head)):
        raise ValueError("broker challenge binding")
    keys = [_hex(k, 32) for k in (challenge["reviewer_key"], policy["broker_observer_key"],
                                 policy["ledger_reconciler_key"])]
    if len(set(keys)) != 3:
        raise ValueError("broker evidence distinct roles")
    result = assess(solvency, head=head, as_of_ns=as_of_ns)
    broker, ledger = (solvency[key]["payload"] for key in ("broker_snapshot", "ledger_snapshot"))
    receipt = manifest["receipt"]
    _fields(receipt, {"challenge_sha256", "broker_snapshot_sha256", "ledger_snapshot_sha256",
                      "reviewed_ns", "endpoint_class", "decision"})
    if (receipt["challenge_sha256"], receipt["broker_snapshot_sha256"],
            receipt["ledger_snapshot_sha256"], receipt["decision"], receipt["endpoint_class"]) != (
            manifest["challenge_pin"], stable_hash(solvency["broker_snapshot"]),
            stable_hash(solvency["ledger_snapshot"]), "REVIEWED_DECLARATION",
            "PAPER" if policy["data_class"] == "DECLARED_EXTERNAL_PAPER" else "SYNTHETIC"):
        raise ValueError("broker review binding")
    reviewed = integer(receipt["reviewed_ns"], frozen, min(as_of_ns, expires-1))
    for snapshot in (broker, ledger):
        integer(snapshot["observed_ns"], frozen, reviewed)
    try:
        Ed25519PublicKey.from_public_bytes(keys[0]).verify(
            _hex(manifest["signature"], 64), signing_bytes(receipt))
    except InvalidSignature as exc:
        raise ValueError("broker evidence review signature") from exc
    output = {"schema": "scorpion.independent-broker-evidence-report.v1",
              "authority": "RESEARCH_ONLY", "challenge_sha256": manifest["challenge_pin"],
              "receipt_sha256": stable_hash(receipt), "journal_head": head,
              "source_sha256": sorted([broker["source_sha256"], ledger["source_sha256"]]),
              "as_of_ns": as_of_ns, "solvency_report": result, "three_roles_verified": True,
              "broker_authenticity_verified": False, "external_authentication_performed": False,
              "challenge_single_use_verified": False, "authorizes_orders": False,
              "authorizes_model_promotion": False}
    return {**output, "report_sha256": stable_hash(output)}


def admitted(report: dict[str, Any]) -> dict[str, Any]:
    """Only call after successful single-use replay-verified journal admission."""
    output = {k: v for k, v in report.items() if k != "report_sha256"}
    output["challenge_single_use_verified"] = True
    return {**output, "report_sha256": stable_hash(output)}
