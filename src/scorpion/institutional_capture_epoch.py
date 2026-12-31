"""Private portable sealed capture epochs and verified restore.

Preserves original signed envelope bytes, not SQLite implementation details.
An independently pinned seal and witness key are mandatory. No automatic
deletion, retention decision, market-data redistribution or order authority.
"""
from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any, BinaryIO, Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .execution_meta_labels import _fields, _hex
from .institutional_capture_checkpoint import _private_directory
from .institutional_capture_spool import (
    MAX_SEGMENT_BYTES,
    MAX_SEGMENTS,
    _object,
    _policy,
    _Replay,
    _scan,
    initialize,
)
from .institutional_filings import MAX_NS
from .market_asset_memory import GENESIS, _connect
from .market_intelligence_assets import digest, integer
from .provenance import canonical_json, stable_hash

SEAL = "scorpion.capture-epoch-seal.v1"
FORMAT = "scorpion.capture-epoch-archive.v1"
MAX_HEADER = 64 << 10
MAX_EPOCHS = 16


def signing_bytes(payload: dict[str, Any]) -> bytes:
    return b"scorpion.capture-epoch-seal.v1\0"+canonical_json(payload).encode()


def _payload(policy: dict[str, Any], admission: dict[str, Any], *,
             sealed_ns: int, predecessor: str) -> dict[str, Any]:
    integer(sealed_ns, policy["valid_until_ns"], MAX_NS)
    digest(predecessor)
    return {"schema": SEAL, "authority": "RESEARCH_ONLY",
            "policy_sha256": stable_hash(policy), "capture_head": admission["head"],
            "admission_sha256": admission["report_sha256"], "segments": admission["segments"],
            "records": admission["records"], "sealed_ns": sealed_ns,
            "predecessor_seal_sha256": predecessor}


def preview(path: Path, policy: dict[str, Any], pin: str, expected_head: str, *,
            sealed_ns: int, predecessor: str) -> dict[str, Any]:
    """Witness-side preview of an elapsed policy epoch; does not sign or mutate."""
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        admission = _scan(db, policy, pin, expected_head, sealed_ns).report()
    return _payload(policy, admission, sealed_ns=sealed_ns, predecessor=predecessor)


def _seal(policy: dict[str, Any], signed: dict[str, Any], *,
          expected_seal: str, witness_key: str, as_of_ns: int) -> dict[str, Any]:
    _fields(signed, {"payload", "signature"})
    if stable_hash(signed) != digest(expected_seal):
        raise ValueError("external epoch seal mismatch")
    payload = signed["payload"]
    if not isinstance(payload, dict):
        raise ValueError("epoch seal object")
    _fields(payload, {"schema", "authority", "policy_sha256", "capture_head",
                      "admission_sha256", "segments", "records", "sealed_ns",
                      "predecessor_seal_sha256"})
    if (payload["schema"], payload["authority"]) != (SEAL, "RESEARCH_ONLY"):
        raise ValueError("epoch seal scope")
    _policy(policy, payload["policy_sha256"])
    integer(as_of_ns, 1, MAX_NS)
    integer(payload["sealed_ns"], policy["valid_until_ns"], as_of_ns)
    count = integer(payload["segments"], 0, MAX_SEGMENTS)
    integer(payload["records"], count, 100_000)
    head = digest(payload["capture_head"])
    if (head == GENESIS) != (count == 0):
        raise ValueError("epoch seal sequence")
    digest(payload["admission_sha256"])
    digest(payload["predecessor_seal_sha256"])
    witness = _hex(witness_key, 32)
    if witness in (_hex(policy["producer_key"], 32), _hex(policy["reviewer_key"], 32)):
        raise ValueError("distinct epoch witness key required")
    try:
        Ed25519PublicKey.from_public_bytes(witness).verify(
            _hex(signed["signature"], 64), signing_bytes(payload))
    except InvalidSignature as exc:
        raise ValueError("epoch witness signature") from exc
    return payload


def _match(policy: dict[str, Any], seal: dict[str, Any], admission: dict[str, Any]) -> None:
    if _payload(policy, admission, sealed_ns=seal["sealed_ns"],
                predecessor=seal["predecessor_seal_sha256"]) != seal:
        raise ValueError("epoch seal disagrees with replay")


