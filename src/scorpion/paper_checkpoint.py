"""Independent paper-ledger witness protocol and consistent recovery copies.

The execution host exports hash-chain extensions. A separately operated
witness retains them and signs receipts. A signature proves acceptance by
the pinned key, not physical custody independence or external broker truth.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import stat
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .delivery import PaperDeliveryLedger, PaperRiskPolicy
from .execution_meta_labels import _bounded_bytes, _fields, _hex, _stamp, _text, _unique_json
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash

GENESIS = "0" * 64
MAX_CHECKPOINT_BYTES = 16 << 20
MAX_RECEIPT_BYTES = 8192
_DOMAIN = b"scorpion.paper-checkpoint-receipt.v2\0"
_MAX_WITNESS_BYTES = 64 << 20
_MAX_BACKUP_BYTES = 64 << 20
_SCHEMA = """
CREATE TABLE witness_identity (singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    trust_sha256 TEXT NOT NULL);
CREATE TABLE witness_receipts (ordinal INTEGER PRIMARY KEY, request_sha256 TEXT NOT NULL UNIQUE,
    request_bytes BLOB NOT NULL, receipt_bytes BLOB NOT NULL);
CREATE TRIGGER witness_no_update BEFORE UPDATE ON witness_receipts
BEGIN SELECT RAISE(ABORT,'witness_append_only'); END;
CREATE TRIGGER witness_no_delete BEFORE DELETE ON witness_receipts
BEGIN SELECT RAISE(ABORT,'witness_append_only'); END;
"""


def _digest(value: object) -> str:
    _hex(value, 32)
    return cast(str, value)


def _integer(value: object, *, zero: bool = False) -> int:
    if type(value) is not int or not (0 if zero else 1) <= value <= 10_000:
        raise ValueError("checkpoint sequence bound")
    return value


def _now(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("checkpoint clock must be aware")
    return value.astimezone(UTC)


def _bytes(data: object) -> bytes:
    return canonical_json(data).encode("utf-8")


def require_private_regular_file(path: Path) -> None:
    """Refuse symlinks, special files and group/world access on POSIX hosts."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or (os.name == "posix" and info.st_mode & 0o077):
        raise ValueError("custody file must be private and regular")


def load_witness_private_key(path: Path) -> Ed25519PrivateKey:
    require_private_regular_file(path)
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or (os.name == "posix" and info.st_mode & 0o077):
            raise ValueError("custody signing key must be private and regular")
        return Ed25519PrivateKey.from_private_bytes(handle.read(33))


@dataclass(frozen=True, slots=True)
class CheckpointTrust:
    digest: str
    account_ref: str
    session_date: date
    risk_sha256: str
    witness_id: str
    public_key: bytes
    client_certificate_sha256: str
    endpoint: str
    registered: datetime
    expires: datetime


@dataclass(frozen=True, slots=True)
class WitnessReceipt:
    receipt_sha256: str
    request_sha256: str
    previous_receipt_sha256: str
    sequence: int
    ledger_head: str
    captured_at: datetime
    witnessed_at: datetime
    witness_id: str
    witness_signature_verified: bool = True
    custody_independence_verified: bool = False
    authorizes_orders: bool = False
    resume_authorized: bool = False


def load_checkpoint_trust(path: Path, pin: str) -> CheckpointTrust:
    raw = _bounded_bytes(path, 8192)
    if hashlib.sha256(raw).hexdigest() != _digest(pin):
        raise ValueError("checkpoint trust pin mismatch")
    obj = _unique_json(raw)
    _fields(obj, {
        "schema", "authority", "account_ref", "session_date", "risk_sha256", "witness_id",
        "witness_public_key_hex", "client_certificate_sha256", "endpoint",
        "registered_ts_utc", "expires_ts_utc",
    })
    if obj["schema"] != "scorpion.paper-checkpoint-trust.v1" or (
        obj["authority"] != "CHECKPOINT_ONLY"
    ):
        raise ValueError("checkpoint trust schema")
    endpoint = _text(obj["endpoint"])
    url = urlsplit(endpoint)
    if (
        url.scheme != "https" or not url.hostname or url.username or url.password
        or url.query or url.fragment or url.path != "/v2/paper-checkpoints"
        or (url.port is not None and not 1 <= url.port <= 65535)
    ):
        raise ValueError("checkpoint endpoint must be pinned HTTPS")
    registered, expires = _stamp(obj["registered_ts_utc"]), _stamp(obj["expires_ts_utc"])
    day = date.fromisoformat(_text(obj["session_date"]))
    from .session_calendar import session_hours

    hours = session_hours(day)
    if hours is None or not registered < hours[0] < expires or expires > hours[1] + timedelta(days=7):
        raise ValueError("checkpoint trust must predate session and have bounded expiry")
    return CheckpointTrust(
        pin, _text(obj["account_ref"]), day, _digest(obj["risk_sha256"]),
        _text(obj["witness_id"]), _hex(obj["witness_public_key_hex"], 32),
        _digest(obj["client_certificate_sha256"]), endpoint, registered, expires,
    )


