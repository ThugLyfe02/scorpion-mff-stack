from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

_GENESIS = "0" * 64

_SCHEMA = """
CREATE TABLE IF NOT EXISTS strategy_lineage (
 strategy_id TEXT PRIMARY KEY, parent_strategy_id TEXT NOT NULL DEFAULT '',
 hypothesis_hash TEXT NOT NULL, mechanism_hash TEXT NOT NULL, genome_json TEXT NOT NULL,
 status TEXT NOT NULL, created_ts_utc TEXT NOT NULL, record_hash TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS alpha_cemetery (
 strategy_id TEXT PRIMARY KEY, death_reason TEXT NOT NULL, falsification_hash TEXT NOT NULL,
 evidence_hash TEXT NOT NULL, killed_ts_utc TEXT NOT NULL, record_hash TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS knowledge_assets (
 asset_id TEXT PRIMARY KEY, asset_kind TEXT NOT NULL, subject_id TEXT NOT NULL,
 evidence_hash TEXT NOT NULL, payload_json TEXT NOT NULL, created_ts_utc TEXT NOT NULL,
 record_hash TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS failure_antibodies (
 antibody_id TEXT PRIMARY KEY, failure_signature TEXT NOT NULL UNIQUE,
 invariant_name TEXT NOT NULL, regression_test TEXT NOT NULL, evidence_hash TEXT NOT NULL,
 created_ts_utc TEXT NOT NULL, record_hash TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS compounding_asset_events (
 sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_kind TEXT NOT NULL, record_id TEXT NOT NULL,
 record_hash TEXT NOT NULL, previous_event_hash TEXT NOT NULL, event_hash TEXT NOT NULL UNIQUE,
 created_ts_utc TEXT NOT NULL
);
"""


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _hash(value: object) -> str:
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _require_hash(name: str, value: str) -> None:
    if len(value) != 64 or any(c not in "0123456789abcdef" for c in value.lower()):
        raise ValueError(f"{name} must be a sha256 hex digest")


