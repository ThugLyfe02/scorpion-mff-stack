"""A real, bounded, research-only evidence compounding worker.

The worker enrolls prospectively or explicitly records why it missed enrollment.
It estimates a deliberately simple, pinned shadow baseline and comparator; it
never uses a retrospective result to create a forecast or an order.
"""

from __future__ import annotations

import math
import time
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import mean
from typing import Any

from .execution import Tick, execution_grid, latency_value
from .ledger import Event, IntegrityError, Lake, Record, digest, require_digest, utc
from .queue import Job, NewJob, ResearchQueue


@dataclass(frozen=True, slots=True)
class ResearchPolicy:
    signal_source: str
    quote_source: str
    code_hash: str
    horizon_seconds: int = 10
    enrollment_seconds: int = 2
    mark_window_seconds: int = 3
    receipt_grace_seconds: int = 2
    max_quote_age_ms: int = 1000
    max_signal_age_seconds: int = 30
    lookback_seconds: int = 5
    max_quotes: int = 5000
    fee_bps: float = 2.0
    model: str = "SHADOW_NEUTRAL_VS_SPREAD_NORMALIZED_MOMENTUM_V1"

    def checked(self) -> dict[str, Any]:
        require_digest(self.code_hash)
        if not self.signal_source.strip() or not self.quote_source.strip():
            raise ValueError("explicit trusted source names required")
        if self.signal_source == self.quote_source:
            raise ValueError("signal and quote source identities must be distinct")
        if (
            not 5 < self.horizon_seconds <= 3600
            or not 0 < self.enrollment_seconds < self.horizon_seconds
        ):
            raise ValueError("invalid prospective observation horizon")
        if not 1 <= self.mark_window_seconds <= 60 or not 0 <= self.receipt_grace_seconds <= 60:
            raise ValueError("invalid mark deadline")
        if not 1 <= self.max_quote_age_ms <= 60_000 or not 1 <= self.lookback_seconds <= 600:
            raise ValueError("invalid quote freshness/lookback")
        if not 1 <= self.max_signal_age_seconds <= 3600:
            raise ValueError("invalid signal freshness")
        if not 2 <= self.max_quotes <= 100_000 or not math.isfinite(self.fee_bps) or self.fee_bps < 0:
            raise ValueError("invalid quote/cost budget")
        if self.model != "SHADOW_NEUTRAL_VS_SPREAD_NORMALIZED_MOMENTUM_V1":
            raise ValueError("unknown model; new model requires an explicit implementation")
        return asdict(self)


def _timestamp(record: Record) -> datetime:
    return datetime.fromisoformat(record.ingested)


def _tick(rec: Record) -> Tick:
    payload = rec.body["payload"]
    values = []
    for key in ("bid_depth", "ask_depth"):
        depth = payload.get(key)
        if depth is not None and (type(depth) is not int or depth < 0):
            raise ValueError("invalid depth")
        values.append(depth)
    if isinstance(payload["bid"], bool) or isinstance(payload["ask"], bool):
        raise ValueError("invalid price")
    tick = Tick(
        rec.event_id,
        rec.body["occurred"],
        max(rec.ingested, rec.body["available"]),
        float(payload["bid"]),
        float(payload["ask"]),
        values[0],
        values[1],
    )
    tick.validate()
    return tick


def _quotes(
    lake: Lake,
    subject: str,
    source: str,
    start: datetime,
    end: datetime,
    ingested_through: datetime,
    limit: int,
) -> tuple[Record, ...]:
    """Indexed deterministic bounded selection. Overflow is explicit, never silent sampling."""
    with lake.connection() as db:
        rows = db.execute(
            """SELECT * FROM compound_events WHERE kind='QUOTE' AND provenance='OBSERVED'
               AND subject=? AND source=? AND occurred>=? AND occurred<=?
               AND ingested<=? ORDER BY seq LIMIT ?""",
            (subject, source, utc(start), utc(end), utc(ingested_through), limit + 1),
        ).fetchall()
        if len(rows) > limit:
            raise OverflowError("quote window exceeds policy")
        records = tuple(Lake._record(row) for row in rows)
    for rec in records:
        rec.verify(rec.previous)
    return records


def _mid(tick: Tick) -> float:
    return (tick.bid + tick.ask) / 2


def _probability(first: Tick, last: Tick) -> float:
    # Uncalibrated, deterministic hypothesis; confidence is not claimed.
    scale = max(last.ask - last.bid, _mid(last) * 0.0001)
    signal = max(-4.0, min(4.0, (_mid(last) - _mid(first)) / scale))
    return 1 / (1 + math.exp(-signal))


