"""Prospective registration verification for Aegis simulation research.

Two independent pinned keys bind a plan and one study family. Signatures attest
the declared registration; an independently timestamped retained approval is
still required to establish actual preregistration and prevent family reuse.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .aegis_arena import _pin, load_plan
from .execution_meta_labels import _fields, _hex, _stamp, _text
from .provenance import canonical_json, stable_hash

DOMAIN = b"scorpion.aegis-registration.v1\x00"


@dataclass(frozen=True, slots=True)
class Registration:
    plan_sha256: str
    trust_sha256: str
    approval_sha256: str
    family_id: str
    registered: datetime
    receipt_sha256: str
    signatures_verified: bool = True
    timestamp_independently_verified: bool = False
    family_budget_reserved: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def verify_registration(
    plan_path: Path, plan_pin: str, trust_path: Path, trust_pin: str,
    approval_path: Path, approval_pin: str, *, as_of: datetime,
) -> Registration:
    plan = load_plan(plan_path, plan_pin)
    trust = _pin(trust_path, trust_pin, 8192)
    _fields(trust, {"schema", "authority", "registrar_id", "reviewer_id",
                    "registrar_key", "reviewer_key", "registered"})
    if trust["schema"] != "scorpion.aegis-trust.v1" or trust["authority"] != "RESEARCH_ONLY":
        raise ValueError("aegis trust scope")
    ids = (_text(trust["registrar_id"]), _text(trust["reviewer_id"]))
    keys = (_hex(trust["registrar_key"], 32), _hex(trust["reviewer_key"], 32))
    if ids[0] == ids[1] or keys[0] == keys[1]:
        raise ValueError("aegis independent roles required")
    approval = _pin(approval_path, approval_pin, 16384)
    _fields(approval, {"payload", "registrar_signature", "reviewer_signature"})
    payload = approval["payload"]
    if not isinstance(payload, dict):
        raise ValueError("aegis approval payload")
    _fields(payload, {"schema", "authority", "plan_sha256", "trust_sha256",
                      "family_id", "registered"})
    registered = _stamp(payload["registered"])
    family = _text(payload["family_id"])
    if (
        payload["schema"] != "scorpion.aegis-registration.v1"
        or payload["authority"] != "RESEARCH_ONLY"
        or payload["plan_sha256"] != plan_pin or payload["trust_sha256"] != trust_pin
        or not _stamp(trust["registered"]) <= registered == plan.registered <= as_of
        or len(family) > 128
    ):
        raise ValueError("aegis registration scope or chronology")
    for key, role in zip(keys, ("registrar", "reviewer"), strict=True):
        try:
            Ed25519PublicKey.from_public_bytes(key).verify(
                _hex(approval[role+"_signature"], 64),
                DOMAIN+role.encode()+b"\x00"+canonical_json(payload).encode(),
            )
        except InvalidSignature as exc:
            raise ValueError("aegis registration signature") from exc
    material = (plan_pin, trust_pin, approval_pin, family, registered)
    return Registration(*material, stable_hash(("aegis-registration-v1", material)))
