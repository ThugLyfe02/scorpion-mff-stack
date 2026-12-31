"""Causal liquidity-conditioned execution research with immutable three-way evaluation.

Quote-supported opportunity economics, not actual fills, capital allocation or
causal latency. Fit per-regime actions on an earlier subset, reject the whole
genome on later validation, then replicate unchanged on a registered holdout.
"""

from __future__ import annotations

import math
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import mean
from typing import Any

from . import execution_trials as trials
from .ledger import Event, IntegrityError, Lake, Record, digest, utc
from .registered import SOURCE as CAMPAIGN_SOURCE
from .registered import _registration

SOURCE = "liquidity-execution-genome-v1"
AUTHORITY = {"execution_authority": False, "promotion_authority": False}
UNKNOWN = "UNKNOWN_CONTEXT"
REGIMES = ("TIGHT_DEEP", "TIGHT_THIN", "WIDE_DEEP", "WIDE_THIN")
SPREAD_BPS = 10.0
CAP = 50.0
FIT_PAIRS = 30
FIT_DAYS = 3
VALIDATION_PAIRS = 30
VALIDATION_DAYS = 3
HOLDOUT_PAIRS = 60
HOLDOUT_DAYS = 5
MIN_COVERAGE = 0.90
MIN_MARGIN = 0.5
MIN_ACTIVE_FRACTION = 0.10
Action = tuple[str, int]


@dataclass(frozen=True, slots=True)
class Row:
    signal_id: str
    day: str
    regime: str
    quote_id: str | None
    values: dict[Action, float]


def recipe() -> dict[str, Any]:
    return {
        "schema": "scorpion.execution-genome.v1",
        "implementation_hash": digest(Path(__file__).read_text(encoding="utf8")),
        "execution_trial_recipe_hash": digest(trials._recipe()),
        "action_space": [list(x) for x in trials.ACTIONS],
        "benchmark": list(trials.CHAMPION),
        "regimes": list(REGIMES),
        "spread_boundary_bps": SPREAD_BPS,
        "depth_rule": "BOTH_DISPLAYED_SIDES_COVER_HYPOTHETICAL_SIZE",
        "context_rule": "LAST_INGESTED_OBSERVED_QUOTE_STRICTLY_BEFORE_SIGNAL_SEQUENCE",
        "cap_bps": CAP,
        "fit": [FIT_PAIRS, FIT_DAYS],
        "validation": [VALIDATION_PAIRS, VALIDATION_DAYS],
        "holdout": [HOLDOUT_PAIRS, HOLDOUT_DAYS],
        "min_coverage": MIN_COVERAGE,
        "min_margin_bps": MIN_MARGIN,
        "min_active_fraction": MIN_ACTIVE_FRACTION,
        "per_active_regime_support": "HALF_PAIRS_MIN_1_DAYS_MINUS_ONE_MIN_2",
        "fallback": "FIXED_CHAMPION_FOR_UNSUPPORTED_OR_UNKNOWN_CONTEXT",
        "discovery_partition": "LATEST_THIRD_OR_MINIMUM_VALIDATION_DAYS_BY_NEW_YORK_SESSION",
        "evaluation": "PAIRED_SESSION_BALANCED_CLIPPED_DIFFERENCE_WITH_MISSINGNESS_BOUNDS",
        "selection": "FIXED_GENOME_MUST_BEAT_BOTH_CHAMPION_AND_FIT_ONLY_FIXED_COMPARATOR",
        **AUTHORITY,
    }


