"""Offline checkpoint witness protocol for independent custody.

Transfer extension files through an approved private channel. Keep the signing
key and witness database off the execution host. A receipt attests hash-chain
continuity, not venue truth, independent custody, or permission to resume.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from .delivery import PaperDeliveryLedger, PaperRiskPolicy, _paper_digest
from .execution_meta_labels import _bounded_bytes, _fields, _hex, _stamp, _text, _unique_json
from .paper_evidence_collector import _private_write
from .provenance import canonical_json, stable_hash
from .session_service import _fsync_directory

GENESIS = "0"*64
_DOMAIN = b"scorpion.paper-checkpoint-receipt.v1\x00"
_MAX = 10_000
_MAX_BYTES = 32*1024*1024


@dataclass(frozen=True, slots=True)
class CheckpointReceipt:
    policy_sha256: str
    account_id: str
    session_date: str
    sequence: int
    head: str
    previous_receipt_sha256: str
    request_sha256: str
    accepted_at: datetime
    receipt_sha256: str
    authority: str = "RECOVERY_REVIEW_ONLY"
    independent_custody_verified: bool = False
    resume_authorized: bool = False
    authorizes_orders: bool = False


def _sequence(value: object, *, zero: bool = False) -> int:
    if type(value) is not int or not (0 if zero else 1) <= value <= _MAX:
        raise ValueError("witness sequence bound")
    return value


def _scope(data: dict[str, object], policy: PaperRiskPolicy) -> None:
    if (
        data["policy_sha256"] != policy.digest or data["account_id"] != policy.account_id
        or data["session_date"] != policy.session_date.isoformat()
    ):
        raise ValueError("witness policy or account scope")


def export_extension(
    *, ledger: PaperDeliveryLedger, anchor_sequence: int, anchor_head: str, output: Path,
) -> str:
    raw = canonical_json(ledger.checkpoint_extension(
        anchor_sequence=anchor_sequence, anchor_head=anchor_head,
    )).encode()
    _private_write(output, raw)
    return hashlib.sha256(raw).hexdigest()


def verify_extension(raw: bytes, policy: PaperRiskPolicy) -> tuple[int, str, int, str]:
    if not raw or len(raw) > _MAX_BYTES:
        raise ValueError("witness extension byte bound")
    data = _unique_json(raw)
    _fields(data, {
        "schema", "authority", "policy_sha256", "account_id", "session_date",
        "anchor_sequence", "anchor_head", "sequence", "head", "events",
    })
    if (
        data["schema"] != "scorpion.paper-checkpoint-extension.v1"
        or data["authority"] != "RECOVERY_REVIEW_ONLY"
    ):
        raise ValueError("witness extension schema")
    _scope(data, policy)
    start = _sequence(data["anchor_sequence"], zero=True)
    head = _paper_digest(_text(data["anchor_head"]))
    end = _sequence(data["sequence"])
    if start == 0 and head != GENESIS:
        raise ValueError("witness invalid genesis")
    events = data["events"]
    if not isinstance(events, list) or not start < end or len(events) != end-start:
        raise ValueError("witness event coverage")
    prior = head
    for seq, row in enumerate(events, start+1):
        if not isinstance(row, dict):
            raise ValueError("witness event schema")
        _fields(row, {"sequence", "kind", "payload_json", "previous_hash", "event_hash"})
        kind, payload = row["kind"], row["payload_json"]
        if (
            type(row["sequence"]) is not int or row["sequence"] != seq
            or not isinstance(payload, str) or len(payload) > 1024*1024
            or kind not in ("INIT", "DISPATCH", "OBSERVE", "CANCEL")
            or (kind == "INIT") != (seq == 1) or row["previous_hash"] != prior
        ):
            raise ValueError("witness event lineage")
        decoded = _unique_json(payload.encode())
        if canonical_json(decoded) != payload:
            raise ValueError("witness noncanonical event payload")
        if seq == 1 and decoded.get("policy_sha256") != policy.digest:
            raise ValueError("witness genesis policy mismatch")
        digest = stable_hash(("paper-delivery-v1", seq, kind, payload, prior))
        if row["event_hash"] != digest:
            raise ValueError("witness event digest mismatch")
        prior = digest
    if data["head"] != prior:
        raise ValueError("witness extension head mismatch")
    return start, head, end, prior


def verify_receipt(raw: bytes, *, public_key: bytes, policy: PaperRiskPolicy) -> CheckpointReceipt:
    if len(raw) > 65536 or len(public_key) != 32:
        raise ValueError("witness receipt bound")
    envelope = _unique_json(raw)
    _fields(envelope, {"payload", "signature"})
    data = envelope["payload"]
    if not isinstance(data, dict):
        raise ValueError("witness receipt payload")
    _fields(data, {
        "schema", "authority", "policy_sha256", "account_id", "session_date", "sequence",
        "head", "previous_receipt_sha256", "request_sha256", "accepted_at",
    })
    if (
        data["schema"] != "scorpion.paper-checkpoint-receipt.v1"
        or data["authority"] != "RECOVERY_REVIEW_ONLY"
    ):
        raise ValueError("witness receipt scope")
    _scope(data, policy)
    # The canonical envelope, including signature encoding, is the retained ID.
    if canonical_json(envelope).encode() != raw:
        raise ValueError("noncanonical witness receipt")
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(
            _hex(envelope["signature"], 64), _DOMAIN+canonical_json(data).encode(),
        )
    except Exception as exc:
        raise ValueError("witness receipt signature invalid") from exc
    return CheckpointReceipt(
        policy.digest, policy.account_id, policy.session_date.isoformat(),
        _sequence(data["sequence"]), _paper_digest(_text(data["head"])),
        _paper_digest(_text(data["previous_receipt_sha256"])),
        _paper_digest(_text(data["request_sha256"])), _stamp(data["accepted_at"]),
        hashlib.sha256(raw).hexdigest(),
    )


def _retained_receipts(
    db: sqlite3.Connection, public: bytes, policy: PaperRiskPolicy,
) -> bytes | None:
    """Validate every retained v1 receipt, including history before the newest pin."""
    prior: CheckpointReceipt | None = None
    latest: bytes | None = None
    total = 0
    for count, (sequence, value) in enumerate(
        db.execute("SELECT sequence,receipt FROM receipts ORDER BY sequence"), 1,
    ):
        if not isinstance(value, bytes) or count > _MAX:
            raise ValueError("witness retained history encoding or bound")
        total += len(value)
        if total > 64*1024*1024:
            raise ValueError("witness retained history bound")
        receipt = verify_receipt(value, public_key=public, policy=policy)
        if (
            type(sequence) is not int or sequence != receipt.sequence
            or receipt.previous_receipt_sha256 != (prior.receipt_sha256 if prior else GENESIS)
            or (prior is not None and (receipt.sequence <= prior.sequence
                                       or receipt.accepted_at < prior.accepted_at))
        ):
            raise ValueError("witness retained receipt lineage conflict")
        prior, latest = receipt, value
    return latest


def accept_extension(
    *, state_path: Path, raw: bytes, policy: PaperRiskPolicy, private_key: Ed25519PrivateKey,
    expected_previous_receipt: str, now: datetime,
) -> bytes:
    """CAS acceptance with retry of the identical request; state belongs to witness.

    An external latest-receipt pin is mandatory, including GENESIS at creation.
    Restore of an older witness DB remains detectable only with a recent pin.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("witness clock")
    expected_previous_receipt = _paper_digest(expected_previous_receipt)
    start, head, end, new_head = verify_extension(raw, policy)
    request_hash = hashlib.sha256(raw).hexdigest()
    public = private_key.public_key().public_bytes_raw()
    # An exclusive private file is created only if absent. Never replace a store.
    if not state_path.exists():
        if expected_previous_receipt != GENESIS:
            raise ValueError("witness state absent for retained receipt")
        try:
            fd = os.open(state_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        except FileExistsError:
            pass
    if state_path.is_symlink() or not state_path.is_file():
        raise ValueError("witness state path")
    if os.name == "posix" and state_path.stat().st_mode & 0o077:
        raise ValueError("witness state must be private")
    with closing(sqlite3.connect(state_path, isolation_level=None, timeout=5)) as db:
        # Separate witness DB uses rollback journal, not WAL. Commit before reply.
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS receipts ("
            "sequence INTEGER PRIMARY KEY, receipt BLOB NOT NULL)"
        )
        previous_raw = _retained_receipts(db, public, policy)
        if previous_raw is None:
            if expected_previous_receipt != GENESIS or start != 0 or head != GENESIS:
                raise ValueError("witness genesis or retained receipt mismatch")
        else:
            previous = verify_receipt(previous_raw, public_key=public, policy=policy)
            if (
                previous.request_sha256 == request_hash
                and expected_previous_receipt in (
                    previous.previous_receipt_sha256, previous.receipt_sha256,
                )
            ):
                db.execute("COMMIT")
                return previous_raw
            if (
                previous.receipt_sha256 != expected_previous_receipt
                or (start, head) != (previous.sequence, previous.head)
                or now < previous.accepted_at
            ):
                raise ValueError("witness stale pin, fork, or clock regression")
        data = {
            "schema": "scorpion.paper-checkpoint-receipt.v1",
            "authority": "RECOVERY_REVIEW_ONLY", "policy_sha256": policy.digest,
            "account_id": policy.account_id, "session_date": policy.session_date.isoformat(),
            "sequence": end, "head": new_head,
            "previous_receipt_sha256": expected_previous_receipt,
            "request_sha256": request_hash, "accepted_at": now.astimezone(UTC),
        }
        signature = private_key.sign(_DOMAIN+canonical_json(data).encode()).hex()
        receipt = canonical_json({"payload": data, "signature": signature}).encode()
        db.execute("INSERT INTO receipts VALUES (?,?)", (end, receipt))
        db.execute("COMMIT")
        _fsync_directory(state_path.parent)
        return receipt


def accept_file(
    *, extension: Path, extension_pin: str, state_path: Path, policy: PaperRiskPolicy,
    key_path: Path, expected_previous_receipt: str, output: Path,
) -> CheckpointReceipt:
    if os.name == "posix" and key_path.stat().st_mode & 0o077:
        raise ValueError("witness key must be private")
    private = Ed25519PrivateKey.from_private_bytes(_bounded_bytes(key_path, 32))
    raw = _bounded_bytes(extension, _MAX_BYTES)
    if hashlib.sha256(raw).hexdigest() != extension_pin:
        raise ValueError("witness extension pin mismatch")
    result = accept_extension(
        state_path=state_path, raw=raw, policy=policy, private_key=private,
        expected_previous_receipt=expected_previous_receipt, now=datetime.now(UTC),
    )
    if output.exists():
        if _bounded_bytes(output, 65536) != result:
            raise ValueError("witness output conflict")
    else:
        _private_write(output, result)
    return verify_receipt(result, public_key=private.public_key().public_bytes_raw(), policy=policy)
