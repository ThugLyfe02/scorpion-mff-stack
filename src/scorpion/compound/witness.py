"""Independent, privacy-minimized Ed25519 continuity witness.

The witness sees record commitments and ingestion clocks, never event contents.
It signs its reception of an authenticated contiguous extension, not the truth
of the source event, source timestamp, or an externally certified clock. Its
private key and append-only journal belong on an independently controlled host.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .ledger import GENESIS, SCHEMA_VERSION, IntegrityError, Lake, canonical, digest, utc
from .wire import MAX_WIRE, publish

SCHEMA = "scorpion.continuity-witness.v1"
MAX_HEADERS = 10000
SQL = """
CREATE TABLE IF NOT EXISTS witness_identity (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1), body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS witness_receipts (
    first_sequence INTEGER PRIMARY KEY, end_sequence INTEGER NOT NULL UNIQUE,
    request_id TEXT NOT NULL UNIQUE, receipt_id TEXT NOT NULL UNIQUE,
    request TEXT NOT NULL, receipt TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS witness_identity_no_update BEFORE UPDATE ON witness_identity
BEGIN SELECT RAISE(ABORT,'pinned witness identity'); END;
CREATE TRIGGER IF NOT EXISTS witness_identity_no_delete BEFORE DELETE ON witness_identity
BEGIN SELECT RAISE(ABORT,'pinned witness identity'); END;
CREATE TRIGGER IF NOT EXISTS witness_receipts_no_update BEFORE UPDATE ON witness_receipts
BEGIN SELECT RAISE(ABORT,'immutable witness receipt'); END;
CREATE TRIGGER IF NOT EXISTS witness_receipts_no_delete BEFORE DELETE ON witness_receipts
BEGIN SELECT RAISE(ABORT,'immutable witness receipt'); END;
"""


def _hash(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise IntegrityError("invalid witness commitment")
    return value


def _sequence(x: Any) -> int:
    if type(x) is not int or not 0 <= x < 2**63:
        raise IntegrityError("invalid witness sequence")
    return x


def _stream(x: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", x):
        raise ValueError("explicit safe witness stream required")
    return x


def _stamp(x: Any) -> str:
    if not isinstance(x, str) or utc(x) != x:
        raise IntegrityError("witness times must use canonical UTC")
    return x


def _anchor(x: Any) -> tuple[int, str]:
    if not isinstance(x, list) or len(x) != 2:
        raise IntegrityError("invalid witness anchor")
    seq, head = _sequence(x[0]), _hash(x[1])
    if (seq == 0) != (head == GENESIS):
        raise IntegrityError("invalid genesis anchor")
    return seq, head


def key_id(key: Ed25519PublicKey) -> str:
    return hashlib.sha256(key.public_bytes_raw()).hexdigest()


def read_public(path: Path) -> Ed25519PublicKey:
    if path.is_symlink() or not path.is_file():
        raise ValueError("public key must be a regular file")
    return Ed25519PublicKey.from_public_bytes(bytes.fromhex(path.read_text().strip()))


def read_private(path: Path) -> Ed25519PrivateKey:
    # Check the opened file to avoid following symlinks or inspecting a
    # different inode than the one from which the key is read.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise ValueError("private key requires owner-only regular file")
        data = handle.read(128)
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(data.decode().strip()))


def _exclusive(path: Path, contents: bytes, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "wb") as handle:
        handle.write(contents)
        handle.flush()
        os.fsync(handle.fileno())
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def generate_key(private_path: Path) -> dict[str, Any]:
    """Never return or log private key material. Public key can be exported later."""
    key = Ed25519PrivateKey.generate()
    _exclusive(private_path, key.private_bytes_raw().hex().encode() + b"\n", 0o600)
    return {"public_key_id": key_id(key.public_key()), "private_key_created": True}


def export_public(private_path: Path, destination: Path) -> str:
    key = read_private(private_path).public_key()
    _exclusive(destination, key.public_bytes_raw().hex().encode() + b"\n", 0o644)
    return key_id(key)


def signed(
    kind: str,
    stream: str,
    payload: dict[str, Any],
    private: Ed25519PrivateKey,
) -> dict[str, Any]:
    if kind not in {"REQUEST", "RECEIPT"}:
        raise ValueError("invalid witness message kind")
    body = {
        "schema": SCHEMA,
        "kind": kind,
        "stream": _stream(stream),
        "signer": key_id(private.public_key()),
        "payload": payload,
    }
    return {**body, "signature": private.sign(canonical(body).encode()).hex()}


def verify_signature(
    message: Any,
    kind: str,
    stream: str,
    public: Ed25519PublicKey,
) -> dict[str, Any]:
    if (
        not isinstance(message, dict)
        or set(message) != {"schema", "kind", "stream", "signer", "payload", "signature"}
        or message["schema"] != SCHEMA
        or message["kind"] != kind
        or message["stream"] != _stream(stream)
        or message["signer"] != key_id(public)
        or not isinstance(message["payload"], dict)
        or not isinstance(message["signature"], str)
        or not re.fullmatch(r"[0-9a-f]{128}", message["signature"])
    ):
        raise IntegrityError("invalid witness message identity")
    try:
        public.verify(
            bytes.fromhex(message["signature"]),
            canonical({k: v for k, v in message.items() if k != "signature"}).encode(),
        )
    except InvalidSignature as exc:
        raise IntegrityError("invalid Ed25519 witness signature") from exc
    return dict(message["payload"])


@dataclass(frozen=True, slots=True)
class State:
    sequence: int = 0
    head: str = GENESIS
    last_ingested: str = ""
    receipt_id: str = GENESIS
    witnessed_at: str = ""

    @property
    def anchor(self) -> list[Any]:
        return [self.sequence, self.head]


def check_request(
    message: dict[str, Any],
    state: State,
    stream: str,
    producer: Ed25519PublicKey,
) -> tuple[dict[str, Any], State]:
    p = verify_signature(message, "REQUEST", stream, producer)
    if (
        set(p) != {"start", "end", "previous_receipt_id", "headers", "last_ingested"}
        or _anchor(p["start"]) != (state.sequence, state.head)
        or p["previous_receipt_id"] != state.receipt_id
        or not isinstance(p["headers"], list)
        or not 1 <= len(p["headers"]) <= MAX_HEADERS
    ):
        raise IntegrityError("witness request forks, gaps or exceeds proof budget")
    previous, last_stamp = state.head, state.last_ingested
    seq = state.sequence
    for h in p["headers"]:
        seq += 1
        if (
            not isinstance(h, dict)
            or set(h) != {"sequence", "event_id", "ingested", "previous", "record_hash"}
            or _sequence(h["sequence"]) != seq
            or h["previous"] != previous
            or _stamp(h["ingested"]) < last_stamp
        ):
            raise IntegrityError("noncontiguous or regressed witness proof")
        expected = digest(
            {
                "version": SCHEMA_VERSION,
                "seq": seq,
                "event_id": _hash(h["event_id"]),
                "ingested": h["ingested"],
                "previous": previous,
            }
        )
        if _hash(h["record_hash"]) != expected:
            raise IntegrityError("record commitment does not reproduce")
        previous, last_stamp = expected, h["ingested"]
    if _anchor(p["end"]) != (seq, previous) or p["last_ingested"] != last_stamp:
        raise IntegrityError("proof endpoint mismatch")
    return p, State(seq, previous, last_stamp)


def check_receipt(
    message: dict[str, Any],
    stream: str,
    witness: Ed25519PublicKey,
) -> dict[str, Any]:
    p = verify_signature(message, "RECEIPT", stream, witness)
    if (
        set(p)
        != {
            "start",
            "end",
            "request_id",
            "previous_receipt_id",
            "last_ingested",
            "received_at",
            "producer_key_id",
            "scope",
            "execution_authority",
        }
        or _anchor(p["start"])[0] >= _anchor(p["end"])[0]
        or _hash(p["request_id"]) == GENESIS
        or _hash(p["producer_key_id"]) == GENESIS
        or p["scope"] != "WITNESS_LOCAL_CLOCK_UNATTESTED"
        or p["execution_authority"] is not False
    ):
        raise IntegrityError("invalid witness receipt")
    _hash(p["previous_receipt_id"])
    _stamp(p["last_ingested"])
    _stamp(p["received_at"])
    return p


def _pair(
    request: dict[str, Any],
    receipt: dict[str, Any],
    state: State,
    stream: str,
    producer: Ed25519PublicKey,
    witness: Ed25519PublicKey,
) -> State:
    p, end = check_request(request, state, stream, producer)
    r = check_receipt(receipt, stream, witness)
    if (
        r["start"] != p["start"]
        or r["end"] != p["end"]
        or r["last_ingested"] != end.last_ingested
        or r["request_id"] != digest(request)
        or r["previous_receipt_id"] != state.receipt_id
        or r["producer_key_id"] != key_id(producer)
        or r["received_at"] < state.witnessed_at
    ):
        raise IntegrityError("witness receipt does not attest this exact extension")
    return State(end.sequence, end.head, end.last_ingested, digest(receipt), r["received_at"])


class Journal:
    """Durable append-only witness/client receipt journal pinned to both keys."""

    def __init__(
        self, path: Path, stream: str, producer: Ed25519PublicKey, witness: Ed25519PublicKey
    ):
        self.path, self.stream = path, _stream(stream)
        self.producer, self.witness = producer, witness
        if key_id(producer) == key_id(witness):
            raise ValueError("producer and witness keys must be different")
        identity = canonical(
            {
                "schema": SCHEMA,
                "stream": stream,
                "producer": key_id(producer),
                "witness": key_id(witness),
            }
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            os.close(fd)
        except FileExistsError:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                raise ValueError("witness journal requires owner-only regular file") from None
        with self.connection() as db:
            db.executescript(SQL)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT body FROM witness_identity WHERE singleton=1").fetchone()
            if row is None:
                db.execute("INSERT INTO witness_identity VALUES (1,?)", (identity,))
            elif row[0] != identity:
                raise IntegrityError("witness journal pinned identity changed")
            db.commit()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA busy_timeout=10000")
            yield db
        finally:
            db.close()

    def _tip(self, db: sqlite3.Connection) -> tuple[State, dict[str, Any] | None]:
        row = db.execute(
            "SELECT * FROM witness_receipts ORDER BY end_sequence DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return State(), None
        receipt = json.loads(row["receipt"])
        p = check_receipt(receipt, self.stream, self.witness)
        if (
            p["end"][0] != row["end_sequence"]
            or p["start"][0] != row["first_sequence"]
            or digest(receipt) != row["receipt_id"]
            or p["request_id"] != row["request_id"]
        ):
            raise IntegrityError("corrupt witness tip")
        return State(
            p["end"][0], p["end"][1], p["last_ingested"], row["receipt_id"], p["received_at"]
        ), receipt

    def tip(self) -> tuple[State, dict[str, Any] | None]:
        with self.connection() as db:
            return self._tip(db)

    def verify(self, retained: str | None = None) -> State:
        """Recompute all signatures, exact chain commitments and receipt linkage."""
        state = State()
        found = retained is None or retained == GENESIS
        with self.connection() as db:
            db.execute("BEGIN")
            for row in db.execute("SELECT * FROM witness_receipts ORDER BY first_sequence"):
                request, receipt = json.loads(row["request"]), json.loads(row["receipt"])
                if (
                    row["first_sequence"] != state.sequence
                    or row["request_id"] != digest(request)
                    or row["receipt_id"] != digest(receipt)
                ):
                    raise IntegrityError("corrupt witness journal identity")
                state = _pair(request, receipt, state, self.stream, self.producer, self.witness)
                if state.sequence != row["end_sequence"]:
                    raise IntegrityError("corrupt witness journal endpoint")
                found = found or state.receipt_id == retained
            db.commit()
        if not found:
            raise IntegrityError("retained witness receipt missing from journal")
        return state

    def _commit(
        self,
        request: dict[str, Any],
        receipt: dict[str, Any] | None,
        private: Ed25519PrivateKey | None,
        now: datetime | None,
    ) -> dict[str, Any]:
        request_id = digest(request)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT receipt FROM witness_receipts WHERE request_id=?", (request_id,)
            ).fetchone()
            if prior:
                existing = json.loads(prior[0])
                if receipt is not None and existing != receipt:
                    raise IntegrityError("conflicting receipt for identical request")
                if check_receipt(existing, self.stream, self.witness)["request_id"] != request_id:
                    raise IntegrityError("replayed receipt is not bound to request")
                return dict(existing)
            state, _ = self._tip(db)
            p, end = check_request(request, state, self.stream, self.producer)
            if private is not None:
                if key_id(private.public_key()) != key_id(self.witness):
                    raise IntegrityError("witness signer not authorized")
                receipt = signed(
                    "RECEIPT",
                    self.stream,
                    {
                        "start": p["start"],
                        "end": p["end"],
                        "request_id": request_id,
                        "previous_receipt_id": state.receipt_id,
                        "last_ingested": end.last_ingested,
                        "received_at": utc(now or datetime.now(UTC)),
                        "producer_key_id": key_id(self.producer),
                        "scope": "WITNESS_LOCAL_CLOCK_UNATTESTED",
                        "execution_authority": False,
                    },
                    private,
                )
            if receipt is None:
                raise IntegrityError("missing witness receipt")
            advanced = _pair(request, receipt, state, self.stream, self.producer, self.witness)
            db.execute(
                "INSERT INTO witness_receipts VALUES (?,?,?,?,?,?)",
                (
                    state.sequence,
                    advanced.sequence,
                    request_id,
                    advanced.receipt_id,
                    canonical(request),
                    canonical(receipt),
                ),
            )
            db.commit()
            return receipt

    def issue(
        self, request: dict[str, Any], private: Ed25519PrivateKey, *, now: datetime | None = None
    ) -> dict[str, Any]:
        # Reject even exact replay with an unauthorized private key.
        if key_id(private.public_key()) != key_id(self.witness):
            raise IntegrityError("witness signer not authorized")
        return self._commit(request, None, private, now)

    def accept(self, request: dict[str, Any], receipt: dict[str, Any]) -> dict[str, Any]:
        return self._commit(request, receipt, None, None)


def proof(lake: Lake, state: State, *, limit: int) -> dict[str, Any] | None:
    """Read one bounded contiguous suffix in one SQLite snapshot."""
    if type(limit) is not int or not 1 <= limit <= MAX_HEADERS:
        raise ValueError("invalid witness proof budget")
    with lake.connection() as db:
        db.execute("BEGIN")
        if state.sequence:
            row = db.execute(
                "SELECT digest,ingested FROM compound_events WHERE seq=?", (state.sequence,)
            ).fetchone()
            if row is None or tuple(row) != (state.head, state.last_ingested):
                raise IntegrityError("witnessed local prefix missing or changed")
        previous = state.head
        headers: list[dict[str, Any]] = []
        for row in db.execute(
            "SELECT * FROM compound_events WHERE seq>? ORDER BY seq LIMIT ?", (state.sequence, limit)
        ):
            r = Lake._record(row)
            r.verify(previous)
            if r.seq != state.sequence + len(headers) + 1:
                raise IntegrityError("local proof sequence gap")
            headers.append(
                {
                    "sequence": r.seq,
                    "event_id": r.event_id,
                    "ingested": r.ingested,
                    "previous": r.previous,
                    "record_hash": r.digest,
                }
            )
            previous = r.digest
        db.commit()
    if not headers:
        return None
    return {
        "start": state.anchor,
        "end": [headers[-1]["sequence"], previous],
        "previous_receipt_id": state.receipt_id,
        "last_ingested": headers[-1]["ingested"],
        "headers": headers,
    }


def slot(root: Path, stream: str, kind: str, sequence: int) -> Path:
    if kind not in {"request", "receipt"}:
        raise ValueError("unknown witness slot")
    return root / f"{_stream(stream)}-{kind}-{_sequence(sequence):020d}.json"


def read_message(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        raise IntegrityError("witness transport cannot use symbolic links")
    with path.open("rb") as handle:
        raw = handle.read(MAX_WIRE + 1)
    if len(raw) > MAX_WIRE:
        raise IntegrityError("witness envelope exceeds byte budget")
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise IntegrityError("invalid witness envelope")
    return result


def _publish_message(path: Path, message: dict[str, Any]) -> None:
    if path.is_symlink():
        raise IntegrityError("witness transport cannot use symbolic links")
    publish(path, message)


def client_poll(
    lake: Lake, journal: Journal, spool: Path, private: Ed25519PrivateKey, *, limit: int = 2000
) -> dict[str, Any]:
    if key_id(private.public_key()) != key_id(journal.producer):
        raise IntegrityError("producer key not pinned")
    state, _ = journal.tip()
    req_path = slot(spool, journal.stream, "request", state.sequence)
    rec_path = slot(spool, journal.stream, "receipt", state.sequence)
    if req_path.exists():
        request = read_message(req_path)
        payload, _ = check_request(request, state, journal.stream, journal.producer)
        if proof(lake, state, limit=len(payload["headers"])) != payload:
            raise IntegrityError("published proof no longer reproduces local records")
        if rec_path.exists():
            journal.accept(request, read_message(rec_path))
            state, _ = journal.tip()
            status = "RECEIPT_ACCEPTED"
        else:
            status = "WAITING_FOR_WITNESS"
    elif rec_path.exists():
        raise IntegrityError("orphaned witness receipt; restore original request")
    else:
        next_payload = proof(lake, state, limit=limit)
        if next_payload is None:
            status = "CAUGHT_UP"
        else:
            request = signed("REQUEST", journal.stream, next_payload, private)
            check_request(request, state, journal.stream, journal.producer)
            _publish_message(req_path, request)
            status = "REQUEST_PUBLISHED"
    return {
        "status": status,
        "witnessed": state.anchor,
        "receipt_id": state.receipt_id,
        "unwitnessed_records": lake.head()[0] - state.sequence,
        "execution_authority": False,
    }


def witness_poll(
    journal: Journal, spool: Path, private: Ed25519PrivateKey, *, now: datetime | None = None
) -> dict[str, Any]:
    state, latest = journal.tip()
    # Commit-before-publication recovery. Immutable receipt files are never
    # replaced; a crash between commit and publish is harmless on restart.
    if latest is not None:
        p = check_receipt(latest, journal.stream, journal.witness)
        _publish_message(slot(spool, journal.stream, "receipt", p["start"][0]), latest)
    req_path = slot(spool, journal.stream, "request", state.sequence)
    if not req_path.exists():
        return {"status": "WAITING_FOR_PROOF", "anchor": state.anchor, "execution_authority": False}
    receipt = journal.issue(read_message(req_path), private, now=now)
    p = check_receipt(receipt, journal.stream, journal.witness)
    _publish_message(slot(spool, journal.stream, "receipt", p["start"][0]), receipt)
    return {
        "status": "WITNESSED",
        "anchor": p["end"],
        "receipt_id": digest(receipt),
        "execution_authority": False,
    }


def verify_against_lake(
    lake: Lake, receipt: dict[str, Any], stream: str, witness: Ed25519PublicKey
) -> dict[str, Any]:
    p = check_receipt(receipt, stream, witness)
    anchor = _anchor(p["end"])
    tip = lake.verify(anchor)
    return {
        "witness_key_id": key_id(witness),
        "receipt_id": digest(receipt),
        "witnessed_anchor": list(anchor),
        "local_tip": list(tip),
        "unwitnessed_records": tip[0] - anchor[0],
        "witness_received_at": p["received_at"],
        "scope": p["scope"],
        "external_timestamp_certified": False,
        "event_truth_certified": False,
        "producer_ingestion_after_witness_clock": p["last_ingested"] > p["received_at"],
        "execution_authority": False,
    }


def publish_witnessed_inventory(lake: Lake, journal: Journal, directory: Path) -> dict[str, Any]:
    """Generate disclosure bound to the verified public-key receipt, not a user-entered hash."""
    from .evidence_room import inventory, publish_report

    state = journal.verify()
    if state.sequence == 0:
        raise IntegrityError("no independently signed evidence receipt to disclose")
    with journal.connection() as db:
        row = db.execute(
            "SELECT receipt FROM witness_receipts WHERE receipt_id=?", (state.receipt_id,)
        ).fetchone()
    if row is None:
        raise IntegrityError("verified witness receipt disappeared")
    receipt = json.loads(row[0])
    if digest(receipt) != state.receipt_id:
        raise IntegrityError("verified witness receipt changed")
    verification = verify_against_lake(lake, receipt, journal.stream, journal.witness)
    result = inventory(lake, retained_anchor=(state.sequence, state.head))
    result.pop("inventory_hash")
    result["signed_witness"] = {
        **verification,
        "receipt": receipt,
        "inventory_unwitnessed_records": result["ledger_anchor"][0] - state.sequence,
    }
    return publish_report({**result, "inventory_hash": digest(result)}, directory)