def _scope(trust: CheckpointTrust) -> dict[str, object]:
    return {
        "trust_sha256": trust.digest, "account_ref": trust.account_ref,
        "session_date": trust.session_date.isoformat(), "risk_sha256": trust.risk_sha256,
        "witness_id": trust.witness_id,
    }


def verify_witness_receipt(
    raw: bytes, trust: CheckpointTrust, *, expected_pin: str | None = None,
    as_of: datetime | None = None,
) -> WitnessReceipt:
    if not 0 < len(raw) <= MAX_RECEIPT_BYTES:
        raise ValueError("checkpoint receipt bound")
    digest = hashlib.sha256(raw).hexdigest()
    if expected_pin is not None and digest != _digest(expected_pin):
        raise ValueError("checkpoint receipt pin mismatch")
    obj = _unique_json(raw)
    _fields(obj, {"receipt", "signature_hex"})
    body = obj["receipt"]
    if not isinstance(body, dict):
        raise ValueError("checkpoint receipt body")
    _fields(body, {
        "schema", "authority", *_scope(trust), "request_sha256", "previous_receipt_sha256",
        "sequence", "ledger_head", "captured_ts_utc", "witnessed_ts_utc",
    })
    if (
        body["schema"] != "scorpion.paper-checkpoint-receipt.v2"
        or body["authority"] != "CHECKPOINT_ONLY"
        or any(body[key] != value for key, value in _scope(trust).items())
        or raw != _bytes(obj)
    ):
        raise ValueError("checkpoint receipt scope or encoding")
    try:
        Ed25519PublicKey.from_public_bytes(trust.public_key).verify(
            _hex(obj["signature_hex"], 64), _DOMAIN + _bytes(body),
        )
    except InvalidSignature as exc:
        raise ValueError("checkpoint witness signature invalid") from exc
    captured, witnessed = _stamp(body["captured_ts_utc"]), _stamp(body["witnessed_ts_utc"])
    if not trust.registered <= captured <= witnessed <= trust.expires or (
        as_of is not None and witnessed > _now(as_of)
    ):
        raise ValueError("checkpoint receipt chronology")
    return WitnessReceipt(
        digest, _digest(body["request_sha256"]), _digest(body["previous_receipt_sha256"]),
        _integer(body["sequence"]), _digest(body["ledger_head"]), captured, witnessed,
        trust.witness_id,
    )


def _validate_request(
    raw: bytes, trust: CheckpointTrust, prior: WitnessReceipt | None,
) -> dict[str, object]:
    if not 0 < len(raw) <= MAX_CHECKPOINT_BYTES:
        raise ValueError("checkpoint request bound")
    obj = _unique_json(raw)
    _fields(obj, {
        "schema", "authority", *_scope(trust), "previous_receipt_sha256",
        "anchor_sequence", "anchor_head", "sequence", "ledger_head", "captured_ts_utc", "events",
    })
    if (
        obj["schema"] != "scorpion.paper-checkpoint-request.v2"
        or obj["authority"] != "CHECKPOINT_ONLY"
        or any(obj[key] != value for key, value in _scope(trust).items())
        or raw != _bytes(obj)
        or _digest(obj["previous_receipt_sha256"]) != (prior.receipt_sha256 if prior else GENESIS)
    ):
        raise ValueError("checkpoint request scope or witness compare-and-swap conflict")
    sequence = _integer(obj["anchor_sequence"], zero=True)
    head = _digest(obj["anchor_head"])
    if (sequence, head) != ((prior.sequence, prior.ledger_head) if prior else (0, GENESIS)):
        raise ValueError("checkpoint does not extend witness anchor")
    events = obj["events"]
    if not isinstance(events, list) or not 1 <= len(events) <= 10_000:
        raise ValueError("checkpoint extension must contain new events")
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("checkpoint event object")
        _fields(event, {"sequence", "kind", "payload_json", "previous_hash", "event_hash"})
        sequence += 1
        kind, payload = _text(event["kind"]), event["payload_json"]
        if kind not in {"INIT", "DISPATCH", "OBSERVE", "CANCEL"} or not isinstance(payload, str):
            raise ValueError("checkpoint event kind or payload")
        if len(payload.encode("utf-8")) > 512 << 10:
            raise ValueError("checkpoint event byte bound")
        decoded = _unique_json(payload.encode("utf-8"))
        if canonical_json(decoded) != payload:
            raise ValueError("checkpoint event noncanonical payload")
        if sequence == 1:
            if kind != "INIT" or decoded.get("policy_sha256") != trust.risk_sha256:
                raise ValueError("checkpoint genesis policy mismatch")
        elif kind == "INIT":
            raise ValueError("checkpoint duplicate initialization")
        digest = stable_hash(("paper-delivery-v1", sequence, kind, payload, head))
        if (
            _integer(event["sequence"]) != sequence or event["previous_hash"] != head
            or event["event_hash"] != digest
        ):
            raise ValueError("checkpoint extension hash mismatch")
        head = digest
    if (_integer(obj["sequence"]), _digest(obj["ledger_head"])) != (sequence, head):
        raise ValueError("checkpoint candidate head mismatch")
    captured = _stamp(obj["captured_ts_utc"])
    if not trust.registered <= captured <= trust.expires or (
        prior is not None and captured < prior.witnessed_at
    ):
        raise ValueError("checkpoint capture chronology")
    return obj


