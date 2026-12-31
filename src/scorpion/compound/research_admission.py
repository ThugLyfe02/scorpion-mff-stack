"""Prospective cohort admission and negative research memory.

Only the research scheduler is mediated. The existing frozen recipes and
campaign verifier remain byte-for-byte unchanged. Shared cohorts are explicitly
multi-family experiments, never multiple independent market observations.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from . import execution_genome, execution_trials, predictive_trials, research_lineage
from .ledger import Event, IntegrityError, Lake, Record, digest, utc
from .registered import SOURCE as CAMPAIGN_SOURCE

SOURCE = "prospective-cohort-admission-v1"
AUTHORITY = {
    "execution_authority": False,
    "promotion_authority": False,
    "independence_claim": False,
    "compute_spend_authority": False,
}
MODULES = {
    "execution": execution_trials,
    "genome": execution_genome,
    "prediction": predictive_trials,
}
FAMILY_SOURCES = {module.SOURCE: name for name, module in MODULES.items()}


def relevant(record: Record) -> bool:
    b = record.body
    return b["source"] == SOURCE or research_lineage.relevant(record)


def _overlaps(first: Record, second: Record) -> bool:
    a, b = first.body["payload"]["interval"]
    c, d = second.body["payload"]["interval"]
    return bool(a < d and c < b)


def _decision(reg: Record, seen: dict[str, Record], *, stamp: str) -> dict[str, Any]:
    start, end = reg.body["payload"]["interval"]
    conflicts = sorted(
        rid for rid, old in seen.items() if rid != reg.event_id and _overlaps(reg, old)
    )
    return {
        "schema": "scorpion.cohort-admission.v1",
        "registration": reg.event_id,
        "registration_digest": reg.digest,
        "interval": [start, end],
        "family_group": sorted(MODULES),
        "conflicts": conflicts,
        "status": "QUARANTINED_OVERLAP"
        if conflicts
        else "EXPIRED_NO_ADMISSION"
        if stamp >= start
        else "ADMITTED_SHARED_COHORT",
        "protocol": "ONE_COHORT_MAY_SUPPORT_MULTIPLE_DEPENDENT_FAMILY_TRIALS",
        **AUTHORITY,
    }


def catalog(
    records: list[Record],
) -> tuple[dict[str, Record], dict[str, Record], dict[tuple[str, str], Record]]:
    regs: dict[str, Record] = {}
    occupied: dict[str, Record] = {}
    decisions: dict[str, Record] = {}
    plans: dict[tuple[str, str], Record] = {}
    for record in sorted(records, key=lambda r: r.seq):
        b, p = record.body, record.body["payload"]
        if b["source"] == CAMPAIGN_SOURCE and b["kind"] == "CAMPAIGN_REGISTRATION":
            regs[record.event_id] = record
        elif b["source"] == SOURCE:
            rid = p["registration"]
            if (
                rid not in regs
                or rid in decisions
                or b["source_id"] != rid
                or b["subject"] != rid
                or b["kind"] != "RESEARCH"
                or b["provenance"] != "OBSERVED"
                or p != _decision(regs[rid], occupied, stamp=record.ingested)
            ):
                raise IntegrityError("cohort admission failed chronological reconstruction")
            decisions[rid] = record
            if p["status"] == "ADMITTED_SHARED_COHORT":
                occupied[rid] = regs[rid]
        elif b["source"] in FAMILY_SOURCES and b["source_id"].startswith(("trial:", "plan:")):
            rid = b["subject"]
            family = FAMILY_SOURCES[b["source"]]
            if rid not in regs or (family, rid) in plans:
                raise IntegrityError("unknown or duplicate cohort plan")
            plans[family, rid] = record
            # Legacy plans cannot be rewritten. They still occupy their market window.
            occupied[rid] = regs[rid]
    return regs, decisions, plans


def _read(db: Any) -> list[Record]:
    rows = db.execute(
        "SELECT * FROM compound_events WHERE source IN (?,?,?,?,?) "
        "AND (kind='CAMPAIGN_REGISTRATION' OR kind='CAMPAIGN_EVIDENCE' "
        "OR source=? OR source_id LIKE 'plan:%' OR source_id LIKE 'trial:%' "
        "OR source_id LIKE 'score:%') ORDER BY seq",
        (CAMPAIGN_SOURCE, SOURCE, *FAMILY_SOURCES, SOURCE),
    )
    return [Lake._record(row) for row in rows]


def reserve(lake: Lake, rid: str, *, now: datetime | None = None) -> Record:
    """Serialized first-writer admission; retries never revise the decision."""
    lake.verify()
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        regs, decisions, plans = catalog(_read(db))
        if rid in decisions:
            return decisions[rid]
        if rid not in regs:
            raise IntegrityError("unknown holdout registration")
        occupied = {
            key: regs[key]
            for key, value in decisions.items()
            if value.body["payload"]["status"] == "ADMITTED_SHARED_COHORT"
        }
        occupied.update({key: regs[key] for _, key in plans})
        stamp = utc(now or datetime.now(UTC))
        if stamp < regs[rid].ingested:
            raise IntegrityError("admission predates registration")
        payload = _decision(regs[rid], occupied, stamp=stamp)
        eid = Lake._insert(
            db, Event("RESEARCH", SOURCE, rid, rid, stamp, stamp, "OBSERVED", payload).body(), stamp
        )
        row = db.execute("SELECT * FROM compound_events WHERE event_id=?", (eid,)).fetchone()
        result = Lake._record(row)
        db.commit()
        return result


def inventory(records: list[Record]) -> dict[str, Any]:
    """Preserve negative evidence by exact recipe and observed status.

    No inference that identical recipe hashes imply equivalent economics, or
    that different hashes imply different mechanisms.
    """
    _, decisions, plans = catalog(records)
    lineage = research_lineage.catalog(records)
    memory: dict[tuple[str, str, str, str], set[str]] = {}
    failures: dict[tuple[str, str, str, str], set[str]] = {}
    by_id = {r.event_id: r for r in records}
    for row in lineage:
        plan = plans[row["family"], row["holdout_registration"]]
        scope = plan.body["payload"]["scope_hash"]
        key = (row["family"], scope, row["recipe_hash"], row["status"])
        memory.setdefault(key, set()).add(row["holdout_registration"])
        score = by_id[row["score_id"]].body["payload"]
        reasons = set(score.get("failure_reasons", []))
        for gate_family in ("gates", "direction_gates", "execution_gates"):
            for gate, passed in score.get(gate_family, {}).items():
                if passed is False:
                    reasons.add(gate_family + ":" + gate)
        for reason in reasons:
            failures.setdefault((*key[:3], reason), set()).add(row["holdout_registration"])
    governed = 0
    quarantined = 0
    legacy = 0
    for (_, rid), plan in plans.items():
        decision = decisions.get(rid)
        if decision is None or decision.seq >= plan.seq:
            legacy += 1
        elif decision.body["payload"]["status"] == "ADMITTED_SHARED_COHORT":
            governed += 1
        else:
            quarantined += 1
    return {
        "admission_dispositions": dict(
            Counter(r.body["payload"]["status"] for r in decisions.values())
        ),
        "governed_plans": governed,
        "legacy_or_unmediated_plans": legacy,
        "plans_after_quarantine": quarantined,
        "unique_scored_cohorts": len({r["holdout_registration"] for r in lineage}),
        "score_attempts": len(lineage),
        "failure_memory": [
            {
                "family": key[0],
                "scope_hash": key[1],
                "recipe_hash": key[2],
                "failure_signature": digest(list(key)),
                "reason": key[3],
                "distinct_holdouts": len(ids),
            }
            for key, ids in sorted(failures.items())
        ],
        "epistemic_memory": [
            {
                "family": key[0],
                "scope_hash": key[1],
                "recipe_hash": key[2],
                "status": key[3],
                "distinct_holdouts": len(ids),
            }
            for key, ids in sorted(memory.items())
        ],
        **AUTHORITY,
    }


def run_due(
    lake: Lake, *, family: str | None = None, now: datetime | None = None, limit: int = 10
) -> dict[str, Any]:
    """Settle prior experiments first, then reserve fresh research windows.

    Existing plans are scored even if they predate the gateway. Old recipes are
    retained for their pinned worker rather than silently reinterpreted.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid research batch")
    if family is not None and family not in MODULES:
        raise ValueError("unknown research family")
    anchor = lake.verify()
    records = [r for r in lake.records(through=anchor[0]) if relevant(r)]
    regs, decisions, plans = catalog(records)
    reports = {
        r.body["payload"]["registration_id"]: r
        for r in records
        if r.body["source"] == CAMPAIGN_SOURCE and r.body["kind"] == "CAMPAIGN_EVIDENCE"
    }
    scored = {
        (row["family"], row["holdout_registration"]) for row in research_lineage.catalog(records)
    }
    stamp = utc(now or datetime.now(UTC))
    through = utc(datetime.fromisoformat(stamp) + timedelta(hours=24))
    active = [family] if family else list(MODULES)
    recipes = {
        "execution": execution_trials._recipe(),
        "genome": execution_genome.recipe(),
        "prediction": predictive_trials.recipe(),
    }
    results: list[dict[str, Any]] = []
    pinned = []
    due = sorted(
        ((f, rid) for f, rid in plans if f in active and rid in reports and (f, rid) not in scored),
        key=lambda pair: (reports[pair[1]].seq, pair[0]),
    )
    compatible = []
    for f, rid in due:
        if plans[f, rid].body["payload"]["recipe"] != recipes[f]:
            pinned.append({"family": f, "registration": rid})
        else:
            compatible.append((f, rid))
    for f, rid in compatible[:limit]:
        result = MODULES[f].score(lake, rid, now=now)
        results.append(
            {"family": f, "registration": rid, "action": "SCORE", "status": result["status"]}
        )
    candidates = sorted(
        (reg for reg in regs.values() if stamp < reg.body["payload"]["interval"][0] <= through),
        key=lambda r: (r.body["payload"]["interval"][0], r.event_id),
    )
    work = 0
    for reg in candidates:
        rid = reg.event_id
        if rid in decisions and decisions[rid].body["payload"]["status"] != "ADMITTED_SHARED_COHORT":
            continue
        for f in active:
            if (f, rid) in plans:
                continue
            latest = (
                execution_genome._latest(regs, reports, reg)
                if f == "genome"
                else execution_trials._latest_training(regs, reports, reg)
            )
            if latest is None or latest[1].ingested > stamp:
                continue
            if work >= limit:
                break
            work += 1
            admission = reserve(lake, rid, now=now)
            status = admission.body["payload"]["status"]
            if status == "ADMITTED_SHARED_COHORT":
                result = MODULES[f].freeze(lake, rid, now=now)
                status = result.get("status", result.get("discovery", {}).get("status", "FROZEN"))
            results.append({"family": f, "registration": rid, "action": "FREEZE", "status": status})
            if admission.body["payload"]["status"] != "ADMITTED_SHARED_COHORT":
                break
        if work >= limit:
            break
    return {
        "results": results,
        "remaining_compatible_scores": max(0, len(compatible) - limit),
        "version_pinned_unscored": pinned,
        "legacy_or_unmediated_plans": inventory(records)["legacy_or_unmediated_plans"],
        **AUTHORITY,
    }