def _connect(path: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(str(path), timeout=5.0, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=5000")
    db.executescript(_SCHEMA)
    return db


def _append(
    db: sqlite3.Connection, kind: str, record_id: str, record_hash: str, ts: datetime
) -> None:
    row = db.execute(
        "SELECT event_hash FROM compounding_asset_events ORDER BY sequence DESC LIMIT 1"
    ).fetchone()
    previous = str(row["event_hash"]) if row else _GENESIS
    event_hash = _hash(
        {
            "v": 1,
            "kind": kind,
            "record_id": record_id,
            "record_hash": record_hash,
            "previous": previous,
            "ts": ts.astimezone(UTC).isoformat(),
        }
    )
    db.execute(
        "INSERT INTO compounding_asset_events(event_kind,record_id,record_hash,"
        "previous_event_hash,event_hash,created_ts_utc) VALUES(?,?,?,?,?,?)",
        (kind, record_id, record_hash, previous, event_hash, ts.astimezone(UTC).isoformat()),
    )


@dataclass(frozen=True, slots=True)
class StrategyGenome:
    strategy_id: str
    parent_strategy_id: str
    hypothesis_hash: str
    mechanism_hash: str
    genes: tuple[tuple[str, str], ...]
    status: str = "CANDIDATE"


@dataclass(frozen=True, slots=True)
class AssetLedgerSummary:
    strategies: int
    dead_strategies: int
    knowledge_assets: int
    failure_antibodies: int
    event_count: int
    head_event_hash: str


def register_strategy(
    path: str | Path, genome: StrategyGenome, *, now: datetime | None = None
) -> str:
    if not genome.strategy_id.strip() or not genome.status.strip():
        raise ValueError("strategy_id and status are required")
    _require_hash("hypothesis_hash", genome.hypothesis_hash)
    _require_hash("mechanism_hash", genome.mechanism_hash)
    if len(dict(genome.genes)) != len(genome.genes):
        raise ValueError("strategy genes must have unique keys")
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    payload = {
        "strategy_id": genome.strategy_id,
        "parent_strategy_id": genome.parent_strategy_id,
        "hypothesis_hash": genome.hypothesis_hash,
        "mechanism_hash": genome.mechanism_hash,
        "genes": sorted(genome.genes),
        "status": genome.status,
        "created_ts_utc": ts.isoformat(),
    }
    rh = _hash(payload)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        if (
            genome.parent_strategy_id
            and db.execute(
                "SELECT 1 FROM strategy_lineage WHERE strategy_id=?", (genome.parent_strategy_id,)
            ).fetchone()
            is None
        ):
            raise ValueError("parent strategy must exist before child registration")
        db.execute(
            "INSERT INTO strategy_lineage VALUES(?,?,?,?,?,?,?,?)",
            (
                genome.strategy_id,
                genome.parent_strategy_id,
                genome.hypothesis_hash,
                genome.mechanism_hash,
                _json(dict(genome.genes)),
                genome.status,
                ts.isoformat(),
                rh,
            ),
        )
        _append(db, "STRATEGY_REGISTERED", genome.strategy_id, rh, ts)
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    finally:
        db.close()
    return rh


def bury_strategy(
    path: str | Path,
    *,
    strategy_id: str,
    death_reason: str,
    falsification_hash: str,
    evidence_hash: str,
    now: datetime | None = None,
) -> str:
    _require_hash("falsification_hash", falsification_hash)
    _require_hash("evidence_hash", evidence_hash)
    if not death_reason.strip():
        raise ValueError("death_reason is required")
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        if (
            db.execute(
                "SELECT 1 FROM strategy_lineage WHERE strategy_id=?", (strategy_id,)
            ).fetchone()
            is None
        ):
            raise KeyError(strategy_id)
        payload = {
            "strategy_id": strategy_id,
            "death_reason": death_reason,
            "falsification_hash": falsification_hash,
            "evidence_hash": evidence_hash,
            "killed_ts_utc": ts.isoformat(),
        }
        rh = _hash(payload)
        db.execute(
            "INSERT INTO alpha_cemetery VALUES(?,?,?,?,?,?)",
            (strategy_id, death_reason, falsification_hash, evidence_hash, ts.isoformat(), rh),
        )
        db.execute("UPDATE strategy_lineage SET status='DEAD' WHERE strategy_id=?", (strategy_id,))
        _append(db, "STRATEGY_BURIED", strategy_id, rh, ts)
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    finally:
        db.close()
    return rh


def record_knowledge_asset(
    path: str | Path,
    *,
    asset_kind: str,
    subject_id: str,
    evidence_hash: str,
    payload: dict[str, object],
    now: datetime | None = None,
) -> str:
    _require_hash("evidence_hash", evidence_hash)
    if not asset_kind.strip() or not subject_id.strip():
        raise ValueError("asset_kind and subject_id are required")
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    body = {
        "kind": asset_kind,
        "subject": subject_id,
        "evidence_hash": evidence_hash,
        "payload": payload,
        "ts": ts.isoformat(),
    }
    rh = _hash(body)
    asset_id = _hash(
        {"kind": asset_kind, "subject": subject_id, "evidence": evidence_hash, "payload": payload}
    )
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "INSERT OR IGNORE INTO knowledge_assets VALUES(?,?,?,?,?,?,?)",
            (asset_id, asset_kind, subject_id, evidence_hash, _json(payload), ts.isoformat(), rh),
        )
        if db.total_changes:
            _append(db, "KNOWLEDGE_ASSET", asset_id, rh, ts)
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    finally:
        db.close()
    return asset_id


def register_failure_antibody(
    path: str | Path,
    *,
    failure_signature: str,
    invariant_name: str,
    regression_test: str,
    evidence_hash: str,
    now: datetime | None = None,
) -> str:
    _require_hash("evidence_hash", evidence_hash)
    if not all(x.strip() for x in (failure_signature, invariant_name, regression_test)):
        raise ValueError("failure signature, invariant and regression test are required")
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    antibody_id = _hash(
        {"failure_signature": failure_signature, "invariant": invariant_name, "test": regression_test}
    )
    payload = {
        "antibody_id": antibody_id,
        "failure_signature": failure_signature,
        "invariant_name": invariant_name,
        "regression_test": regression_test,
        "evidence_hash": evidence_hash,
        "ts": ts.isoformat(),
    }
    rh = _hash(payload)
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "INSERT INTO failure_antibodies VALUES(?,?,?,?,?,?,?)",
            (
                antibody_id,
                failure_signature,
                invariant_name,
                regression_test,
                evidence_hash,
                ts.isoformat(),
                rh,
            ),
        )
        _append(db, "FAILURE_ANTIBODY", antibody_id, rh, ts)
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    finally:
        db.close()
    return antibody_id


def summarize_assets(path: str | Path) -> AssetLedgerSummary:
    db = _connect(path)
    try:
        counts = [
            int(db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
            for t in (
                "strategy_lineage",
                "alpha_cemetery",
                "knowledge_assets",
                "failure_antibodies",
                "compounding_asset_events",
            )
        ]
        row = db.execute(
            "SELECT event_hash FROM compounding_asset_events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        return AssetLedgerSummary(
            counts[0],
            counts[1],
            counts[2],
            counts[3],
            counts[4],
            str(row["event_hash"]) if row else _GENESIS,
        )
    finally:
        db.close()
