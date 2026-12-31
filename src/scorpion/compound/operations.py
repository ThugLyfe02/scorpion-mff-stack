"""Independent read-only runtime capture and offline evidence operations."""

from __future__ import annotations

import json
import math
import sqlite3
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .campaign import campaign_summary
from .information import matched_lead_lag
from .ledger import Event, IntegrityError, Lake, canonical, digest, utc

# Explicit allowlist, no message bodies, human identifiers, tokens or credentials.
_CAPTURE = (
    (
        "signal_events",
        "event_id",
        "contract_key",
        "source_ts_utc",
        "received_ts_utc",
        "SIGNAL",
        ("kind", "parser_version"),
    ),
    (
        "operator_decision_packets",
        "packet_id",
        "event_id",
        "created_ts_utc",
        "created_ts_utc",
        "DECISION",
        ("disposition", "evidence_strength", "system_mode"),
    ),
    (
        "decision_audit",
        "event_id",
        "event_id",
        "created_ts_utc",
        "created_ts_utc",
        "DECISION",
        ("kind", "reason", "parser_rule", "parser_confidence", "association_confidence"),
    ),
    (
        "transition_stage_latency",
        "event_id",
        "event_id",
        "created_ts_utc",
        "created_ts_utc",
        "LATENCY",
        ("raw_persist_us", "parse_us", "association_us", "reduce_validate_us", "db_precommit_us"),
    ),
    (
        "execution_fill_ledger",
        "fill_id",
        "contract_key",
        "filled_ts_utc",
        "recorded_ts_utc",
        "FILL",
        ("quantity_delta", "fill_price", "final", "source", "record_hash"),
    ),
    (
        "raw_discord_events",
        "raw_event_id",
        "message_id",
        "source_ts_utc",
        "received_ts_utc",
        "SIGNAL",
        ("content_sha256",),
    ),
)