def _receipt(policy: dict[str, Any], seal: dict[str, Any], expected: str) -> dict[str, Any]:
    result = {"schema": "scorpion.capture-epoch-verification.v1", "authority": "RESEARCH_ONLY",
              "seal_sha256": expected, "policy_sha256": seal["policy_sha256"],
              "capture_head": seal["capture_head"], "admission_sha256": seal["admission_sha256"],
              "predecessor_seal_sha256": seal["predecessor_seal_sha256"],
              "segments": seal["segments"], "records": seal["records"],
              "sealed_ns": seal["sealed_ns"], "valid_from_ns": policy["valid_from_ns"],
              "valid_until_ns": policy["valid_until_ns"], "dataset": policy["dataset"],
              "stream": policy["stream"], "instrument": policy["instrument"],
              "data_class": policy["data_class"], "source_authenticity_verified": False,
              "trusted_timestamp_verified": False, "authorizes_orders": False,
              "authorizes_redistribution": False, "authorizes_deletion": False,
              "authorizes_model_promotion": False}
    return {**result, "report_sha256": stable_hash(result)}


def _publish(temporary: Path, destination: Path) -> None:
    """Publish a complete fsynced artifact without replacing a path."""
    os.link(temporary, destination, follow_symlinks=False)
    temporary.unlink()
    directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def export(path: Path, destination: Path, policy: dict[str, Any], signed: dict[str, Any], *,
           expected_seal: str, witness_key: str, as_of_ns: int) -> dict[str, Any]:
    """Stream original canonical evidence from the same verified SQLite snapshot."""
    _private_directory(destination.parent)
    seal = _seal(policy, signed, expected_seal=expected_seal, witness_key=witness_key,
                 as_of_ns=as_of_ns)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("epoch destination exists")
    fd, name = tempfile.mkstemp(prefix=".epoch-export-", dir=destination.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as out, closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            state = _scan(db, policy, seal["policy_sha256"], seal["capture_head"],
                          seal["sealed_ns"])
            _match(policy, seal, state.report())
            header = canonical_json({"schema": FORMAT, "policy": policy, "seal": signed}).encode()
            if len(header) > MAX_HEADER:
                raise ValueError("epoch header bound")
            out.write(header+b"\n")
            for (raw,) in db.execute("SELECT payload FROM capture_segments ORDER BY seq"):
                out.write(raw+b"\n")
            out.flush()
            os.fsync(out.fileno())
        _publish(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return _receipt(policy, seal, expected_seal)


class _ArchiveReader(Protocol):
    def read(self, size: int = -1, /) -> bytes: ...
    def readline(self, size: int = -1, /) -> bytes: ...


def _line(handle: _ArchiveReader, limit: int) -> bytes:
    raw = handle.readline(limit+2)
    if len(raw) < 2 or len(raw) > limit+1 or not raw.endswith(b"\n"):
        raise ValueError("truncated or oversized epoch record")
    return raw[:-1]


def _open_archive(path: Path) -> BinaryIO:
    _private_directory(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    handle = os.fdopen(fd, "rb")
    try:
        info = os.fstat(handle.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise ValueError("private regular epoch archive required")
    except BaseException:
        handle.close()
        raise
    return handle


def _consume_handle(handle: _ArchiveReader, *, expected_seal: str, witness_key: str, as_of_ns: int,
                    start: Callable[[dict[str, Any], str], None] | None = None,
                    insert: Callable[[int, str, bytes], None] | None = None) -> dict[str, Any]:
    header = _object(_line(handle, MAX_HEADER))
    _fields(header, {"schema", "policy", "seal"})
    if header["schema"] != FORMAT:
        raise ValueError("epoch archive format")
    policy, signed = header["policy"], header["seal"]
    seal = _seal(policy, signed, expected_seal=expected_seal, witness_key=witness_key,
                 as_of_ns=as_of_ns)
    state = _Replay(policy)
    if start is not None:
        start(policy, seal["policy_sha256"])
    for _ in range(seal["segments"]):
        raw = _line(handle, MAX_SEGMENT_BYTES)
        state.add(_object(raw), seal["sealed_ns"])
        if insert is not None:
            insert(state.segments, state.head, raw)
    if handle.read(1):
        raise ValueError("unexpected epoch trailing bytes")
    _match(policy, seal, state.report())
    return _receipt(policy, seal, expected_seal)


def _consume(path: Path, *, expected_seal: str, witness_key: str,
             as_of_ns: int) -> dict[str, Any]:
    with _open_archive(path) as handle:
        return _consume_handle(handle, expected_seal=expected_seal,
                               witness_key=witness_key, as_of_ns=as_of_ns)


def verify_archive(path: Path, *, expected_seal: str, witness_key: str,
                   as_of_ns: int) -> dict[str, Any]:
    return _consume(path, expected_seal=expected_seal, witness_key=witness_key, as_of_ns=as_of_ns)


def restore(path: Path, destination: Path, *, expected_seal: str, witness_key: str,
            as_of_ns: int) -> dict[str, Any]:
    """Reconstruct into a new private journal; publish only after complete replay."""
    with _open_archive(path) as handle:
        return _restore_handle(handle, destination, expected_seal=expected_seal,
                               witness_key=witness_key, as_of_ns=as_of_ns)


def _restore_handle(handle: _ArchiveReader, destination: Path, *, expected_seal: str,
                    witness_key: str, as_of_ns: int) -> dict[str, Any]:
    _private_directory(destination.parent)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("restore destination exists")
    # Use a private temporary directory, so initialize retains its no-clobber
    # contract and all SQLite sidecars are isolated until verified publication.
    with tempfile.TemporaryDirectory(prefix=".epoch-restore-", dir=destination.parent) as name:
        temporary = Path(name)/"capture.db"
        with closing(sqlite_holder := _RestoreWriter(temporary)):
            receipt = _consume_handle(handle, expected_seal=expected_seal, witness_key=witness_key,
                                      as_of_ns=as_of_ns, start=sqlite_holder.start,
                                      insert=sqlite_holder.insert)
            sqlite_holder.finish(receipt)
        fd = os.open(temporary, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        _publish(temporary, destination)
    return receipt


class _RestoreWriter:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.db: sqlite3.Connection | None = None
        self.policy: dict[str, Any] | None = None

    def start(self, policy: dict[str, Any], pin: str) -> None:
        initialize(self.path, policy, pin)
        self.policy = policy
        self.db = _connect(self.path)
        self.db.execute("BEGIN IMMEDIATE")

    def insert(self, ordinal: int, head: str, raw: bytes) -> None:
        if self.db is None:
            raise ValueError("restore not initialized")
        self.db.execute("INSERT INTO capture_segments VALUES (?,?,?)", (ordinal, head, raw))

    def finish(self, receipt: dict[str, Any]) -> None:
        if self.db is None or self.policy is None:
            raise ValueError("restore not initialized")
        report = _scan(self.db, self.policy, receipt["policy_sha256"], receipt["capture_head"],
                       receipt["sealed_ns"]).report()
        if report["report_sha256"] != receipt["admission_sha256"]:
            raise ValueError("restored admission mismatch")
        self.db.commit()

    def close(self) -> None:
        if self.db is not None:
            self.db.close()
            self.db = None


def audit_chain(archives: list[tuple[Path, str]], *, witness_key: str,
                expected_tip: str, as_of_ns: int) -> dict[str, Any]:
    """Verify a bounded full epoch chain, retaining declared inter-epoch gaps.

    No market calendar or continuity across order-book resets is inferred.
    """
    if not 1 <= len(archives) <= MAX_EPOCHS:
        raise ValueError("epoch chain roster bound")
    digest(expected_tip)
    prior = GENESIS
    scope: tuple[str, ...] | None = None
    previous_end: int | None = None
    previous_seal_clock = 0
    rows: list[dict[str, Any]] = []
    for path, expected in archives:
        report = verify_archive(path, expected_seal=expected, witness_key=witness_key,
                                as_of_ns=as_of_ns)
        fields = tuple(report[k] for k in ("dataset", "stream", "instrument", "data_class"))
        if scope is None:
            scope = fields
        if (scope != fields or report["predecessor_seal_sha256"] != prior
                or report["sealed_ns"] < previous_seal_clock):
            raise ValueError("epoch chain scope or predecessor")
        start = report["valid_from_ns"]
        if previous_end is not None and start <= previous_end:
            raise ValueError("overlapping epoch policy intervals")
        gap = 0 if previous_end is None else start-previous_end-1
        rows.append({**report, "declared_gap_since_prior_ns": gap})
        prior = expected
        previous_end = report["valid_until_ns"]
        previous_seal_clock = report["sealed_ns"]
    if prior != expected_tip:
        raise ValueError("external epoch chain tip mismatch")
    result = {"schema": "scorpion.capture-epoch-chain.v1", "authority": "RESEARCH_ONLY",
              "tip_sha256": prior, "as_of_ns": as_of_ns, "epochs": rows,
              "declared_gap_ns": sum(row["declared_gap_since_prior_ns"] for row in rows),
              "market_coverage_complete": False, "vendor_authenticity_verified": False,
              "authorizes_orders": False, "authorizes_redistribution": False,
              "authorizes_deletion": False, "authorizes_model_promotion": False}
    return {**result, "report_sha256": stable_hash(result)}