def prepare_checkpoint(
    *, ledger_path: Path, policy: PaperRiskPolicy, trust: CheckpointTrust,
    captured_at: datetime, previous_receipt: bytes | None = None,
    previous_pin: str | None = None,
) -> bytes:
    if (previous_receipt is None) != (previous_pin is None):
        raise ValueError("previous checkpoint receipt and independent pin required together")
    if (policy.account_id, policy.session_date, policy.digest) != (
        trust.account_ref, trust.session_date, trust.risk_sha256,
    ):
        raise ValueError("checkpoint ledger policy scope")
    prior = verify_witness_receipt(
        previous_receipt, trust, expected_pin=previous_pin, as_of=captured_at,
    ) if previous_receipt is not None else None
    report, events = PaperDeliveryLedger(ledger_path, policy).checkpoint_suffix(
        anchor_sequence=prior.sequence if prior else 0,
        anchor_head=prior.ledger_head if prior else GENESIS,
    )
    raw = _bytes({
        "schema": "scorpion.paper-checkpoint-request.v2", "authority": "CHECKPOINT_ONLY",
        **_scope(trust), "previous_receipt_sha256": prior.receipt_sha256 if prior else GENESIS,
        "anchor_sequence": prior.sequence if prior else 0,
        "anchor_head": prior.ledger_head if prior else GENESIS,
        "sequence": report.events, "ledger_head": report.chain_sha256,
        "captured_ts_utc": _now(captured_at).isoformat(), "events": events,
    })
    _validate_request(raw, trust, prior)
    return raw


