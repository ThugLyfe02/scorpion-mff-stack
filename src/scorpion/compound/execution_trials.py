"""Prospective matched execution-policy research; never an order or promotion path.

A settled campaign is the discovery set. Only a *future* registered campaign can
replicate a policy chosen from it. Reuse the independently reconstructed grids,
not a per-opportunity oracle. Capped paired differences define a bounded research
estimand: missing pairs contribute their entire possible interval, not zero.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import mean
from typing import Any
from zoneinfo import ZoneInfo

from .execution import DELAYS_MS, STYLES
from .ledger import Event, IntegrityError, Lake, Record, digest, utc
from .registered import SOURCE as CAMPAIGN_SOURCE
from .registered import _registration, settle

SOURCE = "prospective-execution-replication-v1"
SCHEMA = "scorpion.execution-trial.v1"
TZ = ZoneInfo("America/New_York")
CHAMPION = ("CROSS", 250)
ACTIONS = tuple((style, delay) for style in STYLES for delay in DELAYS_MS)
CAP_BPS = 50.0
MIN_TRAIN_PAIRS = 30
MIN_TRAIN_SESSIONS = 3
MIN_TEST_PAIRS = 60
MIN_TEST_SESSIONS = 5
MIN_COVERAGE = 0.90
MIN_MARGIN_BPS = 0.5


def _recipe() -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "implementation_hash": digest(Path(__file__).read_text(encoding="utf8")),
        "champion": list(CHAMPION),
        "candidate_universe": [list(x) for x in ACTIONS if x != CHAMPION],
        "pair_difference_cap_bps": CAP_BPS,
        "train_min_pairs": MIN_TRAIN_PAIRS,
        "train_min_sessions": MIN_TRAIN_SESSIONS,
        "test_min_pairs": MIN_TEST_PAIRS,
        "test_min_sessions": MIN_TEST_SESSIONS,
        "min_pair_coverage": MIN_COVERAGE,
        "min_session_balanced_lower_bound_bps": MIN_MARGIN_BPS,
        "target": "CAPPED_MODELED_CHALLENGER_MINUS_CHAMPION_BPS",
        "training_holdout": "DISJOINT_NEW_YORK_SESSION_DATES_AND_SETTLEMENT_CUTOFF",
        "test_selection": "ONE_FROZEN_ACTION_PER_HOLDOUT_NO_ORACLE",
        "scheduler_freeze_lead_hours": 24,
        "uncertainty": "DETERMINISTIC_MISSINGNESS_IDENTIFICATION_NOT_CONFIDENCE_INTERVAL",
    }


def _scope(record: Record) -> str:
    p = record.body["payload"]
    return digest(
        {
            k: p[k]
            for k in (
                "pipeline",
                "policy",
                "requirements",
                "verifier_hash",
                "runtime_policy_hash",
                "subscription_hash",
                "max_pulse_gap_seconds",
                "processing_grace_seconds",
            )
        }
    )


def _campaign_records(lake: Lake) -> tuple[dict[str, Record], dict[str, Record]]:
    registrations = {
        r.event_id: r
        for r in lake.records(kind="CAMPAIGN_REGISTRATION")
        if r.body["source"] == CAMPAIGN_SOURCE
    }
    reports: dict[str, Record] = {}
    for r in lake.records(kind="CAMPAIGN_EVIDENCE"):
        if r.body["source"] != CAMPAIGN_SOURCE:
            continue
        rid = r.body["payload"]["registration_id"]
        if rid not in registrations or rid in reports:
            raise IntegrityError("invalid campaign report lineage")
        reports[rid] = r
    return registrations, reports


def _study(
    lake: Lake, registration: Record, report: Record
) -> tuple[dict[str, Any], list[tuple[str, dict[tuple[str, int], float]]]]:
    """Reproduce the sealed report then extract exactly the verified grids.

    No new verifier fingerprint for old campaigns: reuse their pinned verifier
    and check the ordered grid identity commitment before admitting any value.
    """
    result = settle(lake, registration.event_id)
    if result != {"evidence_id": report.event_id, **report.body["payload"]}:
        raise IntegrityError("settled campaign report did not reproduce")
    p = registration.body["payload"]
    seal = lake.get(result["seal_id"])
    prefix = lake.records(through=seal.seq)
    start, end = p["interval"]
    cutoff = p["settlement_cutoff"]
    signals: list[Record] = []
    outputs: dict[str, Record] = {}
    for r in prefix:
        b = r.body
        d = b["payload"]
        if r.ingested > cutoff:
            continue
        if (
            b["kind"] == "SIGNAL"
            and b["source"] == p["policy"]["signal_source"]
            and b["provenance"] == "OBSERVED"
            and start <= r.ingested < end
        ):
            signals.append(r)
        elif (
            b["kind"] == "COUNTERFACTUAL"
            and b["source"] == "supervised-execution"
            and d.get("pipeline") == p["pipeline"]
            and d.get("status") == "MODELED"
        ):
            if d["signal_id"] in outputs:
                raise IntegrityError("duplicate modeled grid")
            outputs[d["signal_id"]] = r
    ids = []
    rows = []
    for signal in signals:
        day = datetime.fromisoformat(signal.ingested).astimezone(TZ).date().isoformat()
        values: dict[tuple[str, int], float] = {}
        if output := outputs.get(signal.event_id):
            ids.append(output.event_id)
            for cell in output.body["payload"]["alternatives"]:
                key = (cell["style"], cell["delay_ms"])
                if cell["economic_value_bps"] is not None:
                    values[key] = float(cell["economic_value_bps"])
        rows.append((day, values))
    econ = result["execution_evidence"]
    if (
        econ["verified_grid_ids_hash"] != digest(ids)
        or econ["verified_grids"] != len(ids)
        or econ["opportunities"] != len(rows)
    ):
        raise IntegrityError("sealed grid selection commitment mismatch")
    return result, rows


def _paired(
    rows: list[tuple[str, dict[tuple[str, int], float]]], action: tuple[str, int]
) -> dict[str, Any]:
    # A finite clipped difference is the estimand, not a claim about uncapped returns.
    sessions: dict[str, list[float | None]] = defaultdict(list)
    for day, values in rows:
        delta = None
        if action in values and CHAMPION in values:
            delta = max(-CAP_BPS, min(CAP_BPS, values[action] - values[CHAMPION]))
        sessions[day].append(delta)
    cells: list[dict[str, Any]] = []
    for day, values_day in sorted(sessions.items()):
        known = [v for v in values_day if v is not None]
        unknown = len(values_day) - len(known)
        cells.append(
            {
                "session": day,
                "opportunities": len(values_day),
                "matched": len(known),
                "observed_mean_bps": mean(known) if known else None,
                "lower_bps": (sum(known) - CAP_BPS * unknown) / len(values_day),
                "upper_bps": (sum(known) + CAP_BPS * unknown) / len(values_day),
            }
        )
    pairs = sum(c["matched"] for c in cells)
    lows: list[float] = [c["lower_bps"] for c in cells]
    return {
        "action": list(action),
        "opportunities": len(rows),
        "matched": pairs,
        "missing": len(rows) - pairs,
        "coverage": pairs / len(rows) if rows else 0.0,
        "sessions": len(cells),
        "matched_sessions": sum(c["matched"] > 0 for c in cells),
        "session_balanced_lower_bps": mean(c["lower_bps"] for c in cells) if cells else None,
        "session_balanced_upper_bps": mean(c["upper_bps"] for c in cells) if cells else None,
        "worst_session_lower_bps": min(c["lower_bps"] for c in cells) if cells else None,
        "sessions_with_positive_lower": sum(c["lower_bps"] > 0 for c in cells),
        "leave_one_session_out_min_lower_bps": (
            (sum(lows) - max(lows)) / (len(lows) - 1) if len(lows) > 1 else None
        ),
        "per_session": cells,
    }


def _criteria(metrics: dict[str, Any], *, training: bool, liveness: bool) -> dict[str, bool]:
    return {
        "observation_liveness": liveness,
        "matched_pairs": metrics["matched"] >= (MIN_TRAIN_PAIRS if training else MIN_TEST_PAIRS),
        "matched_sessions": metrics["matched_sessions"]
        >= (MIN_TRAIN_SESSIONS if training else MIN_TEST_SESSIONS),
        "coverage": metrics["coverage"] >= MIN_COVERAGE,
        "positive_missingness_lower_bound": (
            metrics["session_balanced_lower_bps"] is not None
            and metrics["session_balanced_lower_bps"] >= MIN_MARGIN_BPS
        ),
        "leave_one_session_out_positive": (
            metrics["leave_one_session_out_min_lower_bps"] is not None
            and metrics["leave_one_session_out_min_lower_bps"] > 0
        ),
    }


def _select(
    rows: list[tuple[str, dict[tuple[str, int], float]]], liveness: bool
) -> tuple[list[str | int] | None, list[dict[str, Any]]]:
    candidates = []
    for action in ACTIONS:
        if action == CHAMPION:
            continue
        metrics = _paired(rows, action)
        gates = _criteria(metrics, training=True, liveness=liveness)
        candidates.append({**metrics, "gates": gates})
    admissible = [x for x in candidates if all(x["gates"].values())]
    # Deterministic tie-breaker, exact action chosen once. Discovery is not confirmation.
    best = max(
        admissible,
        key=lambda x: (
            x["session_balanced_lower_bps"],
            x["worst_session_lower_bps"],
            x["matched"],
            -ACTIONS.index(tuple(x["action"])),
        ),
        default=None,
    )
    return (best["action"] if best else None), candidates


def _trials(lake: Lake) -> dict[str, Record]:
    trials: dict[str, Record] = {}
    for record in lake.records(kind="RESEARCH"):
        b = record.body
        if b["source"] != SOURCE or not b["source_id"].startswith("trial:"):
            continue
        rid = b["payload"]["holdout_registration"]
        if (
            rid in trials
            or b["source_id"] != "trial:" + rid
            or b["subject"] != rid
            or b["provenance"] != "OBSERVED"
        ):
            raise IntegrityError("invalid or duplicate prospective execution trial")
        trials[rid] = record
    return trials


def _latest_training(
    registrations: dict[str, Record], reports: dict[str, Record], holdout: Record
) -> tuple[Record, Record] | None:
    start = holdout.body["payload"]["interval"][0]
    same = [
        (reg, reports[rid])
        for rid, reg in registrations.items()
        if rid in reports
        and _scope(reg) == _scope(holdout)
        and reg.body["payload"]["settlement_cutoff"] < start
        and datetime.fromisoformat(reg.body["payload"]["interval"][1]).astimezone(TZ).date()
        < datetime.fromisoformat(start).astimezone(TZ).date()
        and reports[rid].ingested < start
    ]
    return max(same, key=lambda x: x[0].body["payload"]["interval"][1], default=None)


def freeze(lake: Lake, holdout_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    """Freeze once using the latest compatible already settled campaign, not a picked winner."""
    lake.verify()
    if existing := _trials(lake).get(holdout_id):
        return {"trial_id": existing.event_id, **existing.body["payload"]}
    holdout = _registration(lake, holdout_id)
    stamp = utc(now or datetime.now(UTC))
    start = holdout.body["payload"]["interval"][0]
    if stamp >= start:
        raise IntegrityError("execution trial must freeze before holdout starts")
    registrations, reports = _campaign_records(lake)
    latest = _latest_training(registrations, reports, holdout)
    if latest is None:
        return {
            "status": "AWAITING_COMPATIBLE_TRAINING",
            "holdout_registration": holdout_id,
            "execution_authority": False,
            "promotion_authority": False,
        }
    training, evidence = latest
    if evidence.ingested > stamp:
        raise IntegrityError("training evidence unavailable at freeze time")
    report, rows = _study(lake, training, evidence)
    chosen, candidates = _select(rows, report["observation_coverage"]["complete"])
    payload = {
        "recipe": _recipe(),
        "scope_hash": _scope(holdout),
        "training_registration": training.event_id,
        "training_evidence": evidence.event_id,
        "holdout_registration": holdout_id,
        "holdout_interval": holdout.body["payload"]["interval"],
        "chosen_action": chosen,
        "training_candidates": candidates,
        "status": "FROZEN" if chosen else "NO_ADMISSIBLE_CHALLENGER",
        "execution_authority": False,
        "promotion_authority": False,
    }
    key = "trial:" + holdout_id
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if row := db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, key)
        ).fetchone():
            previous = Lake._record(row)
            return {"trial_id": previous.event_id, **previous.body["payload"]}
        # A settlement racing the discovery must not enable cherry-picked training.
        newer_reports = [
            Lake._record(row)
            for row in db.execute(
                "SELECT * FROM compound_events WHERE source=? AND kind='CAMPAIGN_EVIDENCE' AND seq>?",
                (CAMPAIGN_SOURCE, evidence.seq),
            )
        ]
        for newer in newer_reports:
            rid = newer.body["payload"]["registration_id"]
            rg = db.execute("SELECT * FROM compound_events WHERE event_id=?", (rid,)).fetchone()
            if rg is None:
                raise IntegrityError("orphan campaign evidence")
            candidate = Lake._record(rg)
            if (
                _scope(candidate) == _scope(holdout)
                and newer.ingested < start
                and candidate.body["payload"]["settlement_cutoff"] < start
                and datetime.fromisoformat(candidate.body["payload"]["interval"][1])
                .astimezone(TZ)
                .date()
                < datetime.fromisoformat(start).astimezone(TZ).date()
                and candidate.body["payload"]["interval"][1] > training.body["payload"]["interval"][1]
            ):
                raise IntegrityError("newer compatible training arrived; retry freeze")
        # Evaluate real clock again after the research work, not its start time.
        stamp = utc(now or datetime.now(UTC))
        if stamp >= start:
            raise IntegrityError("holdout started during discovery")
        identity = Lake._insert(
            db,
            Event("RESEARCH", SOURCE, key, holdout_id, stamp, stamp, "OBSERVED", payload).body(),
            stamp,
        )
        db.commit()
    return {"trial_id": identity, **payload}


def score(lake: Lake, holdout_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    lake.verify()
    trial = _trials(lake).get(holdout_id)
    if trial is None:
        raise IntegrityError("no prospective execution trial")
    p = trial.body["payload"]
    holdout = _registration(lake, holdout_id)
    if (
        p["recipe"] != _recipe()
        or p["scope_hash"] != _scope(holdout)
        or p["holdout_interval"] != holdout.body["payload"]["interval"]
        or trial.ingested >= holdout.body["payload"]["interval"][0]
        or p["execution_authority"] is not False
        or p["promotion_authority"] is not False
    ):
        raise IntegrityError("trial recipe, scope, or precommitment changed")
    registrations, reports = _campaign_records(lake)
    training = registrations.get(p["training_registration"])
    evidence = reports.get(p["training_registration"])
    if (
        training is None
        or evidence is None
        or evidence.event_id != p["training_evidence"]
        or evidence.seq >= trial.seq
        or training.body["payload"]["settlement_cutoff"] >= holdout.body["payload"]["interval"][0]
        or datetime.fromisoformat(training.body["payload"]["interval"][1]).astimezone(TZ).date()
        >= datetime.fromisoformat(holdout.body["payload"]["interval"][0]).astimezone(TZ).date()
        or _scope(training) != _scope(holdout)
    ):
        raise IntegrityError("training lineage changed")
    latest = _latest_training(
        {rid: reg for rid, reg in registrations.items() if reg.seq < trial.seq},
        {rid: result for rid, result in reports.items() if result.seq < trial.seq},
        holdout,
    )
    if latest is None or (latest[0].event_id, latest[1].event_id) != (
        training.event_id,
        evidence.event_id,
    ):
        raise IntegrityError("frozen trial did not use latest available compatible training")
    # Independently replay training selection; a tampered plan must fail even if locally hashed.
    report, train_rows = _study(lake, training, evidence)
    chosen, candidates = _select(train_rows, report["observation_coverage"]["complete"])
    if (
        chosen != p["chosen_action"]
        or candidates != p["training_candidates"]
        or p["status"] != ("FROZEN" if chosen else "NO_ADMISSIBLE_CHALLENGER")
    ):
        raise IntegrityError("frozen challenger does not reproduce")
    holdout_report = reports.get(holdout_id)
    if holdout_report is None:
        return {
            "trial_id": trial.event_id,
            "status": "AWAITING_HOLDOUT_SETTLEMENT",
            "execution_authority": False,
            "promotion_authority": False,
        }
    if holdout_report.seq <= trial.seq:
        raise IntegrityError("holdout evidence preceded trial freeze")
    result, rows = _study(lake, holdout, holdout_report)
    if chosen is not None:
        action = (str(chosen[0]), int(chosen[1]))
        metrics = _paired(rows, action)
        gates = _criteria(
            metrics, training=False, liveness=result["observation_coverage"]["complete"]
        )
        status = "DESCRIPTIVE_REPLICATION_MET" if all(gates.values()) else "REPLICATION_NOT_MET"
    else:
        metrics = None
        gates = {}
        status = "NO_CHALLENGER_SELECTED"
    payload = {
        "trial_id": trial.event_id,
        "holdout_registration": holdout_id,
        "holdout_evidence": holdout_report.event_id,
        "chosen_action": chosen,
        "recipe_hash": digest(p["recipe"]),
        "metrics": metrics,
        "gates": gates,
        "status": status,
        "holdout_opportunities": len(rows),
        "actual_fill_claim": False,
        "statistical_significance_claim": False,
        "execution_authority": False,
        "promotion_authority": False,
    }
    key = "score:" + holdout_id
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if row := db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, key)
        ).fetchone():
            existing = Lake._record(row)
            if existing.body["payload"] != payload:
                raise IntegrityError("immutable trial result changed")
            return {"result_id": existing.event_id, **payload}
        stamp = utc(now or datetime.now(UTC))
        identity = Lake._insert(
            db,
            Event("RESEARCH", SOURCE, key, holdout_id, stamp, stamp, "OBSERVED", payload).body(),
            stamp,
        )
        db.commit()
    return {"result_id": identity, **payload}


def run_due(lake: Lake, *, now: datetime | None = None, limit: int = 10) -> dict[str, Any]:
    """Bounded scheduler; every registered holdout is accounted for, never reselected."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid execution trial batch limit")
    lake.verify()
    stamp = utc(now or datetime.now(UTC))
    regs, reports = _campaign_records(lake)
    trials = _trials(lake)
    completed = {
        r.body["payload"]["holdout_registration"]
        for r in lake.records(kind="RESEARCH")
        if r.body["source"] == SOURCE and r.body["source_id"].startswith("score:")
    }
    freeze_through = utc(datetime.fromisoformat(stamp) + timedelta(hours=24))
    # Earliest upcoming windows first. Never backfill trials for elapsed starts.
    pending = sorted(
        (
            r
            for r in regs.values()
            if r.event_id not in trials
            and stamp < r.body["payload"]["interval"][0] <= freeze_through
            and _latest_training(regs, reports, r) is not None
        ),
        key=lambda r: r.body["payload"]["interval"][0],
    )
    due = sorted(
        (rid for rid in trials if rid in reports and rid not in completed),
        key=lambda rid: reports[rid].seq,
    )
    frozen = [freeze(lake, r.event_id, now=now) for r in pending[:limit]]
    scored = [score(lake, rid, now=now) for rid in due[:limit]]
    return {
        "frozen": [{"trial_id": x.get("trial_id"), "status": x["status"]} for x in frozen],
        "scored": [{"result_id": x.get("result_id"), "status": x["status"]} for x in scored],
        "remaining_freezes": max(0, len(pending) - limit),
        "remaining_scores": max(0, len(due) - limit),
        "elapsed_without_trial": sum(
            rid not in trials and stamp >= r.body["payload"]["interval"][0] for rid, r in regs.items()
        ),
        "execution_authority": False,
        "promotion_authority": False,
    }


