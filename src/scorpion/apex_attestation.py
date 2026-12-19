"""Narrow, domain-separated Ed25519 evidence verification.

Keys and roles must be pinned independently of the signed payload. A valid
signature establishes key control and message integrity, not truth, clock
accuracy, independent observation or actual venue authority.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .apex_futures import identifier, integer
from .provenance import canonical_json

MAX_MS = 4_102_444_800_000
ROLES = ("SOURCE_REVIEWER", "CUSTODIAN", "RESEARCHER", "PAPER_OBSERVER", "ACCOUNT_REVIEWER",
         "MARKET_DATA_REVIEWER", "SOURCE_OBSERVER")


def digest(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("canonical SHA-256 required")
    return value


@dataclass(frozen=True, slots=True)
class TrustKey:
    key_id: str
    role: str
    public_hex: str

    def __post_init__(self) -> None:
        identifier(self.key_id)
        if self.role not in ROLES or not re.fullmatch(r"[0-9a-f]{64}", self.public_hex):
            raise ValueError("trust key")


@dataclass(frozen=True, slots=True)
class Claim:
    key_id: str
    domain: str
    signed_ms: int
    payload_sha256: str
    signature_hex: str

    def __post_init__(self) -> None:
        identifier(self.key_id)
        identifier(self.domain)
        integer(self.signed_ms, 1, MAX_MS)
        digest(self.payload_sha256)
        if not re.fullmatch(r"[0-9a-f]{128}", self.signature_hex):
            raise ValueError("signature encoding")


def signing_bytes(key_id: str, domain: str, signed_ms: int, payload_sha256: str) -> bytes:
    return canonical_json(("SCORPION-APEX-EVIDENCE-v1", key_id, domain, signed_ms,
                           payload_sha256)).encode("utf-8")


def verify(claim: Claim, key: TrustKey, domain: str, role: str, payload_sha256: str) -> None:
    if (claim.key_id != key.key_id or key.role != role or claim.domain != domain
            or claim.payload_sha256 != digest(payload_sha256)):
        raise ValueError("claim scope mismatch")
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(key.public_hex)).verify(
            bytes.fromhex(claim.signature_hex),
            signing_bytes(claim.key_id, claim.domain, claim.signed_ms, claim.payload_sha256),
        )
    except InvalidSignature as exc:
        raise ValueError("invalid evidence signature") from exc


def distinct_keys(*keys: TrustKey) -> None:
    if len({k.key_id for k in keys}) != len(keys) or len({k.public_hex for k in keys}) != len(keys):
        raise ValueError("distinct evidence keys required")
