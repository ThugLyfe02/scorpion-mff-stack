"""Prospectively enrolled capital-preservation *research* stress qualification.

The quantities here are capped hypothetical opportunity values, not portfolio
returns, exposure, VaR, or ruin probabilities. A pass is never trade authority.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from math import ceil
from pathlib import Path
from statistics import mean
from typing import Any

from . import decision_attribution as attribution
from . import predictive_health as health
from . import predictive_trials as trials
from .ledger import Event, IntegrityError, Lake, Record, digest, utc

SOURCE = "prospective-preservation-stress-v1"
AUTHORITY = {"execution_authority": False, "promotion_authority": False}
COSTS = (0, 1, 2, 5, 10, 20)
SHOCK_PERCENT = (0, 5, 10)
REQUIRED_COST = 5
REQUIRED_SHOCK = 5
MIN_SESSION_IDENTIFICATION = 0.80
MAX_SESSION_LOSS = 25.0
MAX_PATH_DRAWDOWN = 50.0
FOLLOW = ("FOLLOW_LOSS", "FOLLOW_NONLOSS", "FOLLOW_UNKNOWN_MARK")


def recipe() -> dict[str, Any]:
    return {
        "schema": "scorpion.preservation-stress.v1",
        "implementation_hash": digest(Path(__file__).read_text(encoding="utf8")),
        "source_attribution_recipe_hash": digest(attribution.recipe()),
        "source_health_recipe_hash": digest(health.recipe()),
        "extra_costs_bps": list(COSTS),
        "receipt_shock_percent": list(SHOCK_PERCENT),
        "required_cost_bps": REQUIRED_COST,
        "required_shock_percent": REQUIRED_SHOCK,
        "min_session_joint_identification": MIN_SESSION_IDENTIFICATION,
        "max_normalized_session_loss_bps": MAX_SESSION_LOSS,
        "max_normalized_path_drawdown_bps_sum": MAX_PATH_DRAWDOWN,
        "unit": "SESSION_EQUAL_WEIGHT_CAPPED_HYPOTHETICAL_OPPORTUNITY_VALUE",
        "shock": "REMOVE_UP_TO_CEIL_N_PERCENT_SELECTION_DECISIONS_PER_SESSION",
        "authority": "RESEARCH_ONLY_NO_CAPITAL_QUALIFICATION",
    }


def _drawdown(values: list[float]) -> float:
    """Max peak-to-trough of an additive normalized score path, not equity."""
    peak = cumulative = loss = 0.0
    for v in values:
        cumulative += v
        peak = max(peak, cumulative)
        loss = max(loss, peak - cumulative)
    return loss


def _scenario(blocks: list[dict[str, Any]], cost: int, shock: int) -> dict[str, Any]:
    """Conservative interval propagation; unknown choices may issue and incur cost.

    A receipt shock can replace a known selective action with either action;
    the fast source mark is unchanged. Each shocked row can reduce capped
    selective value by at most 2*CAP and incur an additional cost. We deliberately
    do not assume independence or favorable correlation of missing values.
    """
    rows = []
    for b in blocks:
        n = b["opportunities"]
        counts = b["decision_counts"]
        following = sum(counts.get(k, 0) for k in FOLLOW)
        unknown = counts.get("UNKNOWN_DECISION", 0)
        shocked = min(n - unknown, ceil(n * shock / 100))
        # Number of followed rows may increase or decrease under adversarial
        # removal of decisions. Costs apply only to the hypothetical selective
        # policy; benchmark gets no extra cost.
        max_follow = min(n, following + unknown + shocked)
        min_follow = max(0, following - shocked)
        penalty = 2 * attribution.CAP * shocked / n
        selective = b["bounds"]["selective_value"]
        joint = b["bounds"]["joint_effect"]
        # Clamp the pre-cost component to its physical capped range.
        low = max(-attribution.CAP, selective[0] - penalty) - cost * max_follow / n
        high = min(attribution.CAP, selective[1] + penalty) - cost * min_follow / n
        joint_low = max(-2 * attribution.CAP, joint[0] - penalty) - cost * max_follow / n
        joint_high = min(2 * attribution.CAP, joint[1] + penalty) - cost * min_follow / n
        rows.append(
            {
                "session": b["session"],
                "opportunities": n,
                "joint_identified": b["joint_identified"],
                "max_shocked_decisions": shocked,
                "minimum_issued": min_follow,
                "maximum_issued": max_follow,
                "selective_bps": [low, high],
                "joint_bps": [joint_low, joint_high],
            }
        )
    lows = [r["selective_bps"][0] for r in rows]
    highs = [r["selective_bps"][1] for r in rows]
    joint_lows = [r["joint_bps"][0] for r in rows]
    joint_highs = [r["joint_bps"][1] for r in rows]

    def loso(x: list[float]) -> float | None:
        return (sum(x) - max(x)) / (len(x) - 1) if len(x) > 1 else None

    return {
        "cost_bps": cost,
        "receipt_shock_percent": shock,
        "session_blocks": rows,
        "max_shocked_decisions": sum(r["max_shocked_decisions"] for r in rows),
        "selective_mean_bounds_bps": [mean(lows), mean(highs)] if lows else None,
        "joint_mean_bounds_bps": [mean(joint_lows), mean(joint_highs)] if joint_lows else None,
        "selective_loso_lower_bps": loso(lows),
        "joint_loso_lower_bps": loso(joint_lows),
        "worst_normalized_session_lower_bps": min(lows) if lows else None,
        # For any feasible path, drawdown is max over contiguous losses.
        # Componentwise lower session scores bound every such loss from above.
        "normalized_path_drawdown_upper_bps_sum": _drawdown(lows) if lows else None,
        "normalized_path_drawdown_lower_bps_sum": _drawdown(highs) if highs else None,
    }


def stress(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    # Independently validate full block structure with the pinned attribution
    # implementation rather than silently trusting a partial or reordered set.
    attribution.summarize(blocks)
    scenarios = [_scenario(blocks, cost, shock) for shock in SHOCK_PERCENT for cost in COSTS]
    required = next(
        s
        for s in scenarios
        if s["cost_bps"] == REQUIRED_COST and s["receipt_shock_percent"] == REQUIRED_SHOCK
    )
    headroom = []
    for shock in SHOCK_PERCENT:
        eligible = [
            s["cost_bps"]
            for s in scenarios
            if s["receipt_shock_percent"] == shock
            and s["selective_mean_bounds_bps"] is not None
            and s["selective_mean_bounds_bps"][0] > 0
            and s["joint_mean_bounds_bps"][0] > 0
        ]
        headroom.append(
            {
                "receipt_shock_percent": shock,
                "largest_tested_positive_cost_bps": max(eligible) if eligible else None,
            }
        )
    return {"scenarios": scenarios, "required_scenario": required, "tested_cost_headroom": headroom}


def _index(records: list[Record], prefix: str) -> dict[str, Record]:
    result = {}
    for r in records:
        if not r.body["source_id"].startswith(prefix + ":"):
            continue
        rid = r.body["payload"]["holdout"]
        if rid in result or r.body["source_id"] != prefix + ":" + rid or r.body["subject"] != rid:
            raise IntegrityError("invalid preservation graph identity")
        result[rid] = r
    return result


def _enroll(a: Record, h: Record) -> dict[str, Any]:
    x, y = a.body["payload"], h.body["payload"]
    if any(x[k] != y[k] for k in ("holdout", "scope_hash", "interval", "prediction_plan_id")):
        raise IntegrityError("preservation enrollment scope mismatch")
    return {
        "recipe": recipe(),
        "holdout": x["holdout"],
        "interval": x["interval"],
        "scope_hash": x["scope_hash"],
        "prediction_plan_id": x["prediction_plan_id"],
        "attribution_enrollment_id": a.event_id,
        "health_enrollment_id": h.event_id,
        **AUTHORITY,
    }


def _result(enrollment: Record, a: Record, h: Record) -> dict[str, Any]:
    p, x, y = enrollment.body["payload"], a.body["payload"], h.body["payload"]
    if (
        x["enrollment_id"] != p["attribution_enrollment_id"]
        or y["enrollment_id"] != p["health_enrollment_id"]
        or any(x[k] != y[k] or x[k] != p[k] for k in ("holdout", "scope_hash", "prediction_plan_id"))
        or x["prediction_result_id"] != y["prediction_result_id"]
        or x["prediction_result_digest"] != y["prediction_result_digest"]
        or x["receipt_ids_hash"] != y["receipt_ids_hash"]
    ):
        raise IntegrityError("preservation evidence graph mismatch")
    blocks = x["session_blocks"]
    if x["summary"] != attribution.summarize(blocks):
        raise IntegrityError("attribution summary does not reproduce")
    grid = stress(blocks)
    req = grid["required_scenario"]
    val, joint = req["selective_mean_bounds_bps"], req["joint_mean_bounds_bps"]
    loso, joint_loso = req["selective_loso_lower_bps"], req["joint_loso_lower_bps"]
    worst = req["worst_normalized_session_lower_bps"]
    dd = req["normalized_path_drawdown_upper_bps_sum"]
    gates = {
        "healthy_prediction": y["status"] == "DESCRIPTIVE_HEALTHY",
        "supported_joint_benefit": x["summary"]["status"] == "JOINT_MODELED_BENEFIT",
        "each_session_coverage": bool(blocks)
        and all(
            b["joint_identified"] / b["opportunities"] >= MIN_SESSION_IDENTIFICATION for b in blocks
        ),
        "stressed_selective_positive": val is not None and val[0] > 0,
        "stressed_joint_positive": joint is not None and joint[0] > 0,
        "stressed_selective_loso_positive": loso is not None and loso > 0,
        "stressed_joint_loso_positive": joint_loso is not None and joint_loso > 0,
        "bounded_normalized_session_loss": worst is not None and worst >= -MAX_SESSION_LOSS,
        "bounded_normalized_path_drawdown": dd is not None and dd <= MAX_PATH_DRAWDOWN,
    }
    failures = sorted(k for k, ok in gates.items() if not ok)
    return {
        "enrollment_id": enrollment.event_id,
        "holdout": p["holdout"],
        "scope_hash": p["scope_hash"],
        "prediction_plan_id": p["prediction_plan_id"],
        "prediction_result_id": x["prediction_result_id"],
        "attribution_result_id": a.event_id,
        "attribution_result_digest": a.digest,
        "health_result_id": h.event_id,
        "health_result_digest": h.digest,
        "receipt_ids_hash": x["receipt_ids_hash"],
        "opportunity_inputs_hash": x["opportunity_inputs_hash"],
        "stress": grid,
        "gates": gates,
        "failed_gates": failures,
        "failure_signatures": [digest([p["scope_hash"], digest(p["recipe"]), k]) for k in failures],
        "status": "RESEARCH_STRESS_GATES_MET" if not failures else "RESEARCH_STRESS_REVIEW_REQUIRED",
        "portfolio_drawdown_claim": False,
        "ruin_probability_claim": False,
        "actual_fill_claim": False,
        "statistical_significance_claim": False,
        **AUTHORITY,
    }


def _append(
    lake: Lake,
    key: str,
    rid: str,
    payload: dict[str, Any],
    *,
    now: datetime | None,
    earliest: str,
    deadline: str | None = None,
) -> Record:
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, key)
        ).fetchone()
        if row is not None:
            record = Lake._record(row)
            if record.body["payload"] != payload or record.body["subject"] != rid:
                raise IntegrityError("preservation identity conflict")
            return record
        stamp = utc(now or datetime.now(UTC))
        if stamp < earliest or (deadline is not None and stamp >= deadline):
            raise IntegrityError("preservation commit outside causal window")
        identity = Lake._insert(
            db, Event("RESEARCH", SOURCE, key, rid, stamp, stamp, "OBSERVED", payload).body(), stamp
        )
        row = db.execute("SELECT * FROM compound_events WHERE event_id=?", (identity,)).fetchone()
        db.commit()
        if row is None:
            raise IntegrityError("preservation append missing")
        return Lake._record(row)


def inventory(
    predictions: list[Record], aa: list[Record], hh: list[Record], records: list[Record]
) -> dict[str, Any]:
    a_enroll, a_score = _index(aa, "enroll"), _index(aa, "score")
    h_enroll, h_score = _index(hh, "enroll"), _index(hh, "assess")
    plan, score = _index(predictions, "plan"), _index(predictions, "score")
    enroll, results = _index(records, "enroll"), _index(records, "score")
    if len(enroll) + len(results) != len(records):
        raise IntegrityError("unknown preservation event")
    for rid, e in enroll.items():
        a, h = a_enroll.get(rid), h_enroll.get(rid)
        if (
            a is None
            or h is None
            or e.body["payload"] != _enroll(a, h)
            or not max(a.seq, h.seq) < e.seq
            or not max(a.ingested, h.ingested) <= e.ingested < e.body["payload"]["interval"][0]
        ):
            raise IntegrityError("invalid preservation enrollment")
    for rid, r in results.items():
        a, h, linked = a_score.get(rid), h_score.get(rid), enroll.get(rid)
        if (
            a is None
            or h is None
            or linked is None
            or not linked.seq < min(a.seq, h.seq) <= max(a.seq, h.seq) < r.seq
            or r.ingested < max(a.ingested, h.ingested)
            or r.body["payload"] != _result(linked, a, h)
        ):
            raise IntegrityError("invalid preservation assessment")
    graph = []
    failures: Counter[str] = Counter()
    stage_counts: Counter[str] = Counter()
    for rid in sorted(plan):
        stages = {
            "prediction_plan": plan[rid],
            "prediction_result": score.get(rid),
            "health_enrollment": h_enroll.get(rid),
            "health_result": h_score.get(rid),
            "attribution_enrollment": a_enroll.get(rid),
            "attribution_result": a_score.get(rid),
            "preservation_enrollment": enroll.get(rid),
            "preservation_result": results.get(rid),
        }
        # Validate the causal dependency frontier; upstream inventories separately
        # reconstruct the actual payload link identities.
        dependencies = {
            "prediction_result": ("prediction_plan",),
            "health_enrollment": ("prediction_plan",),
            "attribution_enrollment": ("prediction_plan",),
            "health_result": ("health_enrollment", "prediction_result"),
            "attribution_result": ("attribution_enrollment", "prediction_result"),
            "preservation_enrollment": ("health_enrollment", "attribution_enrollment"),
            "preservation_result": ("preservation_enrollment", "health_result", "attribution_result"),
        }
        edges = []
        for child, parents in dependencies.items():
            downstream = stages[child]
            if downstream is None:
                continue
            for parent in parents:
                upstream = stages[parent]
                if upstream is None or upstream.seq >= downstream.seq:
                    raise IntegrityError("invalid economic evidence dependency frontier")
                edges.append(
                    {
                        "from": upstream.event_id,
                        "to": downstream.event_id,
                        "dependency": parent + "->" + child,
                    }
                )
        stage_counts.update(k for k, v in stages.items() if v is not None)
        if rid in results:
            failures.update(results[rid].body["payload"]["failure_signatures"])
        graph.append(
            {
                "holdout": rid,
                "scope_hash": plan[rid].body["payload"]["scope_hash"],
                "training_registration": plan[rid].body["payload"]["training"],
                "training_evidence": plan[rid].body["payload"]["training_evidence"],
                "nodes": {k: v.event_id if v else None for k, v in stages.items()},
                "edges": edges,
                "holdout_evidence": score[rid].body["payload"]["holdout_evidence"]
                if rid in score
                else None,
                "missing_stages": [k for k, v in stages.items() if v is None],
                "status": results[rid].body["payload"]["status"]
                if rid in results
                else "PENDING_OR_UNENROLLED",
            }
        )
    return {
        "recipe": recipe(),
        "enrolled": len(enroll),
        "scored": len(results),
        "pending": len(enroll) - len(results),
        "graph_frontier": graph,
        "graph_commitment": digest(graph),
        "stage_counts": dict(sorted(stage_counts.items())),
        "failure_memory": dict(sorted(failures.items())),
        "assessments": [{"result_id": r.event_id, **r.body["payload"]} for r in results.values()],
        **AUTHORITY,
    }


def run_due(lake: Lake, *, now: datetime | None = None, limit: int = 10) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid preservation batch")
    lake.verify()
    records = lake.records(kind="RESEARCH")
    pp = [r for r in records if r.body["source"] == trials.SOURCE]
    aa = [r for r in records if r.body["source"] == attribution.SOURCE]
    hh = [r for r in records if r.body["source"] == health.SOURCE]
    ours = [r for r in records if r.body["source"] == SOURCE]
    attribution.inventory(pp, aa)
    health.inventory(pp, hh)
    inventory(pp, aa, hh, ours)
    ae, ar = _index(aa, "enroll"), _index(aa, "score")
    he, hr = _index(hh, "enroll"), _index(hh, "assess")
    enrolled, done = _index(ours, "enroll"), _index(ours, "score")
    added = scored = 0
    stamp = utc(now or datetime.now(UTC))
    for rid in sorted(ae, key=lambda k: ae[k].body["payload"]["interval"][0]):
        start = ae[rid].body["payload"]["interval"][0]
        if rid not in enrolled and rid in he and stamp < start and added < limit:
            body = _enroll(ae[rid], he[rid])
            enrolled[rid] = _append(
                lake,
                "enroll:" + rid,
                rid,
                body,
                now=now,
                earliest=max(ae[rid].ingested, he[rid].ingested),
                deadline=start,
            )
            ours.append(enrolled[rid])
            added += 1
        if rid in enrolled and rid in ar and rid in hr and rid not in done and scored < limit:
            body = _result(enrolled[rid], ar[rid], hr[rid])
            r = _append(
                lake,
                "score:" + rid,
                rid,
                body,
                now=now,
                earliest=max(ar[rid].ingested, hr[rid].ingested),
            )
            ours.append(r)
            scored += 1
    return {"new_enrollments": added, "new_scores": scored, **inventory(pp, aa, hh, ours)}