class Supervisor:
    def __init__(self, lake: Lake, pipeline: str, policy: ResearchPolicy, worker: str):
        self.lake, self.policy, self.worker = lake, policy, worker
        self.queue = ResearchQueue(lake, pipeline, policy.checked())
        self.pipeline = pipeline

    def _output(
        self,
        job: Job,
        kind: str,
        payload: dict[str, Any],
        now: datetime,
    ) -> Event:
        stamp = utc(now)
        source = "supervised-execution" if kind == "COUNTERFACTUAL" else "supervised-campaign"
        return Event(
            kind,
            source,
            job.job_id,
            job.subject,
            stamp,
            stamp,
            "OBSERVED",
            {
                "pipeline": self.pipeline,
                "policy_hash": self.queue.config_hash,
                "code_hash": self.policy.code_hash,
                "input_id": job.input_id,
                "authority": "RESEARCH_ONLY",
                "execution_authority": False,
                **payload,
            },
        )

    def _enroll(self, job: Job, now: datetime) -> tuple[Event, tuple[NewJob, ...]]:
        signal = self.queue.input(job)
        received = _timestamp(signal)
        payload: dict[str, Any] = {"signal_id": signal.event_id, "status": "MISSED"}
        if signal.body["kind"] != "SIGNAL" or signal.body["provenance"] != "OBSERVED":
            raise IntegrityError("invalid enrollment source")
        if now > received + timedelta(seconds=self.policy.enrollment_seconds) or now < received:
            payload["reason"] = "MISSED_PROSPECTIVE_ENROLLMENT"
            return self._output(job, "CAMPAIGN_CASE", payload, now), ()
        if received - datetime.fromisoformat(signal.body["occurred"]) > timedelta(
            seconds=self.policy.max_signal_age_seconds
        ):
            payload["reason"] = "STALE_SOURCE_SIGNAL"
            return self._output(job, "CAMPAIGN_CASE", payload, now), ()
        try:
            observations = _quotes(
                self.lake,
                job.subject,
                self.policy.quote_source,
                now - timedelta(seconds=self.policy.lookback_seconds),
                now,
                now,
                self.policy.max_quotes,
            )
            if len(observations) < 2:
                payload["reason"] = "INSUFFICIENT_PREDECISION_QUOTES"
                return self._output(job, "CAMPAIGN_CASE", payload, now), ()
            # The most recently received quote is the quote actually available at decision.
            first, last = _tick(observations[0]), _tick(observations[-1])
            if now - datetime.fromisoformat(utc(last.timestamp)) > timedelta(
                milliseconds=self.policy.max_quote_age_ms
            ):
                payload["reason"] = "STALE_PREDECISION_QUOTE"
                return self._output(job, "CAMPAIGN_CASE", payload, now), ()
            if utc(first.timestamp) >= utc(last.timestamp):
                payload["reason"] = "NONADVANCING_QUOTE_CLOCK"
                return self._output(job, "CAMPAIGN_CASE", payload, now), ()
            chance = _probability(first, last)
        except (ValueError, TypeError, KeyError, OverflowError):
            payload["reason"] = "INVALID_OR_OVERFLOW_QUOTE_WINDOW"
            return self._output(job, "CAMPAIGN_CASE", payload, now), ()
        due = now + timedelta(seconds=self.policy.horizon_seconds)
        mark_end = due + timedelta(seconds=self.policy.mark_window_seconds)
        deadline = mark_end + timedelta(seconds=self.policy.receipt_grace_seconds)
        payload.update(
            {
                "status": "ENROLLED",
                "reason": "PINNED_SHADOW_HYPOTHESIS",
                "decision": utc(now),
                "enrollment_deadline": utc(
                    received + timedelta(seconds=self.policy.enrollment_seconds)
                ),
                "due": utc(due),
                "mark_end": utc(mark_end),
                "receipt_deadline": utc(deadline),
                "opening_id": last.event_id,
                "opening_mid": _mid(last),
                "quote_source": self.policy.quote_source,
                "baseline_probability": 0.5,
                "challenger_probability": chance,
                "model": self.policy.model,
                "disposition": "ABSTAIN",
                "quote_ids": [r.event_id for r in observations],
                "snapshot_hash": digest([signal.event_id, *[r.event_id for r in observations]]),
            }
        )
        case = self._output(job, "CAMPAIGN_CASE", payload, now)
        follow = NewJob("SCORE", case.subject, case.event_id, {}, utc(deadline))
        return case, (follow,)

    def _score(self, job: Job, now: datetime) -> Event:
        case = self.queue.input(job)
        p = case.body["payload"]
        if case.body["kind"] != "CAMPAIGN_CASE" or p["status"] != "ENROLLED":
            raise IntegrityError("cannot settle non-enrolled case")
        if p["pipeline"] != self.pipeline or p["policy_hash"] != self.queue.config_hash:
            raise IntegrityError("case belongs to another policy")
        due, end, deadline = (
            datetime.fromisoformat(p[k]) for k in ("due", "mark_end", "receipt_deadline")
        )
        if now < deadline:
            raise IntegrityError("score cannot run before fixed receipt deadline")
        body: dict[str, Any] = {
            "case_id": case.event_id,
            "signal_id": p["signal_id"],
            "status": "UNSCORED",
            "reason": "MISSING_ENDPOINT",
            "decision": p["decision"],
            "due": p["due"],
            "receipt_deadline": p["receipt_deadline"],
            "model": p["model"],
        }
        # Protect against a very slow publication that would have revealed outcomes
        # before the actual commitment. The timestamp is the immutable ingestion time.
        if case.ingested > p["enrollment_deadline"] or case.ingested >= p["due"]:
            body["reason"] = "LATE_PREDICTION_COMMIT"
            return self._output(job, "CAMPAIGN_RESULT", body, now)
        try:
            observations = _quotes(
                self.lake,
                job.subject,
                p["quote_source"],
                due,
                end,
                deadline,
                self.policy.max_quotes,
            )
            if not observations:
                return self._output(job, "CAMPAIGN_RESULT", body, now)
            # First arrival, never cherry-pick a better later quote.
            close = _tick(observations[0])
            opening = _tick(self.lake.get(p["opening_id"]))
            move = (_mid(close) / _mid(opening) - 1) * 10000
            # Flat is explicitly non-up; the target was pinned to 'strict up'.
            actual = float(move > 0)
            baseline_loss = (float(p["baseline_probability"]) - actual) ** 2
            challenger_loss = (float(p["challenger_probability"]) - actual) ** 2
            body.update(
                {
                    "status": "SCORED",
                    "reason": "FIRST_RECEIVED_ENDPOINT",
                    "close_id": close.event_id,
                    "opening_id": opening.event_id,
                    "target": "MIDPOINT_STRICT_UP",
                    "movement_bps": move,
                    "actual_up": bool(actual),
                    "baseline_brier": baseline_loss,
                    "challenger_brier": challenger_loss,
                    "paired_improvement": baseline_loss - challenger_loss,
                    "baseline_probability": p["baseline_probability"],
                    "challenger_probability": p["challenger_probability"],
                    "benchmark_scope": "DIRECTION_ONLY_NOT_BROKER_PNL",
                }
            )
        except (ValueError, TypeError, KeyError, OverflowError):
            body["reason"] = "INVALID_OR_OVERFLOW_ENDPOINT"
        return self._output(job, "CAMPAIGN_RESULT", body, now)

    def _execution(self, job: Job, now: datetime) -> Event:
        signal = self.queue.input(job)
        origin = _timestamp(signal)
        end = origin + timedelta(seconds=self.policy.horizon_seconds)
        if now < end:
            raise IntegrityError("execution scenario before horizon")
        p = signal.body["payload"]
        body: dict[str, Any] = {
            "signal_id": signal.event_id,
            "status": "INELIGIBLE",
            "actual_fill_claim": False,
            "reason": "MISSING_SCENARIO_INPUTS",
        }
        try:
            side, size, tick_size = p["hypothetical_side"], p["hypothetical_size"], p["tick_size"]
            if (
                type(side) is not int
                or type(size) is not int
                or side not in (-1, 1)
                or size <= 0
                or isinstance(tick_size, bool)
            ):
                raise ValueError("bad scenario size")
            quotes = _quotes(
                self.lake,
                job.subject,
                self.policy.quote_source,
                origin - timedelta(milliseconds=self.policy.max_quote_age_ms),
                end,
                end,
                self.policy.max_quotes,
            )
            alternatives = execution_grid(
                tuple(_tick(q) for q in quotes),
                signal.ingested,
                side,
                size,
                float(tick_size),
                fee_bps=self.policy.fee_bps,
                horizon_seconds=self.policy.horizon_seconds,
                max_age_ms=self.policy.max_quote_age_ms,
            )
            body.update(
                {
                    "status": "MODELED",
                    "reason": "FIXED_DISPLAYED_DEPTH_SCENARIOS",
                    "alternatives": [asdict(a) for a in alternatives],
                    "paired_latency_values": latency_value(alternatives),
                    "quote_ids": [q.event_id for q in quotes],
                    "dataset_hash": digest([signal.event_id, *[q.event_id for q in quotes]]),
                    "known_values": sum(a.economic_value_bps is not None for a in alternatives),
                }
            )
        except (ValueError, TypeError, KeyError, OverflowError):
            pass
        return self._output(job, "COUNTERFACTUAL", body, now)

    def step(
        self, *, now: datetime | None = None, max_jobs: int = 100, discovery_batch: int = 1000
    ) -> dict[str, Any]:
        if not 1 <= max_jobs <= 1000:
            raise ValueError("invalid job budget")
        scanned, discovered = self.queue.discover(batch=discovery_batch)
        completed = failed = 0
        for _ in range(max_jobs):
            moment = now or datetime.now(UTC)
            job = self.queue.claim(self.worker, now=moment)
            if job is None:
                break
            try:
                if job.stage == "ENROLL":
                    output, followups = self._enroll(job, moment)
                elif job.stage == "SCORE":
                    output, followups = self._score(job, moment), ()
                else:
                    output, followups = self._execution(job, moment), ()
                finish_time = now or datetime.now(UTC)
                self.queue.finish(job, output, followups=followups, now=finish_time)
                completed += 1
            except (ValueError, TypeError, KeyError, OverflowError, IntegrityError) as exc:
                self.queue.fail(job, type(exc).__name__, now=now or datetime.now(UTC))
                failed += 1
        return {
            "scanned": scanned,
            "discovered": discovered,
            "completed": completed,
            "retry_or_dead": failed,
            **self.queue.state(),
        }


