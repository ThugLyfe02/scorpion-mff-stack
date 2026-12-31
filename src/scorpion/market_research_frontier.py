"""Point-in-time contamination admission and adversarial holdout research.

No trade recommendation, executed fill, causal proof, independent source
authentication, or strategy promotion. All identities and clocks are declared.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from typing import Any

from .execution_meta_labels import _fields, _unique_json
from .market_intelligence_assets import (
    MAX_MS,
    MAX_QUOTES,
    MIN_GROUP,
    Quote,
    QuoteIndex,
    Study,
    _plan,
    digest,
    integer,
    mark,
    opaque,
    pinned,
)
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash

DELAYS = (0, 250, 1000, 5000)
# Fixed at source revision, no per-result tuning. Extra cost is round-trip
# normalized basis points on original entry; displayed depth remains a screen.
_STRESS = (("BASELINE", 0, 10000, 0), ("FRICTION", 0, 5000, 10),
           ("LATENCY", 1000, 5000, 10), ("SEVERE", 5000, 2500, 25))
_DISPOSITIONS = frozenset({"REJECTED", "MISSED", "DELAYED", "OBSERVED", "UNKNOWN"})
MAX_ENTRIES = 2000


def _fraction(value: Fraction | None) -> dict[str, int] | None:
    if value is None:
        return None
    return {"numerator": value.numerator, "denominator": value.denominator}


def _mean(values: list[int | None], groups: set[str]) -> Fraction | None:
    if len(values) < MIN_GROUP or len(groups) < MIN_GROUP or any(x is None for x in values):
        return None
    return Fraction(sum(x for x in values if x is not None), len(values))


def admission(plan: dict[str, Any], gate: dict[str, Any], *, as_of: int,
              plan_pin: str, tape_pin: str) -> tuple[tuple[Study, ...], dict[str, dict[str, Any]]]:
    """Validate complete frozen roster, embargo, declared source identities and split chronology."""
    studies, _ = _plan(plan)
    integer(as_of, 1, MAX_MS)
    _fields(gate, {"schema", "authority", "plan_sha256", "tape_sha256", "registered_ms",
                   "fit_cutoff_ms", "embargo_ms", "rows"})
    if (gate["schema"], gate["authority"]) != ("scorpion.research-frontier-plan.v1", "RESEARCH_ONLY"):
        raise ValueError("frontier plan scope")
    if gate["plan_sha256"] != digest(plan_pin) or gate["tape_sha256"] != digest(tape_pin):
        raise ValueError("frontier input pins")
    registered = integer(gate["registered_ms"], 1, as_of)
    if plan["registered_ms"] > registered:
        raise ValueError("frontier registration precedes study plan")
    fit_cutoff = integer(gate["fit_cutoff_ms"], 1, registered)
    embargo = integer(gate["embargo_ms"], 1, 86_400_000)
    rows = gate["rows"]
    if not isinstance(rows, list) or len(rows) != len(studies) or len(rows) > MAX_ENTRIES:
        raise ValueError("frontier roster mismatch")
    by_id = {s.identity: s for s in studies}
    result: dict[str, dict[str, Any]] = {}
    seen_events: set[str] = set()
    seen_evidence: set[str] = set()
    roles = set()
    for row in rows:
        _fields(row, {"study", "role", "source_event_sha256", "source_record_sha256",
                      "leakage_group", "feature_start_ms", "label_available_ms",
                      "disposition", "declared_delay_ms", "research_cost_units"})
        identity = opaque(row["study"])
        if identity in result or identity not in by_id:
            raise ValueError("duplicate or foreign study")
        s = by_id[identity]
        event = digest(row["source_event_sha256"])
        evidence = digest(row["source_record_sha256"])
        if event in seen_events or evidence in seen_evidence:
            raise ValueError("declared source reuse within frontier")
        seen_events.add(event)
        seen_evidence.add(evidence)
        opaque(row["leakage_group"])
        feature = integer(row["feature_start_ms"], 1, s.known_ms)
        if feature > s.regime_ms:
            raise ValueError("regime source outside declared feature window")
        available = integer(row["label_available_ms"], s.exit_ms, as_of)
        role = row["role"]
        if role not in ("FIT", "HOLDOUT"):
            raise ValueError("split role")
        if role != ("FIT" if s.known_ms < plan["split_ms"] else "HOLDOUT"):
            raise ValueError("role conflicts with frozen study split")
        roles.add(role)
        if role == "FIT" and available > fit_cutoff:
            raise ValueError("fit label after frozen cutoff")
        if role == "HOLDOUT" and feature <= fit_cutoff+embargo:
            raise ValueError("holdout feature overlap or embargo breach")
        if (role == "HOLDOUT" and plan["data_class"] == "DECLARED_PROSPECTIVE"
                and registered > feature):
            raise ValueError("holdout registration postdates feature window")
        disposition = row["disposition"]
        if disposition not in _DISPOSITIONS:
            raise ValueError("disposition class")
        delay = integer(row["declared_delay_ms"], 0, 86_400_000)
        if (disposition == "DELAYED") != (delay > 0):
            raise ValueError("inconsistent declared delay")
        integer(row["research_cost_units"], 1, 10**9)
        result[identity] = row
    if roles != {"FIT", "HOLDOUT"}:
        raise ValueError("fit and holdout both required")
    return studies, result


def _cohort_summary(values: list[int | None], groups: set[str]) -> dict[str, Any]:
    known = [x for x in values if x is not None]
    mean = _mean(values, groups)
    return {"total": len(values), "known": len(known), "unknown": len(values)-len(known),
            "declared_groups": len(groups), "mean_bps": _fraction(mean),
            "nonpositive": sum(x <= 0 for x in known) if mean is not None else None}


def _half_life(rows: list[dict[str, Any]]) -> dict[str, Any]:
    groups = {row["leakage_group"] for row in rows}
    means = [_mean([row["delays"][str(delay)] for row in rows], groups) for delay in DELAYS]
    crossing = None
    status = "INSUFFICIENT_OR_INCOMPLETE"
    if all(value is not None for value in means):
        baseline = means[0]
        assert baseline is not None
        if baseline <= 0:
            status = "NONPOSITIVE_BASELINE"
        else:
            for delay, value in zip(DELAYS[1:], means[1:], strict=True):
                assert value is not None
                if value*2 <= baseline:
                    crossing = delay
                    break
            status = "MEASURED_CROSSING" if crossing is not None else "NOT_OBSERVED_ON_GRID"
    return {"studies": len(rows), "declared_groups": len(groups),
            "grid_ms": list(DELAYS), "means_bps": [_fraction(x) for x in means],
            "first_measured_half_crossing_ms": crossing, "status": status}


def analyze_frontier(plan: dict[str, Any], tape: dict[str, Any], gate: dict[str, Any], *,
                     plan_pin: str, tape_pin: str, gate_pin: str, as_of: int) -> dict[str, Any]:
    """Fixed holdout-only analysis, signed source admission is a separate concern."""
    digest(gate_pin)
    studies, meta = admission(plan, gate, as_of=as_of, plan_pin=plan_pin, tape_pin=tape_pin)
    _fields(tape, {"schema", "authority", "quotes"})
    if (tape["schema"], tape["authority"]) != ("scorpion.market-quote-tape.v1", "RESEARCH_ONLY"):
        raise ValueError("tape scope")
    raw = tape["quotes"]
    if not isinstance(raw, list) or len(raw) > MAX_QUOTES:
        raise ValueError("tape roster")
    quotes = tuple(Quote(**row) for row in raw)
    instruments = {s.instrument for s in studies}
    if any(q.instrument not in instruments for q in quotes):
        raise ValueError("foreign quote")
    idx = QuoteIndex(quotes, as_of=as_of)
    age = plan["max_quote_age_ms"]
    holdout = []
    failures: dict[tuple[str, str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    caller_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    cohort_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    # Keep fit labels out of all output metrics entirely.
    for s in sorted(studies, key=lambda study: study.identity):
        row = meta[s.identity]
        if row["role"] != "HOLDOUT":
            continue
        delays: dict[str, int | None] = {}
        status_by_delay = {}
        for delay in DELAYS:
            result = mark(s, idx, as_of=as_of, max_age=age, delay=delay, clip=1, haircut_bps=10000)
            delays[str(delay)] = result.mark_bps
            status_by_delay[str(delay)] = result.status
        stress: dict[str, int | None] = {}
        stress_status = {}
        for name, delay, haircut, cost in _STRESS:
            result = mark(s, idx, as_of=as_of, max_age=age, delay=delay, clip=1, haircut_bps=haircut)
            stress[name] = None if result.mark_bps is None else result.mark_bps-cost
            stress_status[name] = result.status
        baseline = delays["0"]
        failure = failures[(s.strategy, s.market, s.regime)]
        if baseline is None:
            failure[status_by_delay["0"]] += 1
        elif baseline <= 0:
            failure["NONPOSITIVE_BASELINE_MARK"] += 1
        if baseline is not None and baseline > 0:
            if stress["SEVERE"] is None:
                failure["SEVERE_STRESS_UNSUPPORTED"] += 1
            elif stress["SEVERE"] <= 0:
                failure["SEVERE_STRESS_NONPOSITIVE"] += 1
        disposition = row["disposition"]
        opportunity: int | None = None
        if baseline is not None and disposition in ("MISSED", "REJECTED"):
            opportunity = baseline  # explicitly hypothetical missed immediate mark vs no exposure
        elif baseline is not None and disposition == "DELAYED":
            delayed = mark(s, idx, as_of=as_of, max_age=age, delay=row["declared_delay_ms"],
                           clip=1, haircut_bps=10000)
            if delayed.mark_bps is not None:
                opportunity = baseline-delayed.mark_bps
        view = {"study": s.identity, "strategy": s.strategy, "caller": s.caller,
                "market": s.market, "regime": s.regime, "leakage_group": row["leakage_group"],
                "delays": delays, "delay_status": status_by_delay,
                "stress": stress, "stress_status": stress_status,
                "disposition": disposition, "hypothetical_opportunity_bps": opportunity,
                "research_cost_units": row["research_cost_units"]}
        holdout.append(view)
        caller_groups[(s.caller, s.market, s.regime)].append(view)
        cohort_groups[(s.strategy, s.market, s.regime)].append(view)
    stress_summary: list[dict[str, Any]] = []
    priority: list[dict[str, Any]] = []
    for key, rows in sorted(cohort_groups.items()):
        groups = {row["leakage_group"] for row in rows}
        stress_summary.append({"strategy": key[0], "market": key[1], "regime": key[2],
                               "scenarios": {name: _cohort_summary(
                                   [row["stress"][name] for row in rows], groups)
                                   for name, *_ in _STRESS}})
        # Counts of unresolved observations per declared research cost, not expected alpha.
        missing = sum(row["stress"]["SEVERE"] is None for row in rows)
        cost = sum(row["research_cost_units"] for row in rows)
        priority.append({"strategy": key[0], "market": key[1], "regime": key[2],
                         "unknown_severe": missing, "declared_cost_units": cost,
                         "coverage_gap_per_cost": _fraction(Fraction(missing, cost))})
    priority.sort(key=lambda x: (-Fraction(x["unknown_severe"], x["declared_cost_units"]),
                                 x["strategy"], x["market"], x["regime"]))
    opportunities = []
    for disposition in ("REJECTED", "MISSED", "DELAYED"):
        group = [r for r in holdout if r["disposition"] == disposition]
        metrics = _cohort_summary([r["hypothetical_opportunity_bps"] for r in group],
                                  {r["leakage_group"] for r in group})
        opportunities.append({"disposition": disposition, **metrics})
    claims = []
    for _, row in sorted(meta.items()):
        claims.append({k: row[k] for k in (
            "study", "role", "source_event_sha256", "source_record_sha256", "leakage_group",
            "feature_start_ms", "label_available_ms",
        )})
    report = {
        "schema": "scorpion.market-research-frontier.v1", "authority": "RESEARCH_ONLY",
        "data_class": plan["data_class"], "plan_sha256": plan_pin, "tape_sha256": tape_pin,
        "gate_sha256": gate_pin, "as_of_ms": as_of,
        "canonical_plan_sha256": stable_hash(plan), "canonical_tape_sha256": stable_hash(tape),
        "canonical_gate_sha256": stable_hash(gate), "embargo_ms": gate["embargo_ms"],
        "fit_cutoff_ms": gate["fit_cutoff_ms"], "declared_freeze_ms": gate["registered_ms"],
        "fit_count": len(studies)-len(holdout), "holdout_count": len(holdout),
        "admission_claims": claims, "holdout_rows": holdout,
        "failure_atlas": [{"strategy": k[0], "market": k[1], "regime": k[2],
                           "findings": dict(sorted(v.items()))} for k, v in sorted(failures.items())],
        "adversarial_stress": stress_summary,
        "half_life": [{"caller": key[0], "market": key[1], "regime": key[2],
                       **_half_life(rows)} for key, rows in sorted(caller_groups.items())],
        "opportunity_cost": opportunities, "research_priority": priority,
        "source_authenticity_verified": False, "independence_verified": False,
        "certifies_performance": False, "certifies_execution": False,
        "authorizes_orders": False, "authorizes_promotion": False,
        "authorizes_spending": False, "authorizes_data_redistribution": False,
    }
    normalized = _unique_json(canonical_json(report).encode())
    return {**normalized, "report_sha256": stable_hash(normalized)}


def verify_frontier(report: dict[str, Any]) -> None:
    if (report.get("schema"), report.get("authority")) != (
        "scorpion.market-research-frontier.v1", "RESEARCH_ONLY",
    ):
        raise ValueError("frontier scope")
    for field in ("source_authenticity_verified", "independence_verified", "certifies_performance",
                  "certifies_execution", "authorizes_orders", "authorizes_promotion",
                  "authorizes_spending", "authorizes_data_redistribution"):
        if report.get(field) is not False:
            raise ValueError("frontier authority")
    pin = digest(report.get("report_sha256"))
    if stable_hash({k: v for k, v in report.items() if k != "report_sha256"}) != pin:
        raise ValueError("frontier integrity")
    claims = report.get("admission_claims")
    rows = report.get("holdout_rows")
    fit = integer(report.get("fit_count"), 1, MAX_ENTRIES)
    hold = integer(report.get("holdout_count"), 1, MAX_ENTRIES)
    if (not isinstance(claims, list) or not isinstance(rows, list) or fit+hold > MAX_ENTRIES
            or len(claims) != fit+hold or len(rows) != hold):
        raise ValueError("frontier roster")
    seen = {}
    embargo = integer(report["embargo_ms"], 1, 86_400_000)
    freeze = integer(report["declared_freeze_ms"], 1, integer(report["as_of_ms"], 1, MAX_MS))
    cutoff = integer(report["fit_cutoff_ms"], 1, freeze)
    for row in claims:
        _fields(row, {"study", "role", "source_event_sha256", "source_record_sha256",
                      "leakage_group", "feature_start_ms", "label_available_ms"})
        identity = opaque(row["study"])
        if identity in seen or row["role"] not in ("FIT", "HOLDOUT"):
            raise ValueError("frontier claim identity")
        seen[identity] = row
        digest(row["source_event_sha256"])
        digest(row["source_record_sha256"])
        opaque(row["leakage_group"])
        start = integer(row["feature_start_ms"], 1, MAX_MS)
        available = integer(row["label_available_ms"], start, integer(report["as_of_ms"], 1, MAX_MS))
        if (row["role"] == "FIT" and available > cutoff) or (
            row["role"] == "HOLDOUT" and start <= cutoff + embargo
        ):
            raise ValueError("frontier claim chronology")
    holdouts = {k for k, v in seen.items() if v["role"] == "HOLDOUT"}
    if (len(holdouts) != hold or len({row["study"] for row in rows}) != hold
            or holdouts != {row["study"] for row in rows}):
        raise ValueError("frontier holdout roster")
    for field in ("source_event_sha256", "source_record_sha256"):
        if len({row[field] for row in claims}) != len(claims):
            raise ValueError("frontier duplicate source")
    integer(report["embargo_ms"], 1, 86_400_000)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for label in ("plan", "tape", "gate"):
        parser.add_argument("--"+label, type=Path, required=True)
        parser.add_argument("--"+label+"-sha256", required=True)
    parser.add_argument("--as-of-ms", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = analyze_frontier(pinned(args.plan, args.plan_sha256, 4 << 20),
                                  pinned(args.tape, args.tape_sha256, 32 << 20),
                                  pinned(args.gate, args.gate_sha256, 4 << 20),
                                  plan_pin=args.plan_sha256, tape_pin=args.tape_sha256,
                                  gate_pin=args.gate_sha256, as_of=args.as_of_ms)
        publish_private_artifact(args.out, canonical_json(report).encode(), limit=16 << 20)
        print(canonical_json({"status": "FRONTIER_RESEARCH_WRITTEN",
                              "report_sha256": report["report_sha256"],
                              "authorizes_orders": False}))
        return 0
    except Exception:
        print('{"status":"FRONTIER_RESEARCH_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
