"""Externally authorized exact-prefix capture commits and idempotent recovery.

The witness must independently hold and validate its checkpoint. This module
never derives authority from a local journal, and never possesses a witness
signing key, vendor credential, or order capability.
"""
from __future__ import annotations

import os
import stat
from contextlib import closing
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .execution_meta_labels import _fields, _hex
from .institutional_capture_spool import MAX_SEGMENT_BYTES, MAX_SEGMENTS, _object, _scan
from .institutional_evidence_vault import _read
from .institutional_filings import MAX_NS
from .market_asset_memory import GENESIS, _connect
from .market_intelligence_assets import digest, integer
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash

AUTHORIZATION = "scorpion.capture-checkpoint-authorization.v1"
RECEIPT = "scorpion.capture-checkpoint-receipt.v1"
MAX_BATCH = 64
MAX_AUTHORIZATION_NS = 86_400*10**9


def signing_bytes(payload: dict[str, Any]) -> bytes:
    return b"scorpion.capture-checkpoint.v1\0"+canonical_json(payload).encode()


def _private_directory(path: Path) -> None:
    st = path.lstat()
    if (not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077):
        raise ValueError("private checkpoint directory required")


def _validate(payload: dict[str, Any], policy: dict[str, Any], pin: str) -> tuple[int, int]:
    _fields(payload, {"schema", "authority", "policy_sha256", "prior_head", "prior_segments",
                      "target_head", "target_segments", "issued_ns", "expires_ns"})
    if (payload["schema"], payload["authority"], payload["policy_sha256"]) != (
            AUTHORIZATION, "RESEARCH_ONLY", digest(pin)):
        raise ValueError("checkpoint authorization scope")
    if stable_hash(policy) != pin:
        raise ValueError("checkpoint policy binding")
    start = integer(payload["prior_segments"], 0, MAX_SEGMENTS-1)
    finish = integer(payload["target_segments"], start+1, min(MAX_SEGMENTS, start+MAX_BATCH))
    prior, target = digest(payload["prior_head"]), digest(payload["target_head"])
    if (prior == GENESIS) != (start == 0) or target in (prior, GENESIS):
        raise ValueError("checkpoint head transition")
    issued = integer(payload["issued_ns"], policy["valid_from_ns"], policy["valid_until_ns"])
    integer(payload["expires_ns"], issued+1,
            min(MAX_NS, issued+MAX_AUTHORIZATION_NS, policy["valid_until_ns"]))
    return start, finish


def propose(path: Path, spool: Path, policy: dict[str, Any], pin: str, *,
            prior_head: str, issued_ns: int, expires_ns: int, segments: int) -> dict[str, Any]:
    """Preview exact contiguous prefix on the witness's separately verified copy.

    No mutation or signature. Every requested segment must exist; a short
    prefix is not silently authorized. The witness signs only after checking
    source provenance/entitlement and retaining the signed payload externally.
    """
    count = integer(segments, 1, MAX_BATCH)
    _private_directory(spool)
    integer(issued_ns, 1, MAX_NS)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        state = _scan(db, policy, pin, prior_head, issued_ns)
        start = state.segments
        integer(start+count, 1, MAX_SEGMENTS)
        for ordinal in range(start+1, start+count+1):
            raw = _read(spool/f"segment-{ordinal:08d}.json", MAX_SEGMENT_BYTES, private=True)
            state.add(_object(raw), issued_ns)
        payload = {"schema": AUTHORIZATION, "authority": "RESEARCH_ONLY",
                   "policy_sha256": pin, "prior_head": prior_head, "prior_segments": start,
                   "target_head": state.head, "target_segments": state.segments,
                   "issued_ns": issued_ns, "expires_ns": expires_ns}
        _validate(payload, policy, pin)
        return payload


def apply(path: Path, spool: Path, policy: dict[str, Any], pin: str,
          envelope: dict[str, Any], *, witness_key: str, as_of_ns: int) -> dict[str, Any]:
    """Commit only the independently signed prefix or recover its exact receipt.

    Neither expiration nor a missing receipt permits a different commit. After
    expiration, only an already committed target may be verified (read-only).
    All signature, scope, and prefix failures roll back the transaction.
    """
    _fields(envelope, {"payload", "signature"})
    payload = envelope["payload"]
    if not isinstance(payload, dict):
        raise ValueError("checkpoint authorization object")
    start, finish = _validate(payload, policy, pin)
    witness = _hex(witness_key, 32)
    if witness in (_hex(policy["producer_key"], 32), _hex(policy["reviewer_key"], 32)):
        raise ValueError("distinct checkpoint witness key required")
    try:
        Ed25519PublicKey.from_public_bytes(witness).verify(
            _hex(envelope["signature"], 64), signing_bytes(payload))
    except InvalidSignature as exc:
        raise ValueError("checkpoint witness signature") from exc
    issued = payload["issued_ns"]
    now = integer(as_of_ns, issued, MAX_NS)
    _private_directory(spool)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        # Count only selects the branch. The full replay verifies the signed
        # head, cryptographic chain, and exact sequence length in either case.
        count = db.execute("SELECT COUNT(*) FROM capture_segments").fetchone()[0]
        if count == start:
            if now > payload["expires_ns"]:
                raise ValueError("checkpoint authorization expired")
            state = _scan(db, policy, pin, payload["prior_head"], issued)
            for ordinal in range(start+1, finish+1):
                raw = _read(spool/f"segment-{ordinal:08d}.json", MAX_SEGMENT_BYTES, private=True)
                state.add(_object(raw), issued)
                db.execute("INSERT INTO capture_segments VALUES (?,?,?)",
                           (state.segments, state.head, raw))
            if (state.head, state.segments) != (payload["target_head"], finish):
                raise ValueError("authorized target mismatch")
        elif count == finish:
            state = _scan(db, policy, pin, payload["target_head"], issued)
            previous = GENESIS if not start else db.execute(
                "SELECT head FROM capture_segments WHERE seq=?", (start,)).fetchone()[0]
            if previous != payload["prior_head"] or state.segments != finish:
                raise ValueError("authorized prior mismatch")
        else:
            raise ValueError("checkpoint sequence conflict")
        admission = state.report()
    # Deliberately deterministic after commit, including recovery after expiry.
    # The signed authorization rather than a worker wall clock is the receipt's
    # clock reference. No local self-attestation of source or exchange truth.
    report = {"schema": RECEIPT, "authority": "RESEARCH_ONLY",
              "authorization_sha256": stable_hash(envelope),
              "witness_key_sha256": stable_hash(witness_key), "policy_sha256": pin,
              "prior_head": payload["prior_head"], "prior_segments": start,
              "target_head": payload["target_head"], "target_segments": finish,
              "admission": admission, "vendor_authenticity_verified": False,
              "trusted_timestamp_verified": False, "authorizes_orders": False,
              "authorizes_redistribution": False, "authorizes_model_promotion": False}
    return {**report, "report_sha256": stable_hash(report)}


def publish_receipt(directory: Path, report: dict[str, Any]) -> Path:
    """No-clobber deterministic receipt with a recoverable publication boundary."""
    _private_directory(directory)
    pin = digest(report["authorization_sha256"])
    destination = directory/f"{pin}.json"
    raw = canonical_json(report).encode()
    try:
        publish_private_artifact(destination, raw, limit=64 << 10)
    except FileExistsError:
        # Never overwrite or trust an unrelated pre-existing artifact.
        fd = os.open(destination, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_mode & 0o077 or handle.read((64 << 10)+1) != raw):
                raise ValueError("checkpoint receipt conflict") from None
            os.fsync(handle.fileno())
        parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    return destination