def context(signal: Record, quote: Record | None, *, max_age_ms: int) -> tuple[str, str | None]:
    """Only information available at receipt; unknowns never inherit future liquidity."""
    if quote is None:
        return UNKNOWN, None
    s, q = signal.body, quote.body
    if (
        quote.seq >= signal.seq
        or quote.ingested > signal.ingested
        or q["available"] > signal.ingested
        or q["occurred"] > signal.ingested
        or q["subject"] != s["subject"]
        or q["kind"] != "QUOTE"
        or q["provenance"] != "OBSERVED"
    ):
        raise IntegrityError("noncausal genome context")
    age = (
        datetime.fromisoformat(signal.ingested) - datetime.fromisoformat(q["occurred"])
    ).total_seconds() * 1000
    data = q["payload"]
    bid, ask = data.get("bid"), data.get("ask")
    size = s["payload"].get("hypothetical_size")
    depths = (data.get("bid_depth"), data.get("ask_depth"))
    if (
        age > max_age_ms
        or any(type(x) not in (int, float) or not math.isfinite(x) for x in (bid, ask))
        or not 0 < bid <= ask
        or not math.isfinite(bid + ask)
        or type(size) is not int
        or size <= 0
        or any(type(x) is not int or x < 0 for x in depths)
    ):
        return UNKNOWN, quote.event_id
    spread = 10000 * (ask - bid) / ((ask + bid) / 2)
    if not math.isfinite(spread):
        return UNKNOWN, quote.event_id
    return (
        ("TIGHT" if spread <= SPREAD_BPS else "WIDE") + ("_DEEP" if min(depths) >= size else "_THIN"),
        quote.event_id,
    )


def _study(lake: Lake, reg: Record, report: Record) -> tuple[dict[str, Any], list[Row]]:
    result, grids = trials._study(lake, reg, report)
    p = reg.body["payload"]
    policy = p["policy"]
    prefix = lake.records(through=lake.get(result["seal_id"]).seq)
    index: dict[str, Record] = {}
    rows = []
    i = 0
    for r in prefix:
        b = r.body
        if r.ingested > p["settlement_cutoff"]:
            continue
        if (
            b["kind"] == "QUOTE"
            and b["source"] == policy["quote_source"]
            and b["provenance"] == "OBSERVED"
        ):
            prev = index.get(b["subject"])
            # Match the grid's ordering on availability (ingestion dominates
            # source availability in a verified Lake), then content identity.
            if prev is None or (r.ingested, r.event_id) > (prev.ingested, prev.event_id):
                index[b["subject"]] = r
        elif (
            b["kind"] == "SIGNAL"
            and b["source"] == policy["signal_source"]
            and b["provenance"] == "OBSERVED"
            and p["interval"][0] <= r.ingested < p["interval"][1]
        ):
            if i >= len(grids):
                raise IntegrityError("genome denominator differs from sealed grid cohort")
            day, cells = grids[i]
            i += 1
            regime, quote_id = context(
                r, index.get(b["subject"]), max_age_ms=policy["max_quote_age_ms"]
            )
            rows.append(Row(r.event_id, day, regime, quote_id, cells))
    if i != len(grids):
        raise IntegrityError("genome omitted sealed opportunities")
    return result, rows


def _commitment(rows: list[Row]) -> str:
    return digest(
        [
            [
                r.signal_id,
                r.day,
                r.regime,
                r.quote_id,
                [[list(a), v] for a, v in sorted(r.values.items())],
            ]
            for r in rows
        ]
    )


def _action(value: Any) -> Action:
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 2
        or type(value[0]) is not str
        or type(value[1]) is not int
    ):
        raise IntegrityError("invalid genome action")
    action = (value[0], value[1])
    if action not in trials.ACTIONS:
        raise IntegrityError("unknown genome action")
    return action


def _dispatch(regime: str, genome: dict[str, Any]) -> Action:
    return _action(genome.get(regime, trials.CHAMPION)) if regime in REGIMES else trials.CHAMPION


