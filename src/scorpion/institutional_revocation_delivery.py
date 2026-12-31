"""Verified local receiver revocation handoff; no implicit network or signing keys."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import institutional_integrity as integrity
from . import institutional_learning_inbox as inbox
from .execution_meta_labels import _fields, _hex
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

if TYPE_CHECKING:
    from .institutional_asset_journal import Registry

PREVIEW = "scorpion.revocation-delivery-preview-input.v1"
DELIVER = "scorpion.revocation-delivery-input.v1"


def preview(registry: Registry, policy: dict[str, Any], pin: str, *,
            head: str, as_of_ns: int) -> dict[str, Any]:
    trust = inbox.validate_policy(policy, pin)
    integer(as_of_ns, max(registry.last_clock, policy["valid_from_ns"]), MAX_NS)
    digest(head)
    blocked = integrity.blocked(registry)
    incidents = sorted(stable_hash(r) for r in registry.contamination_incidents.values())
    rows: list[dict[str, Any]] = []
    for transfer_pin, receiver in sorted(trust.items()):
        passport_pin = receiver["passport_policy_sha256"]
        passport = registry.passport_policies.get(passport_pin)
        if passport is None:
            rows.append({"plan_sha256": transfer_pin, "status": "UNRECOGNIZED_TRUST",
                         "receipt": None})
            continue
        transfer = registry.transfer_plans[passport["transfer_plan_sha256"]]
        source = registry.capital_policies[transfer["source_policy_sha256"]]
        if (passport["transfer_plan_sha256"], passport["reviewer_key"], source["data_class"]) != (
                transfer_pin, receiver["reviewer_key"], receiver["data_class"]):
            raise ValueError("revocation receiver roster mismatch")
        existing = registry.passport_entries.get(passport_pin)
        affected = (transfer_pin in blocked or passport_pin in blocked
                    or (existing is not None and stable_hash(existing) in blocked))
        receipt = None
        if affected:
            receipt = {"schema": "scorpion.learning-inbox-revocation-receipt.v1",
                       "policy_sha256": pin, "plan_sha256": transfer_pin,
                       "revoked_ns": as_of_ns,
                       "reason_sha256": stable_hash(("scorpion.revocation-reason.v1", head,
                                                     transfer_pin, incidents))}
        rows.append({"plan_sha256": transfer_pin,
                     "status": "REQUIRES_REVOCATION" if affected else "NOT_QUARANTINED",
                     "receipt": receipt})
    result = {"schema": "scorpion.revocation-delivery-preview.v1", "authority": "RESEARCH_ONLY",
              "source_head": head, "receiver_policy_sha256": pin, "as_of_ns": as_of_ns,
              "rows": rows, "authorizes_orders": False, "delivery_verified": False}
    return {**result, "report_sha256": stable_hash(result)}


def deliver(registry: Registry, manifest: dict[str, Any], *, head: str,
            as_of_ns: int) -> dict[str, Any]:
    _fields(manifest, {"schema", "authority", "receiver_policy", "receiver_pin", "receiver_journal",
                       "receiver_head", "revocation"})
    if (manifest["schema"], manifest["authority"]) != (DELIVER, "RESEARCH_ONLY"):
        raise ValueError("revocation delivery scope")
    policy = manifest["receiver_policy"]
    pin = digest(manifest["receiver_pin"])
    envelope = manifest["revocation"]
    _fields(envelope, {"schema", "authority", "receipt", "signature"})
    receipt = envelope["receipt"]
    if (envelope["schema"], envelope["authority"]) != (inbox.REVOKE, "RESEARCH_ONLY"):
        raise ValueError("revocation envelope scope")
    # A retry uses the original receipt clock and the exact source journal head.
    issued = integer(receipt["revoked_ns"], registry.last_clock, as_of_ns)
    wanted = preview(registry, policy, pin, head=head, as_of_ns=issued)
    eligible = [r["receipt"] for r in wanted["rows"] if r["receipt"] is not None]
    if receipt not in eligible:
        raise ValueError("revocation not derived from current quarantine")
    try:
        Ed25519PublicKey.from_public_bytes(_hex(policy["revocation_key"], 32)).verify(
            _hex(envelope["signature"], 64), inbox.signing_bytes(receipt))
    except InvalidSignature as exc:
        raise ValueError("revocation delivery signature") from exc
    path = Path(manifest["receiver_journal"])
    expected = digest(manifest["receiver_head"])
    before = inbox.report(path, policy, pin, expected, as_of_ns=as_of_ns)
    plan = receipt["plan_sha256"]
    row = next(r for r in before["entries"] if r["plan_sha256"] == plan)
    receipt_pin = stable_hash(receipt)
    if row["status"] == "REVOKED":
        if row["revocation_sha256"] != receipt_pin:
            raise ValueError("receiver already revoked by different receipt")
        applied = expected
        status = "ALREADY_APPLIED_VERIFIED"
    else:
        applied = inbox.append(path, policy, pin, expected, envelope, as_of_ns=issued)
        status = "APPLIED_VERIFIED"
    after = inbox.report(path, policy, pin, applied, as_of_ns=as_of_ns)
    observed = next(r for r in after["entries"] if r["plan_sha256"] == plan)
    if observed["status"] != "REVOKED" or observed["revocation_sha256"] != receipt_pin:
        raise ValueError("receiver revocation readback mismatch")
    result = {"schema": "scorpion.revocation-delivery-report.v1", "authority": "RESEARCH_ONLY",
              "source_head": head, "receiver_head": applied, "receiver_policy_sha256": pin,
              "receiver_report_sha256": after["report_sha256"], "receipt_sha256": receipt_pin,
              "plan_sha256": plan, "status": status, "as_of_ns": as_of_ns,
              "local_receiver_readback_verified": True, "remote_delivery_verified": False,
              "authorizes_orders": False, "authorizes_training": False}
    return {**result, "report_sha256": stable_hash(result)}
