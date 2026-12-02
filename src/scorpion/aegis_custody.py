"""Independent research-cycle receipt verification, offline only.

The witness signs exact original input pins and the rebuilt report. An external
retained parent and receipt digest are necessary; a signature alone is not
proof of physical custody, a trustworthy clock, or scientific validity.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .aegis_arena import _pin
from .aegis_cycle import Source, review_cycle
from .aegis_science import _aware, _digest
from .execution_meta_labels import _fields, _hex, _stamp, _text
from .provenance import canonical_json

DOMAIN = b"scorpion.aegis-cycle-receipt.v1\x00"
GENESIS = "0"*64


@dataclass(frozen=True, slots=True)
class CycleCustody:
    receipt_sha256: str
    previous_sha256: str
    cycle_sha256: str
    report_bytes_sha256: str
    witness_id: str
    sequence: int
    accepted_at: datetime
    signature_verified: bool = True
    independently_rebuilt: bool = True
    physical_custody_verified: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def verify_cycle_custody(
    *, graph: Source, court: Source, hydra: Source, ghost: Source, omega: Source,
    trust: Source, receipt: Source, expected_parent: str, expected_sequence: int,
    as_of: datetime, verify_at: datetime,
) -> CycleCustody:
    _digest(expected_parent)
    if (
        type(expected_sequence) is not int or not 1 <= expected_sequence <= 1000000
        or (expected_sequence == 1) != (expected_parent == GENESIS)
        or not _aware(as_of) or not _aware(verify_at) or as_of > verify_at
    ):
        raise ValueError("cycle custody scope")
    config = _pin(trust.path, trust.sha256, 8192)
    _fields(config, {"schema", "authority", "witness_id", "public_key", "valid_from",
                     "valid_through"})
    if config["schema"] != "scorpion.aegis-cycle-trust.v1" or (
        config["authority"] != "RESEARCH_ONLY"
    ):
        raise ValueError("cycle custody trust authority")
    envelope = _pin(receipt.path, receipt.sha256, 16384)
    _fields(envelope, {"payload", "signature"})
    payload = envelope["payload"]
    if not isinstance(payload, dict):
        raise ValueError("cycle custody receipt payload")
    _fields(payload, {"schema", "authority", "trust_sha256", "witness_id",
                      "sequence", "previous_sha256", "as_of", "accepted_at",
                      "inputs", "cycle_sha256", "report_bytes_sha256"})
    accepted = _stamp(payload["accepted_at"])
    witness = _text(config["witness_id"])
    if (
        payload["schema"] != "scorpion.aegis-cycle-receipt.v1"
        or payload["authority"] != "RESEARCH_ONLY"
        or payload["trust_sha256"] != trust.sha256 or payload["witness_id"] != witness
        or type(payload["sequence"]) is not int or payload["sequence"] != expected_sequence
        or payload["previous_sha256"] != expected_parent
        or _stamp(payload["as_of"]) != as_of
        or not _stamp(config["valid_from"]) <= as_of <= accepted <= verify_at
        or accepted > _stamp(config["valid_through"])
    ):
        raise ValueError("cycle custody receipt scope or chronology")
    pins = {name: source.sha256 for name, source in (
        ("graph", graph), ("court", court), ("hydra", hydra),
        ("ghost", ghost), ("omega", omega),
    )}
    if payload["inputs"] != pins:
        raise ValueError("cycle custody input mismatch")
    try:
        Ed25519PublicKey.from_public_bytes(_hex(config["public_key"], 32)).verify(
            _hex(envelope["signature"], 64), DOMAIN+canonical_json(payload).encode(),
        )
    except InvalidSignature as exc:
        raise ValueError("cycle custody signature") from exc
    cycle = review_cycle(graph=graph, court=court, hydra=hydra,
                         ghost=ghost, omega=omega, as_of=as_of)
    digest = hashlib.sha256(canonical_json(cycle).encode()).hexdigest()
    if payload["cycle_sha256"] != cycle.report_sha256 or payload["report_bytes_sha256"] != digest:
        raise ValueError("cycle custody rebuilt report mismatch")
    return CycleCustody(receipt.sha256, expected_parent, cycle.report_sha256,
                        digest, witness, expected_sequence, accepted)