def _pair(
    rows: list[Row], policy: dict[str, Any], *, comparator: Action = trials.CHAMPION
) -> dict[str, Any]:
    """Every opportunity remains. Same-action comparison is known zero only with supported cell.

    The estimand is clipped *paired differences*, not estimated uncapped P&L.
    Changing the clipping would change the research recipe.
    """
    daily: dict[str, list[float | None]] = defaultdict(list)
    active = matched_active = 0
    for r in rows:
        action = _dispatch(r.regime, policy)
        changed = action != comparator
        active += changed
        if action in r.values and comparator in r.values:
            a, b = r.values[action], r.values[comparator]
            if not math.isfinite(a) or not math.isfinite(b):
                raise IntegrityError("nonfinite genome value")
            delta: float | None = max(-CAP, min(CAP, a - b))
            matched_active += changed
        else:
            delta = None
        daily[r.day].append(delta)
    sessions: list[dict[str, Any]] = []
    for day, items in sorted(daily.items()):
        known = [v for v in items if v is not None]
        missing = len(items) - len(known)
        sessions.append(
            {
                "session": day,
                "opportunities": len(items),
                "matched": len(known),
                "lower_bps": (sum(known) - CAP * missing) / len(items),
                "upper_bps": (sum(known) + CAP * missing) / len(items),
            }
        )
    lows = [s["lower_bps"] for s in sessions]
    known_count = sum(s["matched"] for s in sessions)
    return {
        "opportunities": len(rows),
        "matched": known_count,
        "missing": len(rows) - known_count,
        "coverage": known_count / len(rows) if rows else 0.0,
        "sessions": len(sessions),
        "matched_sessions": sum(s["matched"] > 0 for s in sessions),
        "different_action": active,
        "matched_different_action": matched_active,
        "different_action_fraction": active / len(rows) if rows else 0.0,
        "different_action_coverage": matched_active / active if active else 0.0,
        "session_balanced_lower_bps": mean(lows) if lows else None,
        "session_balanced_upper_bps": mean(s["upper_bps"] for s in sessions) if sessions else None,
        "leave_one_session_out_min_lower_bps": (sum(lows) - max(lows)) / (len(lows) - 1)
        if len(lows) > 1
        else None,
        "per_session": sessions,
    }


def _fixed_pair(rows: list[Row], action: Action) -> dict[str, Any]:
    # A fixed policy is exactly fixed even when the pre-receipt context is unknown.
    # Reuse the paired evaluator with a synthetic dispatch label, never a new quote.
    uniform = [Row(r.signal_id, r.day, REGIMES[0], r.quote_id, r.values) for r in rows]
    return _pair(uniform, {REGIMES[0]: list(action)})


def _gates(metrics: dict[str, Any], *, pairs: int, days: int, live: bool) -> dict[str, bool]:
    lower = metrics["session_balanced_lower_bps"]
    loso = metrics["leave_one_session_out_min_lower_bps"]
    return {
        "observation_liveness": live,
        "matched_pairs": metrics["matched"] >= pairs,
        "matched_sessions": metrics["matched_sessions"] >= days,
        "coverage": metrics["coverage"] >= MIN_COVERAGE,
        "nondegenerate_action_change": metrics["different_action_fraction"] >= MIN_ACTIVE_FRACTION,
        "changed_action_coverage": metrics["different_action_coverage"] >= MIN_COVERAGE,
        "positive_lower_bound": lower is not None and lower >= MIN_MARGIN,
        "leave_one_session_out_positive": loso is not None and loso > 0,
    }


def _choose(rows: list[Row], live: bool) -> tuple[Action, list[dict[str, Any]]]:
    evidence = []
    candidates = []
    for i, action in enumerate(trials.ACTIONS):
        if action == trials.CHAMPION:
            continue
        m = _fixed_pair(rows, action)
        gates = _gates(m, pairs=FIT_PAIRS, days=FIT_DAYS, live=live)
        # Keep all losing actions; no deletion or per-opportunity oracle.
        evidence.append(
            {
                "action": list(action),
                "matched": m["matched"],
                "coverage": m["coverage"],
                "matched_sessions": m["matched_sessions"],
                "lower_bps": m["session_balanced_lower_bps"],
                "upper_bps": m["session_balanced_upper_bps"],
                "gates": gates,
            }
        )
        if all(gates.values()):
            candidates.append(
                (
                    m["session_balanced_lower_bps"],
                    m["leave_one_session_out_min_lower_bps"],
                    -i,
                    action,
                )
            )
    return (max(candidates)[-1] if candidates else trials.CHAMPION), evidence