def inventory(records: tuple[Record, ...]) -> dict[str, Any]:
    """Small disclosure-safe counts from the same immutable evidence-room prefix."""
    trials: dict[str, Record] = {}
    results: dict[str, Record] = {}
    for r in records:
        if r.body["source"] != SOURCE or r.body["kind"] != "RESEARCH":
            continue
        p = r.body["payload"]
        rid = p["holdout_registration"]
        if p["execution_authority"] is not False or p["promotion_authority"] is not False:
            raise IntegrityError("execution trial crossed authority boundary")
        action = r.body["source_id"].split(":", 1)[0]
        if r.body["subject"] != rid or r.body["source_id"] != action + ":" + rid:
            raise IntegrityError("invalid execution trial identity")
        if action == "trial":
            if rid in trials:
                raise IntegrityError("duplicate execution trial")
            trials[rid] = r
        elif action == "score":
            if rid not in trials or rid in results or p["trial_id"] != trials[rid].event_id:
                raise IntegrityError("orphan or duplicate execution trial result")
            results[rid] = r
        else:
            raise IntegrityError("unknown execution trial record")
    return {
        "trials": len(trials),
        "settled": len(results),
        "pending": len(trials) - len(results),
        "training_statuses": dict(Counter(r.body["payload"]["status"] for r in trials.values())),
        "result_statuses": dict(Counter(r.body["payload"]["status"] for r in results.values())),
        "trial_ids": sorted(r.event_id for r in trials.values()),
        "result_ids": sorted(r.event_id for r in results.values()),
        "execution_authority": False,
        "promotion_authority": False,
    }