def capture_runtime(
    lake: Lake,
    runtime: Path,
    *,
    namespace: str,
    now: datetime | None = None,
    batch_size: int = 500,
) -> dict[str, int]:
    """One SQLite read snapshot; import in batches, with restart-safe deduplication.

    Data imported from runtime is historical, even when recently generated. Its
    timestamps describe runtime evidence, not proof of our lake's decision-time truth.
    """
    if not namespace.strip() or not 1 <= batch_size <= 10_000:
        raise ValueError("namespace and bounded batch size required")
    if not runtime.is_file() or runtime.resolve() == lake.path.resolve():
        raise ValueError("runtime must be an existing separate SQLite database")
    stamp = now or datetime.now(UTC)
    counts: dict[str, int] = {}
    db = sqlite3.connect(runtime.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        tables = {
            str(row[0]) for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table, key, subject, occurred, available, kind, fields in _CAPTURE:
            if table not in tables:
                continue
            # Only static keys from the allowlist above are interpolated.
            names = tuple(dict.fromkeys((key, subject, occurred, available, *fields)))
            cursor = db.execute(f"SELECT {','.join(names)} FROM {table} ORDER BY {key}")
            count = 0
            while rows := cursor.fetchmany(batch_size):
                events = []
                for row in rows:
                    payload = {field: row[field] for field in fields}
                    payload["runtime_table"] = table
                    payload["runtime_source_id"] = str(row[key])
                    event_kind = kind
                    if (
                        table == "operator_decision_packets"
                        and str(row["disposition"]) != "READY_FOR_OPERATOR_REVIEW"
                    ):
                        event_kind = "REJECTION"
                    try:
                        source_time, receipt = utc(row[occurred]), utc(row[available])
                        if source_time > receipt or receipt > utc(stamp):
                            raise ValueError("clock inconsistency")
                    except (TypeError, ValueError):
                        # Preserve the anomaly without allowing a corrupted clock into
                        # the causal dataset. Stable ID makes re-import idempotent.
                        event_kind = "INCIDENT"
                        payload = {
                            "runtime_table": table,
                            "runtime_source_id": str(row[key]),
                            "reason": "INVALID_RUNTIME_CLOCK",
                            "source_clock": str(row[occurred]),
                            "receipt_clock": str(row[available]),
                        }
                        source_time = receipt = "1970-01-01T00:00:00+00:00"
                    events.append(
                        Event(
                            event_kind,
                            f"runtime:{namespace}:{table}",
                            str(row[key]),
                            str(row[subject] or row[key]),
                            source_time,
                            receipt,
                            "HISTORICAL",
                            payload,
                        )
                    )
                lake.append(events, now=stamp)
                count += len(events)
            counts[table] = count
    finally:
        db.close()
    return counts


def read_exchange(path: Path) -> Iterator[Event]:
    """Accept only the versioned research envelope; no commands or brokerage fields."""
    with path.open(encoding="utf-8") as stream:
        for no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
                if obj["schema"] != "scorpion.research.exchange.v1":
                    raise ValueError("wrong exchange version")
                if obj["kind"] != "STOCK_OBSERVATION" or obj["research_only"] is not True:
                    raise ValueError("not a Stock Finder research event")
                if obj["payload_hash"] != digest(obj["payload"]):
                    raise IntegrityError("payload fingerprint mismatch")
                if obj["source_id"] != digest(
                    {
                        "session": obj["session"],
                        "subject": obj["subject"],
                        "payload": obj["payload"],
                    }
                ):
                    raise IntegrityError("observation identity mismatch")
                yield Event(
                    "STOCK_OBSERVATION",
                    "stock-finder",
                    obj["source_id"],
                    obj["subject"],
                    obj["occurred"],
                    obj["available"],
                    "HISTORICAL",
                    obj["payload"],
                )
            except (KeyError, ValueError, TypeError) as exc:
                raise ValueError(f"invalid research exchange line {no}") from exc


def import_exchange(lake: Lake, path: Path, *, now: datetime | None = None) -> int:
    return len(lake.append(read_exchange(path), now=now))


@dataclass(frozen=True, slots=True)
class ResourceSample:
    elapsed_seconds: float
    events: int
    strategies: int
    bytes_ingested: int
    database_ms: float
    queue_depth: int
    cpu_fraction: float
    memory_bytes: int
    cost_dollars: float


@dataclass(frozen=True, slots=True)
class CapacityHealth:
    events_per_second: float
    strategies_per_second: float
    bytes_per_second: float
    cost_per_event: float | None
    queue_growth_per_second: float | None
    estimated_seconds_to_full: float | None
    findings: tuple[str, ...]


def capacity_health(
    samples: tuple[ResourceSample, ...],
    *,
    queue_limit: int,
    memory_limit: int,
    database_slo_ms: float,
) -> CapacityHealth:
    if not samples or min(queue_limit, memory_limit, database_slo_ms) <= 0:
        raise ValueError("valid capacity limits and samples required")
    for s in samples:
        values = tuple(asdict(s).values())
        if any(not math.isfinite(v) or v < 0 for v in values) or s.elapsed_seconds <= 0:
            raise ValueError("bad resource measurement")
        if s.cpu_fraction > 1:
            raise ValueError("CPU must be normalized")
    elapsed = sum(s.elapsed_seconds for s in samples)
    events = sum(s.events for s in samples)
    last = samples[-1]
    growth = (
        (last.queue_depth - samples[0].queue_depth) / sum(s.elapsed_seconds for s in samples[1:])
        if len(samples) > 1
        else None
    )
    exhaustion = (
        max(0.0, (queue_limit - last.queue_depth) / growth) if growth and growth > 0 else None
    )
    findings = []
    if last.queue_depth >= queue_limit * 0.8:
        findings.append("QUEUE_PRESSURE")
    if last.memory_bytes >= memory_limit * 0.8:
        findings.append("MEMORY_PRESSURE")
    if last.database_ms > database_slo_ms:
        findings.append("DATABASE_SLO_BREACH")
    if last.cpu_fraction >= 0.9:
        findings.append("CPU_PRESSURE")
    return CapacityHealth(
        events / elapsed,
        sum(s.strategies for s in samples) / elapsed,
        sum(s.bytes_ingested for s in samples) / elapsed,
        sum(s.cost_dollars for s in samples) / events if events else None,
        growth,
        exhaustion,
        tuple(findings),
    )


def report(lake: Lake, *, anchor: tuple[int, str] | None = None) -> dict[str, object]:
    seq, head = lake.verify(anchor)
    records = lake.records(through=seq)
    kinds = Counter(str(r.body["kind"]) for r in records)
    provenance = Counter(str(r.body["provenance"]) for r in records)
    stock_negative = sum(
        r.body["kind"] == "STOCK_OBSERVATION"
        and r.body["payload"].get("negative_observation") is True
        for r in records
    )
    campaign_negative = sum(
        r.body["kind"] == "PREDICTION"
        and r.body["source"] == "campaign"
        and r.body["payload"]["prediction"]["disposition"] in {"ABSTAIN", "REJECT"}
        for r in records
    )
    return {
        "schema": "scorpion.evidence.room.v1",
        "ledger_sequence": seq,
        "ledger_head": head,
        "anchor_verified": anchor is not None,
        "counts_by_kind": dict(sorted(kinds.items())),
        "counts_by_provenance": dict(sorted(provenance.items())),
        "negative_records": (
            kinds["REJECTION"]
            + kinds["FALSIFICATION"]
            + kinds["INCIDENT"]
            + stock_negative
            + campaign_negative
        ),
        "negative_stock_observations": stock_negative,
        "negative_shadow_predictions": campaign_negative,
        "campaign": campaign_summary(lake, through=seq),
        "lead_lag": [asdict(x) for x in matched_lead_lag(lake, through=seq)],
        "commercial_claims": "UNVERIFIED; no realized return or AUM claim",
        "execution_authority": False,
    }


def seal_report(
    lake: Lake,
    *,
    session: str,
    code_hash: str,
    assumptions_hash: str,
    policy_hash: str,
    now: datetime | None = None,
) -> dict[str, object]:
    from .ledger import require_digest

    for item in (code_hash, assumptions_hash, policy_hash):
        require_digest(item)
    existing = [r for r in lake.records(kind="MANIFEST") if r.body["source_id"] == session]
    if existing:
        payload = existing[0].body["payload"]
        if (payload["code_hash"], payload["assumptions_hash"], payload["policy_hash"]) != (
            code_hash,
            assumptions_hash,
            policy_hash,
        ):
            raise IntegrityError("session manifest already sealed with different inputs")
        lake.verify()
        return dict(payload)
    stamp = utc(now or datetime.now(UTC))
    body = report(lake)
    manifests = lake.records(kind="MANIFEST")
    prior = manifests[-1].event_id if manifests else "0" * 64
    manifest: dict[str, object] = {
        "session": session,
        "code_hash": code_hash,
        "assumptions_hash": assumptions_hash,
        "policy_hash": policy_hash,
        "previous_manifest": prior,
        "report": body,
        "generated": stamp,
        "timestamp_scope": "LOCAL_CLOCK",
    }
    lake.append(
        [Event("MANIFEST", "evidence-room", session, session, stamp, stamp, "OBSERVED", manifest)],
        now=datetime.fromisoformat(stamp),
    )
    return manifest


def chaos_drills() -> dict[str, bool]:
    """Real isolated database probes. No production DB or broker is contacted."""
    stamp = datetime.now(UTC)
    timestamp = utc(stamp)
    with TemporaryDirectory() as tmp:
        lake = Lake(Path(tmp) / "lake.sqlite")
        first = Event("SIGNAL", "chaos", "one", "X", timestamp, timestamp, "SYNTHETIC", {"v": 1})
        lake.append([first], now=stamp)
        anchor = lake.verify()
        lake.append([first], now=stamp)
        duplicate = lake.verify() == anchor
        conflict = Event("SIGNAL", "chaos", "one", "X", timestamp, timestamp, "SYNTHETIC", {"v": 2})
        extra = Event("TRADE", "chaos", "two", "X", timestamp, timestamp, "SYNTHETIC", {})
        rollback = False
        try:
            lake.append([extra, conflict], now=stamp)
        except IntegrityError:
            rollback = lake.verify() == anchor
        backup = lake.backup(Path(tmp) / "restore.sqlite") == anchor
        immutable = False
        with lake.connection() as db:
            try:
                db.execute("DELETE FROM compound_events")
            except sqlite3.IntegrityError:
                immutable = True
        unseen = not lake.snapshot("X", timestamp).event_ids
        return {
            "duplicate_replay": duplicate,
            "conflict_atomic_rollback": rollback,
            "backup_restore": backup,
            "immutable_delete": immutable,
            "synthetic_truth_exclusion": unseen,
        }


def write_json(path: Path, payload: object) -> None:
    """Write-once export; never silently overwrite previously exported evidence."""
    text = canonical(payload) + "\n"
    if path.exists():
        if path.read_text(encoding="utf-8") != text:
            raise IntegrityError("refusing to overwrite different evidence export")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(text)