def campaign_health(lake: Lake, pipeline: str) -> dict[str, Any]:
    """Complete denominators; paired score differences by actual session date."""
    seq, head = lake.verify()
    cases = [
        r
        for r in lake.records(kind="CAMPAIGN_CASE", through=seq)
        if r.body["source"] == "supervised-campaign" and r.body["payload"]["pipeline"] == pipeline
    ]
    outcomes = [
        r
        for r in lake.records(kind="CAMPAIGN_RESULT", through=seq)
        if r.body["source"] == "supervised-campaign" and r.body["payload"]["pipeline"] == pipeline
    ]
    enrolled = {r.event_id for r in cases if r.body["payload"]["status"] == "ENROLLED"}
    scored = [
        r.body["payload"]
        for r in outcomes
        if r.body["payload"]["status"] == "SCORED" and r.body["payload"]["case_id"] in enrolled
    ]
    daily: dict[str, list[float]] = {}
    for r in scored:
        daily.setdefault(r["decision"][:10], []).append(float(r["paired_improvement"]))
    with lake.connection() as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        jobs = (
            {
                f"{r[0]}:{r[1]}": r[2]
                for r in db.execute(
                    "SELECT stage,state,count(*) FROM compound_jobs "
                    "WHERE pipeline=? GROUP BY stage,state",
                    (pipeline,),
                )
            }
            if "compound_jobs" in tables
            else {}
        )
    discovered = sum(v for k, v in jobs.items() if k.startswith("ENROLL:"))
    return {
        "pipeline": pipeline,
        "ledger_sequence": seq,
        "ledger_head": head,
        "discovered_signals": discovered,
        "jobs": jobs,
        "without_case": max(0, discovered - len(cases)),
        "cases": len(cases),
        "enrolled": len(enrolled),
        "missed_before_enrollment": len(cases) - len(enrolled),
        "scored": len(scored),
        "not_scored": len(enrolled) - len(scored),
        "case_reasons": dict(Counter(r.body["payload"]["reason"] for r in cases)),
        "result_reasons": dict(Counter(r.body["payload"]["reason"] for r in outcomes)),
        "baseline_brier": mean(r["baseline_brier"] for r in scored) if scored else None,
        "challenger_brier": mean(r["challenger_brier"] for r in scored) if scored else None,
        "paired_daily_improvement": {k: mean(v) for k, v in sorted(daily.items())},
        "comparison_scope": "PINNED_SHADOW_HYPOTHESIS_NOT_PROMOTION_OR_PNL",
        "execution_authority": False,
    }


def run_supervised(
    lake: Lake,
    pipeline: str,
    policy: ResearchPolicy,
    worker: str,
    *,
    stop_path: Path,
    iterations: int,
    interval_seconds: float,
) -> dict[str, Any]:
    """Run bounded work or until explicit stop; external service manager owns restarts."""
    if iterations < 0 or not math.isfinite(interval_seconds) or interval_seconds <= 0:
        raise ValueError("invalid supervisor lifetime")
    lake.verify()
    supervisor = Supervisor(lake, pipeline, policy, worker)
    supervisor.queue.reconcile()
    completed = 0
    last: dict[str, Any] = {}
    while (iterations == 0 or completed < iterations) and not stop_path.exists():
        last = supervisor.step()
        completed += 1
        if iterations == 0 or completed < iterations:
            time.sleep(interval_seconds)
    return {
        "iterations": completed,
        "last": last,
        "stopped": stop_path.exists(),
        "execution_authority": False,
    }
