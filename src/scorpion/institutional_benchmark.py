"""Frozen-roster paired probability benchmark; research only, not return evidence.

Separate plan, forecasts and elapsed outcome sources. Missing forecasts scored
with explicitly declared neutral 0.5; missing labels block aggregate scores.
Scores use exact integer squared error and equal-weight declared groups.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from .execution_meta_labels import _fields
from .institutional_filings import MAX_NS
from .institutional_flow import symbol
from .market_intelligence_assets import digest, integer, opaque
from .provenance import stable_hash

SCALE = 1_000_000
MAX_CASES = 2048
MAX_MODELS = 8
PLAN_SCHEMA = "scorpion.institutional-benchmark-plan.v1"
REPORT_SCHEMA = "scorpion.institutional-benchmark-report.v1"


@dataclass(frozen=True, slots=True)
class Case:
    identity: str
    instrument: str
    leakage_group: str
    feature_recipe_sha256: str
    feature_start_ns: int
    feature_known_ns: int
    decision_ns: int
    label_event_ns: int

    def __post_init__(self) -> None:
        opaque(self.identity)
        symbol(self.instrument)
        opaque(self.leakage_group)
        digest(self.feature_recipe_sha256)
        integer(self.feature_start_ns, 1, MAX_NS)
        integer(self.feature_known_ns, self.feature_start_ns, MAX_NS)
        integer(self.decision_ns, self.feature_known_ns, MAX_NS)
        integer(self.label_event_ns, self.decision_ns+1, MAX_NS)


@dataclass(frozen=True, slots=True)
class Forecast:
    case: str
    model: str
    feature_sha256: str
    known_ns: int
    probability_ppm: int | None

    def __post_init__(self) -> None:
        opaque(self.case)
        digest(self.model)
        digest(self.feature_sha256)
        integer(self.known_ns, 1, MAX_NS)
        if self.probability_ppm is not None:
            integer(self.probability_ppm, 0, SCALE)


@dataclass(frozen=True, slots=True)
class Outcome:
    case: str
    known_ns: int
    source_sha256: str
    value: int

    def __post_init__(self) -> None:
        opaque(self.case)
        digest(self.source_sha256)
        integer(self.known_ns, 1, MAX_NS)
        integer(self.value, 0, 1)


def validate_plan(plan: dict[str, Any]) -> tuple[tuple[Case, ...], tuple[str, ...]]:
    _fields(plan, {"schema", "authority", "campaign", "declared_freeze_ns", "embargo_ns",
                   "data_class", "target_definition_sha256", "baseline", "models", "cases"})
    if (plan["schema"], plan["authority"]) != (PLAN_SCHEMA, "RESEARCH_ONLY"):
        raise ValueError("benchmark plan scope")
    opaque(plan["campaign"])
    digest(plan["target_definition_sha256"])
    if plan["data_class"] not in ("SYNTHETIC", "DECLARED_HISTORICAL", "DECLARED_PROSPECTIVE"):
        raise ValueError("benchmark data class")
    freeze = integer(plan["declared_freeze_ns"], 1, MAX_NS)
    embargo = integer(plan["embargo_ns"], 1, 7*86400*10**9)
    if not isinstance(plan["models"], list) or not 2 <= len(plan["models"]) <= MAX_MODELS:
        raise ValueError("model roster")
    models = tuple(digest(m) for m in plan["models"])
    if models != tuple(sorted(set(models))) or plan["baseline"] not in models:
        raise ValueError("model identity or baseline")
    if not isinstance(plan["cases"], list) or not 1 <= len(plan["cases"]) <= MAX_CASES:
        raise ValueError("case roster")
    cases = tuple(Case(**row) for row in plan["cases"])
    if len({r.identity for r in cases}) != len(cases):
        raise ValueError("duplicate case")
    by_group: dict[tuple[str, str], list[Case]] = defaultdict(list)
    for case in cases:
        if case.feature_start_ns <= freeze:
            raise ValueError("feature window precedes declared freeze")
        by_group[("instrument", case.instrument)].append(case)
        by_group[("group", case.leakage_group)].append(case)
    for group in by_group.values():
        ordered = sorted(group, key=lambda r: r.feature_start_ns)
        for left, right in zip(ordered, ordered[1:], strict=False):
            if right.feature_start_ns <= left.label_event_ns+embargo:
                raise ValueError("overlapping benchmark evidence horizon")
    return cases, models


def _json_fraction(value: Fraction | None) -> dict[str, int] | None:
    return None if value is None else {"numerator": value.numerator, "denominator": value.denominator}


def evaluate(plan: dict[str, Any], forecasts: tuple[Forecast, ...],
             outcomes: tuple[Outcome, ...], *, as_of_ns: int) -> dict[str, Any]:
    cases, models = validate_plan(plan)
    integer(as_of_ns, 1, MAX_NS)
    by_case = {c.identity: c for c in cases}
    if any(c.label_event_ns > as_of_ns for c in cases):
        raise ValueError("benchmark horizon not elapsed")
    if len(forecasts) > len(cases)*len(models) or len(outcomes) > len(cases):
        raise ValueError("benchmark evidence bounds")
    predicted: dict[tuple[str, str], Forecast] = {}
    feature_sources: dict[str, str] = {}
    feature_owners: dict[str, str] = {}
    for f in forecasts:
        case = by_case.get(f.case)
        if (case is None or f.model not in models or (f.case, f.model) in predicted
                or not case.feature_known_ns <= f.known_ns <= case.decision_ns):
            raise ValueError("foreign, duplicate, or late forecast")
        if (feature_sources.get(f.case, f.feature_sha256) != f.feature_sha256
                or feature_owners.get(f.feature_sha256, f.case) != f.case):
            raise ValueError("inconsistent or reused forecast feature evidence")
        feature_sources[f.case] = f.feature_sha256
        feature_owners[f.feature_sha256] = f.case
        predicted[(f.case, f.model)] = f
    observed: dict[str, Outcome] = {}
    sources: set[str] = set()
    for o in outcomes:
        case = by_case.get(o.case)
        if (case is None or o.case in observed or o.source_sha256 in sources
                or o.source_sha256 in feature_owners
                or not case.label_event_ns <= o.known_ns <= as_of_ns):
            raise ValueError("foreign, reused, or unelapsed outcome evidence")
        observed[o.case] = o
        sources.add(o.source_sha256)
    complete = len(observed) == len(cases)
    scores: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    metrics = []
    for model in models:
        coverage = 0
        bins: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for c in cases:
            forecast = predicted.get((c.identity, model))
            p = None if forecast is None else forecast.probability_ppm
            if p is not None:
                coverage += 1
            else:
                p = SCALE//2  # frozen abstention benchmark, never remove row
            if c.identity in observed:
                y = observed[c.identity].value
                scores[model][c.leakage_group].append((p-y*SCALE)**2)
                bins[min(9, p//100_000)].append((p, y))
        groups = scores[model]
        score = (sum((Fraction(sum(values), len(values)*SCALE**2)
                      for values in groups.values()), Fraction())/len(groups)
                 if complete and len(groups) >= 5 else None)
        calibration = []
        for index, rows in sorted(bins.items()):
            if len(rows) >= 5 and complete:
                calibration.append({"bin": index, "count": len(rows),
                                    "mean_probability": _json_fraction(
                                        Fraction(sum(p for p, _ in rows), len(rows)*SCALE)),
                                    "observed_frequency": _json_fraction(
                                        Fraction(sum(y for _, y in rows), len(rows)))})
        metrics.append({"model": model, "forecast_count": coverage,
                        "abstained_or_missing": len(cases)-coverage,
                        "observed_label_count": len(observed), "declared_groups": len(groups),
                        "equal_group_brier": _json_fraction(score),
                        "calibration_including_neutral_abstentions": calibration})
    comparisons = []
    baseline = plan["baseline"]
    for model in models:
        if model == baseline:
            continue
        deltas = []
        if complete and len(scores[baseline]) >= 5:
            for group, base in sorted(scores[baseline].items()):
                other = scores[model][group]
                # Positive means the candidate has lower squared error.
                deltas.append(Fraction(sum(base)-sum(other), len(base)*SCALE**2))
        comparisons.append({"model": model, "baseline": baseline,
                            "paired_equal_group_brier_improvement": _json_fraction(
                                sum(deltas, Fraction())/len(deltas) if deltas else None),
                            "better_groups": sum(x > 0 for x in deltas) if deltas else None,
                            "worse_groups": sum(x < 0 for x in deltas) if deltas else None})
    report = {"schema": REPORT_SCHEMA, "authority": "RESEARCH_ONLY", "campaign": plan["campaign"],
              "plan_sha256": stable_hash(plan), "as_of_ns": as_of_ns,
              "data_class": plan["data_class"],
              "forecast_sha256": stable_hash(sorted(forecasts, key=lambda f: (f.case, f.model))),
              "outcome_sha256": stable_hash(sorted(outcomes, key=lambda o: o.case)),
              "outcome_sources": sorted(sources), "feature_sources": sorted(feature_owners),
              "case_count": len(cases),
              "label_count": len(observed), "metrics": metrics, "comparisons": comparisons,
              "abstention_probability_ppm": SCALE//2, "source_authenticity_verified": False,
              "independence_verified": False, "certifies_performance": False,
              "authorizes_orders": False, "authorizes_model_promotion": False}
    return {**report, "report_sha256": stable_hash(report)}


def verify_result(report: dict[str, Any]) -> None:
    if (report.get("schema"), report.get("authority")) != (REPORT_SCHEMA, "RESEARCH_ONLY"):
        raise ValueError("benchmark report scope")
    if any(report.get(k) is not False for k in (
        "source_authenticity_verified", "independence_verified", "certifies_performance",
        "authorizes_orders", "authorizes_model_promotion",
    )):
        raise ValueError("benchmark report authority")
    if stable_hash({k: v for k, v in report.items() if k != "report_sha256"}) != digest(
        report.get("report_sha256")
    ):
        raise ValueError("benchmark report integrity")
    opaque(report["campaign"])
    digest(report["plan_sha256"])
    digest(report["forecast_sha256"])
    digest(report["outcome_sha256"])
    integer(report["as_of_ns"], 1, MAX_NS)
    count = integer(report["case_count"], 1, MAX_CASES)
    observed = integer(report["label_count"], 0, count)
    sources = report["outcome_sources"]
    if not isinstance(sources, list) or len(sources) != observed or sources != sorted(
        set(digest(s) for s in sources)
    ):
        raise ValueError("benchmark label evidence")
    features = report["feature_sources"]
    if (not isinstance(features, list) or len(features) > count
            or features != sorted(set(digest(s) for s in features))
            or set(features) & set(sources)):
        raise ValueError("benchmark feature evidence")