def marginal_priority(
    memory: dict[str, Any], proposals: list[dict[str, Any]], *, budget_cents: int
) -> dict[str, Any]:
    """Review-only novelty-per-quoted-cent schedule; not a prediction of P&L.

    Each candidate identifies an exact family/scope/recipe, with a positive
    operator cost and a bounded opportunity count. A previously tried recipe
    is discounted rather than banned from fresh out-of-sample replication.
    """
    from fractions import Fraction

    if type(budget_cents) is not int or budget_cents < 0:
        raise ValueError("invalid compute budget")
    tried: Counter[tuple[str, str, str]] = Counter()
    for r in memory["epistemic_memory"]:
        tried[r["family"], r["scope_hash"], r["recipe_hash"]] += r["distinct_holdouts"]
    ranked = []
    seen = set()
    for p in proposals:
        if set(p) != {"family", "scope_hash", "recipe_hash", "cost_cents", "opportunities"}:
            raise ValueError("proposal fields differ")
        key = (p["family"], p["scope_hash"], p["recipe_hash"])
        if p["family"] not in MODULES or key in seen:
            raise ValueError("duplicate or unknown proposal")
        if any(
            not isinstance(x, str) or len(x) != 64 or any(c not in "0123456789abcdef" for c in x)
            for x in key[1:]
        ):
            raise ValueError("invalid proposal hash")
        if (
            type(p["cost_cents"]) is not int
            or p["cost_cents"] <= 0
            or (type(p["opportunities"]) is not int or not 1 <= p["opportunities"] <= 10000)
        ):
            raise ValueError("invalid review estimates")
        seen.add(key)
        weight = Fraction(p["opportunities"], p["cost_cents"] * (1 + tried[key]))
        ranked.append((weight, key, p))
    remaining = budget_cents
    selected, deferred = [], []
    for weight, key, p in sorted(ranked, key=lambda r: (-r[0], r[1])):
        row = {
            **p,
            "prior_cohort_attempts": tried[key],
            "priority_ratio": [weight.numerator, weight.denominator],
        }
        if p["cost_cents"] <= remaining:
            remaining -= p["cost_cents"]
            selected.append(row)
        else:
            deferred.append(row)
    return {
        "selected": selected,
        "deferred": deferred,
        "remaining_cents": remaining,
        "budget_cents": budget_cents,
        "memory_hash": digest(memory),
        "estimated_information_not_realized": True,
        **AUTHORITY,
    }
