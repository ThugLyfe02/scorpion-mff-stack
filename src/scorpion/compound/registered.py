"""Prospective, deadline-sealed research campaigns with explicit observation calendars.

Registration, seal and report are immutable events. The seal freezes information
even when the settlement scheduler is late; no late repair can turn a missing
prediction into a successful one. Liveness is not exchange-level completeness.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .certification import CampaignRequirements, audit_campaign
from .ledger import Event, IntegrityError, Lake, Record, digest, require_digest, utc
from .supervisor import ResearchPolicy

SOURCE = "registered-campaign-v1"
MAX_WINDOWS = 366
VERSION = "scorpion.registered-campaign.v1"


def verifier_hash() -> str:
    """Bind the actual installed verifier version; upgrades cannot rewrite claims."""
    root = Path(__file__).resolve().parent
    return digest(
        [
            [name, digest((root / name).read_text(encoding="utf8"))]
            for name in (
                "registered.py",
                "certification.py",
                "execution_evidence.py",
                "execution.py",
                "ledger.py",
                "supervisor.py",
            )
        ]
    )


def _time(s: str) -> datetime:
    return datetime.fromisoformat(utc(s))


def _emit(
    lake: Lake,
    kind: str,
    key: str,
    pipeline: str,
    payload: dict[str, Any],
    *,
    now: datetime | None = None,
) -> str:
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, key)
        ).fetchone()
        if row:
            existing = Lake._record(row)
            if existing.body["payload"] != payload or existing.body["kind"] != kind:
                raise IntegrityError("registered evidence identity conflict")
            return existing.event_id
        stamp = utc(now or datetime.now(UTC))
        body = Event(kind, SOURCE, key, pipeline, stamp, stamp, "OBSERVED", payload).body()
        result = Lake._insert(db, body, stamp)
        db.commit()
        return result


def _records(lake: Lake, kind: str) -> tuple[Record, ...]:
    return tuple(r for r in lake.records(kind=kind) if r.body["source"] == SOURCE)


def register(
    lake: Lake,
    pipeline: str,
    policy: ResearchPolicy,
    requirements: CampaignRequirements,
    *,
    start: datetime,
    end: datetime,
    coverage_windows: Iterable[tuple[datetime, datetime]],
    runtime_policy_hash: str,
    subscription_hash: str,
    max_pulse_gap_seconds: int = 90,
    processing_grace_seconds: int = 120,
    now: datetime | None = None,
) -> str:
    """Precommit an entire campaign and its exact acquisition schedule.

    One nonoverlapping registration per pipeline. Caller cannot lower thresholds
    or change an already registered window. Store hashes, not private allowlists.
    """
    if not pipeline.strip() or len(pipeline) > 100:
        raise ValueError("invalid campaign pipeline")
    require_digest(runtime_policy_hash)
    require_digest(subscription_hash)
    start_s, end_s = utc(start), utc(end)
    windows = tuple((utc(a), utc(b)) for a, b in coverage_windows)
    if (
        not start_s < end_s
        or end - start > timedelta(days=366)
        or not 1 <= len(windows) <= MAX_WINDOWS
        or any(not start_s <= a < b <= end_s for a, b in windows)
        or any(b > c for (_, b), (c, _) in zip(windows[:-1], windows[1:], strict=True))
        or type(max_pulse_gap_seconds) is not int
        or not 30 <= max_pulse_gap_seconds <= 300
        or type(processing_grace_seconds) is not int
        or not 0 <= processing_grace_seconds <= 3600
    ):
        raise ValueError("invalid registered window or settlement bounds")
    cutoff = end + timedelta(
        seconds=policy.enrollment_seconds
        + policy.horizon_seconds
        + policy.mark_window_seconds
        + policy.receipt_grace_seconds
        + processing_grace_seconds
    )
    payload = {
        "schema": VERSION,
        "verifier_hash": verifier_hash(),
        "pipeline": pipeline,
        "interval": [start_s, end_s],
        "coverage_windows": [list(w) for w in windows],
        "settlement_cutoff": utc(cutoff),
        "policy": policy.checked(),
        "requirements": requirements.checked(),
        "runtime_policy_hash": runtime_policy_hash,
        "subscription_hash": subscription_hash,
        "max_pulse_gap_seconds": max_pulse_gap_seconds,
        "processing_grace_seconds": processing_grace_seconds,
        "execution_authority": False,
        "promotion_authority": False,
    }
    key = "register:" + digest(payload)
    lake.verify()
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        # Transactional overlap guard; overlapping retries cannot race each other.
        for row in db.execute(
            "SELECT * FROM compound_events WHERE source=? AND kind='CAMPAIGN_REGISTRATION'",
            (SOURCE,),
        ):
            r = Lake._record(row)
            if r.body["source_id"] == key:
                return r.event_id
            prior = r.body["payload"]
            a, b = prior["interval"]
            # Same signal source may not be counted twice under alternate pipeline labels.
            if (
                (
                    prior["pipeline"] == pipeline
                    or prior["policy"]["signal_source"] == policy.signal_source
                )
                and a < end_s
                and start_s < b
            ):
                raise IntegrityError("overlapping registered campaign")
        stamp = utc(now or datetime.now(UTC))
        if stamp >= start_s:
            raise IntegrityError("registration must precede campaign start")
        event = Event(
            "CAMPAIGN_REGISTRATION",
            SOURCE,
            key,
            pipeline,
            stamp,
            stamp,
            "OBSERVED",
            payload,
        )
        result = Lake._insert(db, event.body(), stamp)
        db.commit()
        return result


def _registration(lake: Lake, identity: str) -> Record:
    candidates = [r for r in _records(lake, "CAMPAIGN_REGISTRATION") if r.event_id == identity]
    if len(candidates) != 1:
        raise IntegrityError("unknown campaign registration")
    record = candidates[0]
    p = record.body["payload"]
    if (
        p["schema"] != VERSION
        or p["verifier_hash"] != verifier_hash()
        or p["execution_authority"] is not False
        or p["promotion_authority"] is not False
        or record.ingested >= p["interval"][0]
        or record.body["source_id"] != "register:" + digest(p)
        or record.body["provenance"] != "OBSERVED"
    ):
        raise IntegrityError("invalid prospective registration")
    return record


def _seal(lake: Lake, registration: Record, now: datetime | None) -> Record:
    p = registration.body["payload"]
    key = "seal:" + registration.event_id
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, key)
        ).fetchone()
        if row:
            return Lake._record(row)
        stamp = utc(now or datetime.now(UTC))
        if stamp <= p["settlement_cutoff"]:
            raise IntegrityError("settlement deadline has not elapsed")
        # Monotonic ledger insertion means no further record can be backdated
        # at/before cutoff, including after restart.
        payload = {
            "registration_id": registration.event_id,
            "registration_sequence": registration.seq,
            "settlement_cutoff": p["settlement_cutoff"],
            "preseal_anchor": list(Lake._head(db)),
            "execution_authority": False,
        }
        event = Event(
            "CAMPAIGN_SEAL",
            SOURCE,
            key,
            p["pipeline"],
            stamp,
            stamp,
            "OBSERVED",
            payload,
        )
        Lake._insert(db, event.body(), stamp)
        row = db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, key)
        ).fetchone()
        db.commit()
        if row is None:
            raise IntegrityError("settlement seal missing")
        return Lake._record(row)


def observation_coverage(
    records: tuple[Record, ...],
    registration: Record,
) -> dict[str, Any]:
    """Measure proof of successful connected processing, not all vendor data.

    Bound gaps in each predeclared window, require one quote session throughout
    each, and reject in-window starts/stops/interruption and scope changes.
    """
    p = registration.body["payload"]
    rp = p["policy"]
    max_gap = p["max_pulse_gap_seconds"]
    windows = p["coverage_windows"]
    source = "runtime-checkpoint:" + rp["signal_source"]
    quote_source = "quote-session:" + rp["quote_source"]
    signal_outside = 0
    live = [
        r
        for r in records
        if (
            r.seq > registration.seq
            and r.ingested <= p["settlement_cutoff"]
            and r.body["provenance"] == "OBSERVED"
            and r.body["source"] in {source, quote_source, rp["signal_source"]}
        )
    ]
    window_starts = [a for a, _ in windows]
    for r in live:
        i = bisect_right(window_starts, r.ingested) - 1
        if (
            r.body["source"] == rp["signal_source"]
            and r.body["kind"] == "SIGNAL"
            and p["interval"][0] <= r.ingested < p["interval"][1]
            and (i < 0 or r.ingested >= windows[i][1])
        ):
            signal_outside += 1
    pulse_records = [r for r in live if r.body["source"] in {source, quote_source}]
    pulse_times = [r.ingested for r in pulse_records]
    rows = []
    for a, b in windows:
        runtime, quotes = [], []
        quote_sessions: set[str] = set()
        invalid = 0
        for r in pulse_records[bisect_left(pulse_times, a) : bisect_left(pulse_times, b)]:
            data = r.body["payload"]
            if r.body["source"] == source and r.body["kind"] == "OBSERVATION_CHECKPOINT":
                if data.get("policy_hash") != p["runtime_policy_hash"]:
                    invalid += 1
                elif data.get("mode") != "ARM_AT_TIP" and data.get("caught_up") is True:
                    runtime.append(r.ingested)
                elif data.get("mode") == "ARM_AT_TIP":
                    invalid += 1
            if r.body["source"] == quote_source:
                if (
                    data.get("subscription_hash") != p["subscription_hash"]
                    or data.get("action") != "HEARTBEAT"
                    or r.body["kind"] != "OBSERVATION_CHECKPOINT"
                    or not isinstance(data.get("session"), str)
                ):
                    invalid += 1
                else:
                    quotes.append(r.ingested)
                    quote_sessions.add(data["session"])

        def gap(times: list[str], start: str, end: str) -> float:
            ordered = [_time(start), *map(_time, times), _time(end)]
            return max(
                (y - x).total_seconds() for x, y in zip(ordered[:-1], ordered[1:], strict=True)
            )

        rg, qg = gap(runtime, a, b), gap(quotes, a, b)
        rows.append(
            {
                "interval": [a, b],
                "runtime_pulses": len(runtime),
                "quote_pulses": len(quotes),
                "runtime_max_gap_seconds": rg,
                "quote_max_gap_seconds": qg,
                "quote_sessions": len(quote_sessions),
                "invalid_scope_or_restart_events": invalid,
                "covered": bool(
                    runtime
                    and quotes
                    and len(quote_sessions) == 1
                    and max(rg, qg) <= max_gap
                    and not invalid
                ),
            }
        )
    return {
        "windows": rows,
        "signals_outside_schedule": signal_outside,
        "complete": all(w["covered"] for w in rows) and signal_outside == 0,
        "scope": "LOCAL_CONNECTED_PROCESSING_LIVENESS_NOT_PROVIDER_COMPLETENESS",
    }


def settle(
    lake: Lake,
    registration_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Crash-safe settlement. Recompute against the same cutoff on every retry."""
    lake.verify()
    reg = _registration(lake, registration_id)
    p = reg.body["payload"]
    seal = _seal(lake, reg, now)
    if (
        seal.seq <= reg.seq
        or seal.ingested <= p["settlement_cutoff"]
        or seal.body["kind"] != "CAMPAIGN_SEAL"
        or seal.body["payload"]
        != {
            "registration_id": reg.event_id,
            "registration_sequence": reg.seq,
            "settlement_cutoff": p["settlement_cutoff"],
            "preseal_anchor": [seal.seq - 1, seal.previous],
            "execution_authority": False,
        }
    ):
        raise IntegrityError("campaign seal mismatch")
    lake.verify((seal.seq, seal.digest))
    audit = audit_campaign(
        lake,
        p["pipeline"],
        ResearchPolicy(**p["policy"]),
        CampaignRequirements(**p["requirements"]),
        start=_time(p["interval"][0]),
        end=_time(p["interval"][1]),
        through=seal.seq,
        settlement_cutoff=_time(p["settlement_cutoff"]),
    )
    prefix = lake.records(through=seal.seq)
    coverage = observation_coverage(prefix, reg)
    # Import lazily; both independent reports are mandatory parts of settlement.
    from .execution_evidence import execution_evidence

    economics = execution_evidence(prefix, reg)
    gates = {**audit["gates"], "registered_observation_liveness": coverage["complete"]}
    result = {
        **audit,
        "registration_id": reg.event_id,
        "verifier_hash": p["verifier_hash"],
        "seal_id": seal.event_id,
        "window_selection": "PROSPECTIVELY_REGISTERED_FIXED_DEADLINE",
        "observation_coverage": coverage,
        "execution_evidence": economics,
        "gates": gates,
        "status": "REGISTERED_GATES_MET" if all(gates.values()) else "NOT_QUALIFIED",
        "execution_authority": False,
        "promotion_authority": False,
    }
    identity = _emit(
        lake,
        "CAMPAIGN_EVIDENCE",
        "result:" + registration_id,
        p["pipeline"],
        result,
        now=now,
    )
    return {"evidence_id": identity, **result}


def settle_due(lake: Lake, *, now: datetime | None = None, limit: int = 10) -> dict[str, Any]:
    if not 1 <= limit <= 100:
        raise ValueError("invalid settlement batch size")
    stamp = utc(now or datetime.now(UTC))
    lake.verify()
    # Never evict unsuccessful economics or qualify a campaign via retries.
    completed = {r.body["payload"]["registration_id"] for r in _records(lake, "CAMPAIGN_EVIDENCE")}
    due = [
        r
        for r in _records(lake, "CAMPAIGN_REGISTRATION")
        if r.event_id not in completed and r.body["payload"]["settlement_cutoff"] < stamp
    ]
    results = [settle(lake, r.event_id, now=now) for r in due[:limit]]
    return {
        "settled": [
            {
                "registration": r["registration_id"],
                "evidence": r["evidence_id"],
                "status": r["status"],
            }
            for r in results
        ],
        "remaining_due": max(0, len(due) - len(results)),
        "execution_authority": False,
    }
