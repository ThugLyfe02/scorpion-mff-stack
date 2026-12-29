"""Causal pre-signal liquidity fingerprints and fixed-cohort regime drift.

Only quote evidence available strictly before the signal determines its
fingerprint. Post-decision outcomes are labels, never classification inputs.
Descriptive drift is not a causal regime predictor or a promotion signal.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from . import execution_genome as genome
from . import execution_trials as trials
from .ledger import Event, IntegrityError, Lake, Record, digest, utc
from .registered import verifier_hash

SOURCE = "causal-regime-fingerprint-v1"
REGIMES = (*genome.REGIMES, genome.UNKNOWN)
AUTHORITY = {"execution_authority": False, "promotion_authority": False, "actual_fill_claim": False}
CAP = 50.0


def recipe() -> dict[str, Any]:
    return {
        "schema": "scorpion.regime-memory.v1",
        "code_hash": digest(Path(__file__).read_text(encoding="utf8")),
        "context_recipe_hash": digest(genome.recipe()),
        "regimes": list(REGIMES),
        "benchmark": list(trials.CHAMPION),
        "clip_bps": CAP,
        "selection": "STRICT_PRE_SIGNAL_QUOTE_IN_FROZEN_CAMPAIGN",
        "comparison": "MOST_RECENT_NONOVERLAPPING_SAME_SCOPE_AND_RECIPE",
        **AUTHORITY,
    }


def fingerprint(rows: list[genome.Row]) -> dict[str, Any]:
    if len({r.signal_id for r in rows}) != len(rows) or any(r.regime not in REGIMES for r in rows):
        raise IntegrityError("regime cohort identity mismatch")
    result = []
    for regime in REGIMES:
        selected = [r for r in rows if r.regime == regime]
        days: dict[str, list[float | None]] = defaultdict(list)
        for row in selected:
            v = row.values.get(trials.CHAMPION)
            if v is not None and not math.isfinite(v):
                raise IntegrityError("nonfinite benchmark value")
            days[row.day].append(None if v is None else max(-CAP, min(CAP, v)))
        matched = sum(x is not None for values in days.values() for x in values)
        result.append(
            {
                "regime": regime,
                "opportunities": len(selected),
                "matched": matched,
                "unknown": len(selected) - matched,
                "sessions": len(days),
                "composition": len(selected) / len(rows) if rows else None,
                "session_balanced_clipped_value_bounds": [
                    mean(
                        mean((-CAP if side == 0 else CAP) if v is None else v for v in values)
                        for values in days.values()
                    )
                    for side in (0, 1)
                ]
                if days
                else None,
                "membership_hash": digest([[r.signal_id, r.quote_id, r.regime] for r in selected]),
            }
        )
    return {"opportunities": len(rows), "regimes": result, "fingerprint_hash": digest(result)}


def drift(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    a = {r["regime"]: r for r in old["regimes"]}
    b = {r["regime"]: r for r in new["regimes"]}
    if set(a) != set(REGIMES) or set(b) != set(REGIMES):
        raise IntegrityError("regime fingerprint taxonomy changed")
    if not old["opportunities"] or not new["opportunities"]:
        return {"status": "INSUFFICIENT_COMPOSITION", "total_variation": None, "regime_changes": []}
    changes = []
    for key in REGIMES:
        x, y = a[key], b[key]
        bounds = None
        if x["matched"] and y["matched"]:
            lo, hi = x["session_balanced_clipped_value_bounds"]
            nlo, nhi = y["session_balanced_clipped_value_bounds"]
            bounds = [nlo - hi, nhi - lo]
        changes.append(
            {
                "regime": key,
                "composition_change": y["composition"] - x["composition"],
                "clipped_benchmark_change_bounds": bounds,
            }
        )
    distance = sum(abs(c["composition_change"]) for c in changes) / 2
    return {
        "status": "DESCRIPTIVE_COMPOSITION_DRIFT",
        "total_variation": distance,
        "regime_changes": changes,
    }


def run_due(lake: Lake, *, limit: int = 10) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid regime batch limit")
    lake.verify()
    regs, reports = trials._campaign_records(lake)
    prior = {
        r.body["payload"]["registration_id"]: r
        for r in lake.records(kind="RESEARCH")
        if r.body["source"] == SOURCE
    }
    pending = sorted((r for rid, r in reports.items() if rid not in prior), key=lambda r: r.seq)
    due = [r for r in pending if r.body["payload"]["verifier_hash"] == verifier_hash()]
    inserted = []
    for report in due[:limit]:
        rid = report.body["payload"]["registration_id"]
        reg = regs[rid]
        result, rows = genome._study(lake, reg, report)
        current = fingerprint(rows)
        scope = trials._scope(reg)
        interval = reg.body["payload"]["interval"]
        current_recipe = recipe()
        comparable = [
            r
            for r in prior.values()
            if r.body["payload"]["scope_hash"] == scope
            and r.body["payload"]["recipe"] == current_recipe
            and r.body["payload"]["interval"][1] <= interval[0]
            and r.body["payload"]["opportunities"] > 0
        ]
        previous = max(
            comparable, key=lambda r: (r.body["payload"]["interval"][1], r.seq), default=None
        )
        payload = {
            "recipe": current_recipe,
            "scope_hash": scope,
            "registration_id": rid,
            "report_id": report.event_id,
            "seal_id": result["seal_id"],
            "interval": interval,
            **current,
            "previous_fingerprint_id": previous.event_id if previous else None,
            "drift": drift(previous.body["payload"], current)
            if previous
            else {
                "status": "NO_COMPATIBLE_PRIOR_NONOVERLAPPING_CAMPAIGN",
                "total_variation": None,
                "regime_changes": [],
            },
            "statistical_significance_claim": False,
            **AUTHORITY,
        }
        with lake.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(
                "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, rid)
            ).fetchone()
            if old:
                r = Lake._record(old)
                if r.body["payload"] != payload:
                    raise IntegrityError("regime fingerprint changed")
            else:
                stamp = utc(datetime.now(UTC))
                eid = Lake._insert(
                    db,
                    Event("RESEARCH", SOURCE, rid, rid, stamp, stamp, "OBSERVED", payload).body(),
                    stamp,
                )
                row = db.execute("SELECT * FROM compound_events WHERE event_id=?", (eid,)).fetchone()
                if row is None:
                    raise IntegrityError("regime fingerprint append missing")
                r = Lake._record(row)
                db.commit()
            prior[rid] = r
            inserted.append(r.event_id)
    return {
        "fingerprints": inserted,
        "version_pinned": len(pending) - len(due),
        "remaining": max(0, len(due) - limit),
        **AUTHORITY,
    }


def inventory(records: list[Record], reports: dict[str, dict[str, Any]]) -> dict[str, Any]:
    seen = set()
    prior: dict[str, dict[str, Any]] = {}
    counts: Counter[str] = Counter()
    for r in records:
        p = r.body["payload"]
        reference = reports.get(p["registration_id"])
        if (
            reference is None
            or p["report_id"] != reference["evidence_id"]
            or p["seal_id"] != reference["seal_id"]
            or p["registration_id"] in seen
            or digest(p["regimes"]) != p["fingerprint_hash"]
            or sum(x["opportunities"] for x in p["regimes"]) != p["opportunities"]
            or any(p[k] is not v for k, v in AUTHORITY.items())
        ):
            raise IntegrityError("unlinked regime fingerprint")
        if p["previous_fingerprint_id"] is not None:
            old = prior.get(p["previous_fingerprint_id"])
            if (
                old is None
                or old["scope_hash"] != p["scope_hash"]
                or old["recipe"] != p["recipe"]
                or old["interval"][1] > p["interval"][0]
                or drift(old, p) != p["drift"]
            ):
                raise IntegrityError("invalid fingerprint comparison lineage")
        seen.add(p["registration_id"])
        prior[r.event_id] = p
        counts[p["drift"]["status"]] += 1
    return {
        "campaigns": len(seen),
        "comparisons": dict(counts),
        "regime_taxonomy": list(REGIMES),
        **AUTHORITY,
    }