class PaperCheckpointWitness:
    """Single-session append-only custody service, run on the independent host.

    Initialization is explicit and exclusive. A missing database cannot silently
    create a new history. Each acceptance validates stored receipt signatures,
    the retained request chain and the caller's expected previous receipt.
    """

    def __init__(self, path: Path, trust: CheckpointTrust, key: Ed25519PrivateKey) -> None:
        if key.public_key().public_bytes_raw() != trust.public_key:
            raise ValueError("witness private key does not match pinned trust")
        if path.is_symlink() or not path.is_file():
            raise ValueError("witness must be explicitly initialized")
        require_private_regular_file(path)
        self.path, self.trust, self.key = path, trust, key

    @staticmethod
    def initialize(path: Path, trust: CheckpointTrust) -> None:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        try:
            with closing(sqlite3.connect(path)) as db:
                if db.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                    raise ValueError("witness requires rollback journal")
                db.execute("PRAGMA synchronous=EXTRA")
                if db.execute("PRAGMA synchronous").fetchone() != (3,):
                    raise ValueError("witness requires directory-synchronous commits")
                db.executescript(_SCHEMA)
                db.execute("INSERT INTO witness_identity VALUES (1,?)", (trust.digest,))
                db.commit()
            with path.open("rb") as handle:
                os.fsync(handle.fileno())
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except BaseException:
            # Preserve a partial initialization for operator diagnosis. Never auto-reset custody.
            raise

    def _connect(self) -> sqlite3.Connection:
        if self.path.is_symlink() or not self.path.is_file():
            raise ValueError("witness database missing or replaced")
        require_private_regular_file(self.path)
        db = sqlite3.connect(
            self.path.resolve().as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=5,
        )
        try:
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("witness requires rollback journal; operator review required")
            db.execute("PRAGMA synchronous=EXTRA")
            if db.execute("PRAGMA synchronous").fetchone() != (3,):
                raise ValueError("witness requires directory-synchronous commits")
            db.execute("PRAGMA busy_timeout=5000")
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,
                        MAX_CHECKPOINT_BYTES + MAX_RECEIPT_BYTES + 65536)
            return db
        except BaseException:
            db.close()
            raise

    def _history(
        self, db: sqlite3.Connection,
    ) -> tuple[WitnessReceipt | None, bytes | None, int, int]:
        identity = db.execute("SELECT singleton,trust_sha256 FROM witness_identity").fetchall()
        if identity != [(1, self.trust.digest)]:
            raise ValueError("witness database trust mismatch")
        prior, prior_raw = None, None
        total, count = 0, 0
        for ordinal, request_hash, request_raw, receipt_raw in db.execute(
            "SELECT ordinal,request_sha256,request_bytes,receipt_bytes "
            "FROM witness_receipts ORDER BY ordinal"
        ):
            count += 1
            if not isinstance(request_raw, bytes) or not isinstance(receipt_raw, bytes):
                raise ValueError("witness stored encoding")
            total += len(request_raw) + len(receipt_raw)
            if ordinal != count or count > 10_000 or total > _MAX_WITNESS_BYTES:
                raise ValueError("witness history bound or sequence")
            request = _validate_request(request_raw, self.trust, prior)
            current = verify_witness_receipt(receipt_raw, self.trust)
            if (
                current.request_sha256 != hashlib.sha256(request_raw).hexdigest()
                or request_hash != current.request_sha256
                or current.previous_receipt_sha256 != (prior.receipt_sha256 if prior else GENESIS)
                or (current.sequence, current.ledger_head) != (
                    request["sequence"], request["ledger_head"],
                )
                or current.captured_at != _stamp(request["captured_ts_utc"])
                or (prior is not None and current.witnessed_at < prior.witnessed_at)
            ):
                raise ValueError("witness retained history conflict")
            prior, prior_raw = current, receipt_raw
        return prior, prior_raw, total, count

    def accept(self, raw: bytes, *, now: datetime) -> bytes:
        now = _now(now)
        if not 0 < len(raw) <= MAX_CHECKPOINT_BYTES:
            raise ValueError("checkpoint request bound")
        request_hash = hashlib.sha256(raw).hexdigest()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            prior, prior_raw, total, count = self._history(db)
            if prior is not None and request_hash == prior.request_sha256:
                assert prior_raw is not None
                return prior_raw  # Lost reply: exact last-request retry is idempotent.
            obj = _validate_request(raw, self.trust, prior)
            captured = _stamp(obj["captured_ts_utc"])
            if not captured <= now <= self.trust.expires or now - captured > timedelta(minutes=5):
                raise ValueError("checkpoint witness freshness")
            if prior is not None and now < prior.witnessed_at:
                raise ValueError("checkpoint witness clock regression")
            body = {
                "schema": "scorpion.paper-checkpoint-receipt.v2", "authority": "CHECKPOINT_ONLY",
                **_scope(self.trust), "request_sha256": request_hash,
                "previous_receipt_sha256": obj["previous_receipt_sha256"],
                "sequence": obj["sequence"], "ledger_head": obj["ledger_head"],
                "captured_ts_utc": obj["captured_ts_utc"], "witnessed_ts_utc": now.isoformat(),
            }
            receipt = _bytes({
                "receipt": body, "signature_hex": self.key.sign(_DOMAIN + _bytes(body)).hex(),
            })
            verify_witness_receipt(receipt, self.trust, as_of=now)
            if total + len(raw) + len(receipt) > _MAX_WITNESS_BYTES or count >= 10_000:
                raise ValueError("witness capacity exhausted")
            db.execute("INSERT INTO witness_receipts VALUES (?,?,?,?)", (
                count + 1, request_hash, raw, receipt,
            ))
            db.execute("COMMIT")
            return receipt


def consistent_ledger_backup(
    *, ledger_path: Path, policy: PaperRiskPolicy, expected_head: str, output: Path,
) -> str:
    """SQLite backup API preserves committed WAL state; validate the copy before publication."""
    _digest(expected_head)
    fd, name = tempfile.mkstemp(prefix=".paper-backup-", dir=output.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        with closing(sqlite3.connect(
            ledger_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5,
        )) as source, closing(sqlite3.connect(temporary)) as target:
            source.execute("PRAGMA query_only=ON")
            page_size = int(source.execute("PRAGMA page_size").fetchone()[0])
            pages = int(source.execute("PRAGMA page_count").fetchone()[0])
            if not 512 <= page_size <= 65536 or page_size & (page_size-1) or (
                pages*page_size > _MAX_BACKUP_BYTES
            ):
                raise ValueError("paper ledger backup byte bound")
            started = time.monotonic()

            def progress(status: int, remaining: int, total: int) -> None:
                if total*page_size > _MAX_BACKUP_BYTES or time.monotonic() - started > 10:
                    raise ValueError("paper ledger backup resource bound")

            source.backup(target, pages=128, progress=progress, sleep=0.01)
            if target.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("paper ledger backup integrity")
        PaperDeliveryLedger(temporary, policy).inspect_status(expected_head=expected_head)
        return publish_private_artifact(output, _bounded_bytes(temporary, _MAX_BACKUP_BYTES),
                                        limit=_MAX_BACKUP_BYTES)
    finally:
        temporary.unlink(missing_ok=True)
