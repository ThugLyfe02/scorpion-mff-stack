"""Independent retrospective audit of a prospectively committed shadow campaign.

A certificate checks evidence integrity and operational coverage. It is not a
capital promotion, a calibrated probability forecast, a P&L statement or a
statistical significance claim. Missing opportunities are retained in bounds.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from statistics import mean
from typing import Any
from zoneinfo import ZoneInfo

from .ledger import GENESIS, Event, IntegrityError, Lake, Record, digest, utc
from .supervisor import ResearchPolicy

_TZ = ZoneInfo("America/New_York")


@dataclass(frozen=True, slots=True)
class CampaignRequirements:
    minimum_signals: int = 1000
    minimum_scored_sessions: int = 30
    minimum_score_coverage: float = 0.90
    maximum_missing_adjusted_loss: float = 0.0

    def checked(self) -> dict[str, Any]:
        if (
            type(self.minimum_signals) is not int
            or self.minimum_signals <= 0
            or type(self.minimum_scored_sessions) is not int
            or self.minimum_scored_sessions <= 0
            or not 0 < self.minimum_score_coverage <= 1
            or not -1 <= self.maximum_missing_adjusted_loss <= 1
        ):
            raise ValueError("invalid campaign requirements")
        return asdict(self)


def _stamp(record: Record) -> datetime:
    return datetime.fromisoformat(record.ingested)


def _close(actual: Any, expected: float) -> bool:
    return (
        type(actual) in (float, int)
        and math.isfinite(actual)
        and math.isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-10)
    )


def _mid(record: Record) -> float:
    p = record.body["payload"]
    bid, ask = p["bid"], p["ask"]
    if any(type(x) not in (float, int) or not math.isfinite(x) for x in (bid, ask)):
        raise IntegrityError("invalid midpoint evidence")
    if not 0 < bid <= ask:
        raise IntegrityError("crossed/invalid midpoint evidence")
    return float((bid + ask) / 2)


def _verified_prefix(lake: Lake, through: int | None) -> tuple[Record, ...]:
    records = lake.records(through=through)
    previous = GENESIS
    for number, record in enumerate(records, 1):
        if record.seq != number:
            raise IntegrityError("campaign evidence sequence gap")
        record.verify(previous)
        previous = record.digest
    if through is not None and len(records) != through:
        raise IntegrityError("requested evidence prefix does not exist")
    return records


def audit_campaign(
    lake: Lake,
    pipeline: str,
    policy: ResearchPolicy,
    requirements: CampaignRequirements,
    *,
    start: datetime,
    end: datetime,
    through: int | None = None,
    settlement_cutoff: datetime | None = None,
) -> dict[str, Any]:
    """Recompute all scored outcomes from the immutable prefix and fixed interval.

    Completeness is measured against the entire eligible source signal universe,
    not queue state. The operator chooses the interval; no data mining is hidden
    behind a claimed statistical acceptance decision.
    """
    p_hash = digest(policy.checked())
    rules = requirements.checked()
    start_s, end_s = utc(start), utc(end)
    if start_s >= end_s:
        raise ValueError("empty campaign interval")
    records = _verified_prefix(lake, through)
    anchor = (len(records), records[-1].digest if records else GENESIS)
    if not records or records[-1].ingested < end_s:
        raise IntegrityError("campaign interval has not closed in this ledger prefix")
    if settlement_cutoff is not None:
        cutoff = utc(settlement_cutoff)
        if not end_s <= cutoff < records[-1].ingested:
            raise IntegrityError("settlement cutoff must precede the sealed prefix")
        records = tuple(r for r in records if r.ingested <= cutoff)
    signals: dict[str, Record] = {}
    rejected = 0
    cases: dict[str, Record] = {}
    results: dict[str, Record] = {}
    quote_index: dict[str, list[Record]] = defaultdict(list)
    interruptions = 0
    for r in records:
        b = r.body
        data = b["payload"]
        if b["source"] == policy.signal_source and start_s <= r.ingested < end_s:
            if b["kind"] == "SIGNAL" and b["provenance"] == "OBSERVED":
                signals[r.event_id] = r
            elif b["kind"] == "REJECTION":
                rejected += 1
        if (
            b["source"] == policy.quote_source
            and b["kind"] == "QUOTE"
            and b["provenance"] == "OBSERVED"
        ):
            quote_index[b["subject"]].append(r)
        if b["source"] == "quote-session:" + policy.quote_source and b["kind"] == "INCIDENT":
            interruptions += start_s <= r.ingested < end_s
        if b["source"] == "supervised-campaign" and data.get("pipeline") == pipeline:
            if (
                data.get("policy_hash") != p_hash
                or data.get("code_hash") != policy.code_hash
                or b["provenance"] != "OBSERVED"
                or data.get("execution_authority") is not False
                or data.get("authority") != "RESEARCH_ONLY"
            ):
                raise IntegrityError("campaign output policy/code does not match audited policy")
            if b["kind"] == "CAMPAIGN_CASE":
                key = data["signal_id"]
                if key in cases:
                    raise IntegrityError("duplicate campaign case for one signal")
                cases[key] = r
            elif b["kind"] == "CAMPAIGN_RESULT":
                key = data["case_id"]
                if key in results:
                    raise IntegrityError("duplicate result for one case")
                results[key] = r
    indexed: dict[str, tuple[list[str], list[Record]]] = {}
    for subject, rows in quote_index.items():
        ordered = sorted(rows, key=lambda r: (r.body["occurred"], r.seq))
        indexed[subject] = ([r.body["occurred"] for r in ordered], ordered)

    def quote_range(subject: str, lo: str, hi: str, receipt: str, seq: int) -> list[Record]:
        times, rows = indexed.get(subject, ([], []))
        return sorted(
            (
                q
                for q in rows[bisect_left(times, lo) : bisect_right(times, hi)]
                if q.ingested <= receipt and q.seq < seq
            ),
            key=lambda q: q.seq,
        )

    reasons: Counter[str] = Counter()
    by_day: dict[str, list[float]] = defaultdict(list)
    scored: list[float] = []
    baseline_scores: list[float] = []
    challenger_scores: list[float] = []
    for identity, signal in signals.items():
        case = cases.get(identity)
        if case is None:
            reasons["MISSING_CASE"] += 1
            continue
        c = case.body["payload"]
        if case.body["subject"] != signal.body["subject"] or case.seq <= signal.seq:
            raise IntegrityError("case is unrelated to original signal")
        if c["status"] == "MISSED":
            if case.event_id in results:
                raise IntegrityError("missed case has outcome")
            reasons[str(c.get("reason", "MISSED"))] += 1
            continue
        if c["status"] != "ENROLLED":
            raise IntegrityError("unrecognized campaign case state")
        decision = datetime.fromisoformat(c["decision"])
        horizon = decision + timedelta(seconds=policy.horizon_seconds)
        mark_end = horizon + timedelta(seconds=policy.mark_window_seconds)
        deadline = mark_end + timedelta(seconds=policy.receipt_grace_seconds)
        enrollment = _stamp(signal) + timedelta(seconds=policy.enrollment_seconds)
        if (
            not _stamp(signal) <= decision <= _stamp(case)
            or utc(horizon) != c["due"]
            or utc(mark_end) != c["mark_end"]
            or utc(deadline) != c["receipt_deadline"]
            or utc(enrollment) != c["enrollment_deadline"]
            or c["quote_source"] != policy.quote_source
            or c["model"] != policy.model
            or c["disposition"] != "ABSTAIN"
            or not _close(c["baseline_probability"], 0.5)
        ):
            raise IntegrityError("invalid prospectively committed timestamps or policy")
        # Reconstruct exact pre-decision window without invoking supervisor code.
        opening = quote_range(
            signal.body["subject"],
            utc(decision - timedelta(seconds=policy.lookback_seconds)),
            utc(decision),
            utc(decision),
            case.seq,
        )
        if (
            not 2 <= len(opening) <= policy.max_quotes
            or [q.event_id for q in opening] != c["quote_ids"]
            or digest([identity, *[q.event_id for q in opening]]) != c["snapshot_hash"]
            or opening[-1].event_id != c["opening_id"]
            or opening[0].body["occurred"] >= opening[-1].body["occurred"]
            or decision - datetime.fromisoformat(opening[-1].body["occurred"])
            > timedelta(milliseconds=policy.max_quote_age_ms)
        ):
            raise IntegrityError("pre-decision quote selection does not reproduce")
        first_mid, last_mid = _mid(opening[0]), _mid(opening[-1])
        top = opening[-1].body["payload"]
        scale = max(top["ask"] - top["bid"], last_mid * 0.0001)
        expected_probability = 1 / (
            1 + math.exp(-max(-4.0, min(4.0, (last_mid - first_mid) / scale)))
        )
        if not _close(c["opening_mid"], last_mid) or not _close(
            c["challenger_probability"], expected_probability
        ):
            raise IntegrityError("committed shadow prediction does not reproduce")
        outcome = results.get(case.event_id)
        if outcome is None:
            reasons["MISSING_RESULT"] += 1
            continue
        o = outcome.body["payload"]
        if (
            outcome.body["subject"] != signal.body["subject"]
            or outcome.seq <= case.seq
            or _stamp(outcome) < deadline
            or o["signal_id"] != identity
            or o["decision"] != c["decision"]
            or o["due"] != c["due"]
            or o["receipt_deadline"] != c["receipt_deadline"]
        ):
            raise IntegrityError("invalid outcome linkage or time")
        if o["status"] == "UNSCORED":
            reasons[str(o["reason"])] += 1
            continue
        if o["status"] != "SCORED" or _stamp(case) > enrollment or _stamp(case) >= horizon:
            raise IntegrityError("late case scored or unrecognized result")
        endpoints = quote_range(
            signal.body["subject"],
            utc(horizon),
            utc(mark_end),
            utc(deadline),
            outcome.seq,
        )
        if (
            not endpoints
            or len(endpoints) > policy.max_quotes
            or endpoints[0].event_id != o["close_id"]
        ):
            raise IntegrityError("endpoint selection does not reproduce")
        move = (_mid(endpoints[0]) / last_mid - 1) * 10000
        actual = float(move > 0)
        baseline = (0.5 - actual) ** 2
        challenger = (expected_probability - actual) ** 2
        improvement = baseline - challenger
        if (
            o["actual_up"] is not bool(actual)
            or o["opening_id"] != c["opening_id"]
            or o["target"] != "MIDPOINT_STRICT_UP"
            or not all(
                _close(o[k], v)
                for k, v in {
                    "movement_bps": move,
                    "baseline_brier": baseline,
                    "challenger_brier": challenger,
                    "paired_improvement": improvement,
                    "baseline_probability": 0.5,
                    "challenger_probability": expected_probability,
                }.items()
            )
        ):
            raise IntegrityError("reported score does not match independent recomputation")
        scored.append(improvement)
        baseline_scores.append(baseline)
        challenger_scores.append(challenger)
        session = decision.astimezone(_TZ).date().isoformat()
        by_day[session].append(improvement)
    n, count = len(signals), len(scored)
    missing = n - count
    coverage = count / n if n else 0.0
    # Neutral baseline loss is exactly .25; comparison loss is bounded [0,1],
    # hence improvement belongs to [-.75,.25]. Missing outcomes get worst-case.
    conservative_improvement = (sum(scored) - 0.75 * missing) / n if n else None
    gates = {
        "minimum_signals": n >= requirements.minimum_signals,
        "minimum_sessions": len(by_day) >= requirements.minimum_scored_sessions,
        "minimum_coverage": coverage >= requirements.minimum_score_coverage,
        "missing_adjusted_comparison": conservative_improvement is not None
        and conservative_improvement >= -requirements.maximum_missing_adjusted_loss,
        "no_recorded_feed_interruptions": interruptions == 0,
    }
    return {
        "pipeline": pipeline,
        "settlement_cutoff": utc(settlement_cutoff) if settlement_cutoff else None,
        "window_selection": "REGISTERED_ONLY_IF_LINKED_TO_VERIFIED_REGISTRATION"
        if settlement_cutoff
        else "OPERATOR_SELECTED_RETROSPECTIVE_WINDOW",
        "interval": [start_s, end_s],
        "ledger_anchor": list(anchor),
        "policy_hash": p_hash,
        "code_hash": policy.code_hash,
        "requirements_hash": digest(rules),
        "requirements": rules,
        "eligible_signals": n,
        "source_rejections": rejected,
        "scored": count,
        "missing": missing,
        "reasons": dict(reasons),
        "coverage": coverage,
        "recorded_feed_interruptions": interruptions,
        "baseline_brier": mean(baseline_scores) if scored else None,
        "challenger_brier": mean(challenger_scores) if scored else None,
        "paired_improvement": mean(scored) if scored else None,
        "worst_case_missing_adjusted_improvement": conservative_improvement,
        "day_weighted_improvement": mean(mean(v) for v in by_day.values()) if by_day else None,
        "sessions": {
            day: {"n": len(v), "mean_improvement": mean(v)} for day, v in sorted(by_day.items())
        },
        "gates": gates,
        "status": "COVERAGE_AND_COMPARISON_GATES_MET" if all(gates.values()) else "NOT_QUALIFIED",
        "scope": "DIRECTION_ONLY_NO_STATISTICAL_SIGNIFICANCE_NO_BROKER_PNL",
        "execution_authority": False,
        "promotion_authority": False,
    }


def _publish_certificate(lake: Lake, audit: dict[str, Any]) -> str:
    """Publish the independently recomputed result; distinct evidence prefix = distinct claim."""
    if audit.get("execution_authority") is not False or audit.get("promotion_authority") is not False:
        raise IntegrityError("certificate cannot grant authority")
    anchor = audit["ledger_anchor"]
    lake.verify((anchor[0], anchor[1]))
    identity = digest(audit)
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute(
            "SELECT event_id FROM compound_events "
            "WHERE source='campaign-certificate' AND source_id=?",
            (identity,),
        ).fetchone()
        if previous:
            db.commit()
            return str(previous[0])
        stamp = utc(datetime.now(UTC))
        event = Event(
            "CAMPAIGN_CERTIFICATE",
            "campaign-certificate",
            identity,
            audit["pipeline"],
            stamp,
            stamp,
            "OBSERVED",
            audit,
        )
        result = Lake._insert(db, event.body(), stamp)
        db.commit()
    return result


def certify_campaign(
    lake: Lake,
    pipeline: str,
    policy: ResearchPolicy,
    requirements: CampaignRequirements,
    *,
    start: datetime,
    end: datetime,
    through: int | None = None,
) -> dict[str, Any]:
    evidence = audit_campaign(
        lake, pipeline, policy, requirements, start=start, end=end, through=through
    )
    return {"certificate_id": _publish_certificate(lake, evidence), **evidence}