def _comparison(
    rows: list[Row], genome: dict[str, Any], fixed: Action, *, pairs: int, days: int, live: bool
) -> dict[str, Any]:
    champion = _pair(rows, genome)
    reference = _pair(rows, genome, comparator=fixed)
    gates = {
        "versus_champion": _gates(champion, pairs=pairs, days=days, live=live),
        "versus_fixed": _gates(reference, pairs=pairs, days=days, live=live),
    }
    regimes: list[dict[str, Any]] = [
        {
            "regime": k,
            "opportunities": sum(r.regime == k for r in rows),
            "chosen_action": list(_dispatch(k, genome)),
            "against_champion": _pair([r for r in rows if r.regime == k], genome),
        }
        for k in (*REGIMES, UNKNOWN)
    ]
    gates["active_genes"] = {
        region["regime"]: all(
            _gates(
                region["against_champion"],
                pairs=max(1, pairs // 2),
                days=max(2, days - 1),
                live=live,
            ).values()
        )
        for region in regimes
        if _action(region["chosen_action"]) != trials.CHAMPION
    }
    return {
        "against_champion": champion,
        "against_fixed": reference,
        "gates": gates,
        "passed": all(all(g.values()) for g in gates.values()),
        "regimes": regimes,
    }


def discover(rows: list[Row], live: bool) -> dict[str, Any]:
    days = sorted({r.day for r in rows})
    split = max(0, len(days) - max(VALIDATION_DAYS, len(days) // 3))
    past = set(days[:split])
    fit = [r for r in rows if r.day in past]
    validation = [r for r in rows if r.day not in past]
    fixed, fixed_trials = _choose(fit, live)
    genome: dict[str, Any] = {}
    mechanisms = []
    for regime in REGIMES:
        action, evidence = _choose([r for r in fit if r.regime == regime], live)
        genome[regime] = list(action)
        mechanisms.append({"regime": regime, "action": list(action), "candidates": evidence})
    comparison = _comparison(
        validation, genome, fixed, pairs=VALIDATION_PAIRS, days=VALIDATION_DAYS, live=live
    )
    admissible = (
        len(past) >= FIT_DAYS
        and len(days) - split >= VALIDATION_DAYS
        and any(_action(v) != trials.CHAMPION for v in genome.values())
        and comparison["passed"]
    )
    return {
        "fit_sessions": days[:split],
        "validation_sessions": days[split:],
        "fit_commitment": _commitment(fit),
        "validation_commitment": _commitment(validation),
        "fixed_comparator": list(fixed),
        "fixed_candidates": fixed_trials,
        "proposed_genome": genome,
        "genome_hash": digest(genome),
        "mechanisms": mechanisms,
        "validation": comparison,
        "frozen_genome": genome if admissible else None,
        "status": "FROZEN" if admissible else "DISCOVERY_FALSIFIED_OR_INSUFFICIENT",
    }


def _catalog(db: sqlite3.Connection) -> tuple[dict[str, Record], dict[str, Record]]:
    regs: dict[str, Record] = {}
    reports: dict[str, Record] = {}
    for row in db.execute(
        "SELECT * FROM compound_events WHERE source=? "
        "AND kind IN ('CAMPAIGN_REGISTRATION','CAMPAIGN_EVIDENCE') ORDER BY seq",
        (CAMPAIGN_SOURCE,),
    ):
        r = Lake._record(row)
        if r.body["kind"] == "CAMPAIGN_REGISTRATION":
            regs[r.event_id] = r
        else:
            rid = r.body["payload"]["registration_id"]
            if rid not in regs or rid in reports:
                raise IntegrityError("invalid genome campaign lineage")
            reports[rid] = r
    return regs, reports


def _events(lake: Lake) -> tuple[dict[str, Record], dict[str, Record]]:
    plans: dict[str, Record] = {}
    scores: dict[str, Record] = {}
    for r in lake.records(kind="RESEARCH"):
        if r.body["source"] != SOURCE:
            continue
        p = r.body["payload"]
        rid = p["holdout"]
        key = r.body["source_id"]
        if (
            r.body["provenance"] != "OBSERVED"
            or r.body["subject"] != rid
            or any(p.get(k) is not v for k, v in AUTHORITY.items())
        ):
            raise IntegrityError("invalid genome evidence identity or authority")
        if key == "plan:" + rid and rid not in plans:
            plans[rid] = r
        elif (
            key == "score:" + rid
            and rid in plans
            and rid not in scores
            and p["plan_id"] == plans[rid].event_id
        ):
            scores[rid] = r
        else:
            raise IntegrityError("duplicate or orphan execution genome evidence")
    return plans, scores


def _find(db: sqlite3.Connection, key: str) -> Record | None:
    row = db.execute(
        "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, key)
    ).fetchone()
    return Lake._record(row) if row is not None else None


def _latest(
    regs: dict[str, Record],
    reports: dict[str, Record],
    holdout: Record,
    *,
    through: int | None = None,
) -> tuple[Record, Record] | None:
    if through is not None:
        regs = {k: v for k, v in regs.items() if v.seq <= through}
        reports = {k: v for k, v in reports.items() if v.seq <= through}
    return trials._latest_training(regs, reports, holdout)


def _plan(lake: Lake, holdout: Record, train: Record, report: Record) -> dict[str, Any]:
    evidence, rows = _study(lake, train, report)
    return {
        "recipe": recipe(),
        "scope_hash": trials._scope(holdout),
        "holdout": holdout.event_id,
        "holdout_interval": holdout.body["payload"]["interval"],
        "training_registration": train.event_id,
        "training_evidence": report.event_id,
        "training_evidence_digest": report.digest,
        "training_commitment": _commitment(rows),
        "discovery": discover(rows, evidence["observation_coverage"]["complete"]),
        **AUTHORITY,
    }


def freeze(lake: Lake, holdout_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    lake.verify()
    holdout = _registration(lake, holdout_id)
    start = holdout.body["payload"]["interval"][0]
    stamp = utc(now or datetime.now(UTC))
    with lake.connection() as db:
        if existing := _find(db, "plan:" + holdout_id):
            return {"plan_id": existing.event_id, **existing.body["payload"]}
        regs, reports = _catalog(db)
    if stamp >= start:
        raise IntegrityError("genome freeze requires future holdout")
    latest = _latest(regs, reports, holdout)
    if latest is None:
        return {"status": "AWAITING_COMPATIBLE_TRAINING", **AUTHORITY}
    train, report = latest
    if report.ingested > stamp or holdout.ingested > stamp:
        raise IntegrityError("genome inputs unavailable at freeze")
    payload = _plan(lake, holdout, train, report)
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if existing := _find(db, "plan:" + holdout_id):
            return {"plan_id": existing.event_id, **existing.body["payload"]}
        current = _latest(*_catalog(db), holdout)
        if current is None or tuple(r.event_id for r in current) != (train.event_id, report.event_id):
            raise IntegrityError("compatible training changed during genome discovery; retry")
        stamp = utc(now or datetime.now(UTC))
        if stamp >= start:
            raise IntegrityError("holdout began during genome discovery")
        eid = Lake._insert(
            db,
            Event(
                "RESEARCH",
                SOURCE,
                "plan:" + holdout_id,
                holdout_id,
                stamp,
                stamp,
                "OBSERVED",
                payload,
            ).body(),
            stamp,
        )
        db.commit()
    return {"plan_id": eid, **payload}


def _score_payload(lake: Lake, plan: Record, holdout: Record, report: Record) -> dict[str, Any]:
    p = plan.body["payload"]
    d = p["discovery"]
    evidence, rows = _study(lake, holdout, report)
    genome = d["frozen_genome"]
    comparison = (
        _comparison(
            rows,
            genome,
            _action(d["fixed_comparator"]),
            pairs=HOLDOUT_PAIRS,
            days=HOLDOUT_DAYS,
            live=evidence["observation_coverage"]["complete"],
        )
        if genome is not None
        else None
    )
    failures = []
    if comparison is None:
        failures.append("DISCOVERY_REJECTED")
    else:
        failures.extend(
            f"{baseline}:{gate}"
            for baseline, gates in comparison["gates"].items()
            for gate, ok in gates.items()
            if not ok
        )
        for region in comparison["regimes"]:
            upper = region["against_champion"]["session_balanced_upper_bps"]
            if upper is not None and upper < 0:
                failures.append(f"ADVERSE_MODELED_REGIME:{region['regime']}")
    return {
        "holdout": holdout.event_id,
        "plan_id": plan.event_id,
        "holdout_evidence": report.event_id,
        "holdout_evidence_digest": report.digest,
        "holdout_commitment": _commitment(rows),
        "holdout_opportunities": len(rows),
        "recipe_hash": digest(p["recipe"]),
        "scope_hash": p["scope_hash"],
        "genome_hash": d["genome_hash"],
        "comparison": comparison,
        "status": "NO_GENOME_SELECTED"
        if comparison is None
        else (
            "DESCRIPTIVE_GENOME_REPLICATION_MET"
            if comparison["passed"]
            else "GENOME_REPLICATION_NOT_MET"
        ),
        "failure_reasons": sorted(failures),
        "failure_signatures": sorted(
            digest([p["scope_hash"], digest(p["recipe"]), d["genome_hash"], reason])
            for reason in failures
        ),
        "actual_fill_claim": False,
        "statistical_significance_claim": False,
        **AUTHORITY,
    }


def score(lake: Lake, holdout_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    lake.verify()
    plans, _ = _events(lake)
    plan = plans.get(holdout_id)
    if plan is None:
        raise IntegrityError("no prospectively frozen genome trial")
    p = plan.body["payload"]
    holdout = _registration(lake, holdout_id)
    if p["recipe"] != recipe() or plan.ingested >= holdout.body["payload"]["interval"][0]:
        raise IntegrityError("genome recipe or temporal boundary changed")
    with lake.connection() as db:
        regs, reports = _catalog(db)
    latest = _latest(regs, reports, holdout, through=plan.seq - 1)
    if latest is None or p != _plan(lake, holdout, *latest):
        raise IntegrityError("frozen genome failed deterministic reproduction")
    report = reports.get(holdout_id)
    if report is None:
        return {"status": "AWAITING_HOLDOUT_SETTLEMENT", "plan_id": plan.event_id, **AUTHORITY}
    if report.seq <= plan.seq:
        raise IntegrityError("genome holdout evidence preceded commitment")
    payload = _score_payload(lake, plan, holdout, report)
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if existing := _find(db, "score:" + holdout_id):
            if existing.body["payload"] != payload:
                raise IntegrityError("immutable genome assessment changed")
            return {"result_id": existing.event_id, **payload}
        stamp = utc(now or datetime.now(UTC))
        eid = Lake._insert(
            db,
            Event(
                "RESEARCH",
                SOURCE,
                "score:" + holdout_id,
                holdout_id,
                stamp,
                stamp,
                "OBSERVED",
                payload,
            ).body(),
            stamp,
        )
        db.commit()
    return {"result_id": eid, **payload}


def run_due(lake: Lake, *, now: datetime | None = None, limit: int = 10) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid genome batch limit")
    lake.verify()
    stamp = utc(now or datetime.now(UTC))
    boundary = utc(datetime.fromisoformat(stamp) + timedelta(hours=24))
    with lake.connection() as db:
        regs, reports = _catalog(db)
    plans, scores = _events(lake)
    upcoming = sorted(
        (
            r
            for rid, r in regs.items()
            if rid not in plans
            and stamp < r.body["payload"]["interval"][0] <= boundary
            and _latest(regs, reports, r) is not None
        ),
        key=lambda r: r.body["payload"]["interval"][0],
    )
    current_recipe = recipe()
    incompatible = {
        rid
        for rid, plan in plans.items()
        if rid not in scores and plan.body["payload"]["recipe"] != current_recipe
    }
    due = sorted(
        (rid for rid in plans if rid in reports and rid not in scores and rid not in incompatible),
        key=lambda rid: reports[rid].seq,
    )
    frozen = [freeze(lake, r.event_id, now=now) for r in upcoming[:limit]]
    scored = [score(lake, rid, now=now) for rid in due[:limit]]
    return {
        "frozen": [
            {
                "plan_id": x.get("plan_id"),
                "status": x.get("discovery", {}).get("status", x.get("status")),
            }
            for x in frozen
        ],
        "scored": [{"result_id": x.get("result_id"), "status": x["status"]} for x in scored],
        "remaining_freezes": max(0, len(upcoming) - limit),
        "remaining_scores": max(0, len(due) - limit),
        "version_pinned_unscored_plans": len(incompatible),
        "elapsed_without_plan": sum(
            rid not in plans and stamp >= r.body["payload"]["interval"][0] for rid, r in regs.items()
        ),
        **AUTHORITY,
    }


def inventory(records: list[Record]) -> dict[str, Any]:
    plans: dict[str, Record] = {}
    scores: dict[str, Record] = {}
    failures: Counter[str] = Counter()
    cemetery: Counter[str] = Counter()
    attempted_genes: set[str] = set()
    for r in records:
        p = r.body["payload"]
        rid = p["holdout"]
        key = r.body["source_id"]
        if (
            r.body["source"] != SOURCE
            or r.body["kind"] != "RESEARCH"
            or r.body["subject"] != rid
            or r.body["provenance"] != "OBSERVED"
            or any(p.get(k) is not v for k, v in AUTHORITY.items())
        ):
            raise IntegrityError("invalid genome inventory record")
        if key == "plan:" + rid and rid not in plans:
            d = p["discovery"]
            if (
                d["genome_hash"] != digest(d["proposed_genome"])
                or r.ingested >= p["holdout_interval"][0]
            ):
                raise IntegrityError("invalid genome plan commitment")
            for block in d["mechanisms"]:
                for candidate in block["candidates"]:
                    gene = digest(
                        [p["scope_hash"], digest(p["recipe"]), block["regime"], candidate["action"]]
                    )
                    attempted_genes.add(gene)
                    for gate, ok in candidate["gates"].items():
                        if not ok:
                            cemetery[digest([gene, gate])] += 1
            plans[rid] = r
        elif key == "score:" + rid and rid in plans and rid not in scores:
            plan = plans[rid]
            plan_p = plan.body["payload"]
            if (
                p["plan_id"] != plan.event_id
                or plan.seq >= r.seq
                or p["scope_hash"] != plan_p["scope_hash"]
                or p["recipe_hash"] != digest(plan_p["recipe"])
                or p["genome_hash"] != plan_p["discovery"]["genome_hash"]
                or p["actual_fill_claim"] is not False
                or p["statistical_significance_claim"] is not False
            ):
                raise IntegrityError("invalid genome result lineage")
            expected = sorted(
                digest([p["scope_hash"], p["recipe_hash"], p["genome_hash"], reason])
                for reason in p["failure_reasons"]
            )
            if p["failure_signatures"] != expected:
                raise IntegrityError("invalid genome failure signature")
            failures.update(expected)
            scores[rid] = r
        else:
            raise IntegrityError("duplicate or orphan genome record")
    return {
        "plans": len(plans),
        "settled": len(scores),
        "pending": len(plans) - len(scores),
        "distinct_genomes": len(
            {
                (r.body["payload"]["scope_hash"], r.body["payload"]["discovery"]["genome_hash"])
                for r in plans.values()
            }
        ),
        "discovery_statuses": dict(
            Counter(r.body["payload"]["discovery"]["status"] for r in plans.values())
        ),
        "result_statuses": dict(Counter(r.body["payload"]["status"] for r in scores.values())),
        "failed_candidate_cells": sum(
            not all(c["gates"].values())
            for r in plans.values()
            for block in r.body["payload"]["discovery"]["mechanisms"]
            for c in block["candidates"]
        ),
        "distinct_gene_hypotheses": len(attempted_genes),
        "distinct_gene_failure_signatures": len(cemetery),
        "gene_cemetery_top_recurring": [
            {"signature": k, "campaign_count": v}
            for k, v in sorted(cemetery.items(), key=lambda x: (-x[1], x[0]))[:50]
        ],
        "failure_memory": [
            {"signature": k, "campaign_count": v} for k, v in sorted(failures.items())
        ],
        "results": [
            {
                "plan_id": plans[rid].event_id,
                "result_id": r.event_id,
                "status": r.body["payload"]["status"],
                "holdout_opportunities": r.body["payload"]["holdout_opportunities"],
            }
            for rid, r in sorted(scores.items())
        ],
        "cross_scope_counts_pooled_for_performance": False,
        "actual_fill_claim": False,
        **AUTHORITY,
    }
