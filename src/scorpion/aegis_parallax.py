"""Parallax: preserve disagreement and test competing world-model predictions.

All forecasts share one binary estimand and cutoff per case. No consensus vote
or descriptive disagreement statistic is evidence of causal truth.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .aegis_arena import _number, _pin
from .aegis_court import CourtCase, CourtReport, Forecast, Outcome, evaluate_court
from .execution_meta_labels import _fields, _stamp, _text
from .provenance import stable_hash

LENSES = frozenset({"CAUSAL", "MICROSTRUCTURE", "BEHAVIORAL", "ROBUST_BAYESIAN"})


@dataclass(frozen=True, slots=True)
class Lens:
    agent: str
    method: str


@dataclass(frozen=True, slots=True)
class Disagreement:
    case: str
    probabilities: tuple[tuple[str, float], ...]
    missing_lenses: tuple[str, ...]
    range: float | None
    variance: float | None
    outcome: int | None
    reference_loss: float | None
    average_lens_loss: float | None


@dataclass(frozen=True, slots=True)
class ParallaxReport:
    court: CourtReport
    disagreements: tuple[Disagreement, ...]
    complete_cases: int
    high_disagreement_cases: int
    high_disagreement_reference_loss: float | None
    low_disagreement_reference_loss: float | None
    report_sha256: str
    authority: str = "RESEARCH_REVIEW_ONLY"
    verifies_method_independence: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def evaluate_parallax(
    cases: tuple[CourtCase, ...], lenses: tuple[Lens, ...],
    forecasts: tuple[Forecast, ...], outcomes: tuple[Outcome, ...], *,
    reference: str, threshold: float, alpha: float, as_of: datetime,
) -> ParallaxReport:
    if len(lenses) != len(LENSES) or {v.method for v in lenses} != LENSES:
        raise ValueError("parallax lens roster")
    agents = tuple(v.agent for v in lenses)
    if len(set(agents)) != len(agents) or reference in agents:
        raise ValueError("parallax distinct reference and lenses required")
    if not math.isfinite(threshold) or not 0 < threshold <= 1:
        raise ValueError("parallax disagreement threshold")
    court = evaluate_court(
        cases, (*agents, reference), forecasts, outcomes,
        reference=reference, alpha=alpha, as_of=as_of,
    )
    predictions = {(v.agent, v.case): v.probability for v in forecasts}
    truth = {v.case: v.value for v in outcomes}
    rows = []
    high: list[float] = []
    low: list[float] = []
    for case in sorted(cases, key=lambda v: (v.resolves, v.identity)):
        if case.resolves > as_of:
            continue
        probs = tuple(sorted((lens.method, predictions[(lens.agent, case.identity)])
                             for lens in lenses if (lens.agent, case.identity) in predictions))
        missing = tuple(sorted(LENSES-{method for method, _ in probs}))
        y = truth.get(case.identity)
        ref = predictions.get((reference, case.identity))
        loss = (ref-y)**2 if ref is not None and y is not None else None
        spread = variance = avg_loss = None
        if not missing:
            values = [p for _, p in probs]
            spread = max(values)-min(values)
            variance = statistics.pvariance(values)
            if y is not None:
                avg_loss = statistics.fmean((p-y)**2 for p in values)
            if loss is not None:
                (high if spread >= threshold else low).append(loss)
        rows.append(Disagreement(case.identity, probs, missing, spread, variance, y,
                                 loss, avg_loss))
    # Conditional descriptive summaries, not a test that disagreement predicts error.
    complete = sum(not v.missing_lenses for v in rows)
    high_count = sum(v.range is not None and v.range >= threshold for v in rows)
    material = (court, tuple(rows), complete, high_count,
                statistics.fmean(high) if high else None,
                statistics.fmean(low) if low else None)
    return ParallaxReport(*material, stable_hash(("parallax-v1", threshold, lenses, material)))


def load_parallax(path: Path, pin: str, *, as_of: datetime) -> ParallaxReport:
    d = _pin(path, pin, 16 << 20)
    _fields(d, {"schema", "authority", "cases", "lenses", "forecasts", "outcomes",
                "reference", "alpha", "disagreement_threshold"})
    if d["schema"] != "scorpion.parallax.v1" or d["authority"] != "RESEARCH_ONLY":
        raise ValueError("parallax authority")
    for name, bound in (("cases", 4096), ("lenses", 4), ("forecasts", 20480),
                        ("outcomes", 4096)):
        if not isinstance(d[name], list) or len(d[name]) > bound:
            raise ValueError("parallax input bound")
    cases = []
    for row in d["cases"]:
        _fields(row, {"identity", "cutoff", "resolves"})
        cases.append(CourtCase(
            _text(row["identity"]), _stamp(row["cutoff"]), _stamp(row["resolves"]),
        ))
    lenses = []
    for row in d["lenses"]:
        _fields(row, {"agent", "method"})
        lenses.append(Lens(_text(row["agent"]), _text(row["method"])))
    forecasts = []
    for row in d["forecasts"]:
        _fields(row, {"agent", "case", "probability", "issued"})
        forecasts.append(Forecast(
            _text(row["agent"]), _text(row["case"]),
            _number(row["probability"], 0, 1), _stamp(row["issued"]),
        ))
    outcomes = []
    for row in d["outcomes"]:
        _fields(row, {"case", "value", "available"})
        if type(row["value"]) is not int:
            raise ValueError("parallax outcome type")
        outcomes.append(Outcome(_text(row["case"]), row["value"], _stamp(row["available"])))
    return evaluate_parallax(
        tuple(cases), tuple(lenses), tuple(forecasts), tuple(outcomes),
        reference=_text(d["reference"]), threshold=_number(d["disagreement_threshold"], 0, 1),
        alpha=_number(d["alpha"], 0.000001, 0.05), as_of=as_of,
    )
