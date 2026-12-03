"""Calibration Court: fixed-roster paired forecast accountability.

Missing forecasts are not silently removed; bounded scores remain intervals.
No claim of dishonesty, independence, economic edge or operational authority.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .aegis_arena import _number, _pin
from .aegis_science import _aware, _digest
from .confidence_sequence import anytime_bounded_mean_confidence_sequence
from .execution_meta_labels import _fields, _stamp, _text
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class CourtCase:
    identity: str
    cutoff: datetime
    resolves: datetime

    def __post_init__(self) -> None:
        _digest(self.identity)
        if not _aware(self.cutoff) or not _aware(self.resolves) or self.cutoff >= self.resolves:
            raise ValueError("court case chronology")


@dataclass(frozen=True, slots=True)
class Forecast:
    agent: str
    case: str
    probability: float
    issued: datetime


@dataclass(frozen=True, slots=True)
class Outcome:
    case: str
    value: int
    available: datetime


@dataclass(frozen=True, slots=True)
class Score:
    agent: str
    resolved_cases: int
    scored_cases: int
    missing_cases: int
    brier_mean_lower: float
    brier_mean_upper: float
    paired_gain_lower: float
    paired_gain_upper: float
    confident_errors: int
    status: str


@dataclass(frozen=True, slots=True)
class CourtReport:
    roster_sha256: str
    evidence_sha256: str
    scores: tuple[Score, ...]
    as_of: datetime
    report_sha256: str
    authority: str = "RESEARCH_REVIEW_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False
    verifies_blind_holdout: bool = False
    sequential_chronology_supported: bool = False


def evaluate_court(
    cases: tuple[CourtCase, ...], agents: tuple[str, ...], forecasts: tuple[Forecast, ...],
    outcomes: tuple[Outcome, ...], *, reference: str, alpha: float, as_of: datetime,
) -> CourtReport:
    if not _aware(as_of) or not 0 < alpha <= 0.05:
        raise ValueError("court evaluation scope")
    if not 1 <= len(cases) <= 4096 or not 2 <= len(agents) <= 128:
        raise ValueError("court roster bounds")
    if len(set(agents)) != len(agents) or reference not in agents:
        raise ValueError("court agent roster")
    by_case = {c.identity: c for c in cases}
    if len(by_case) != len(cases):
        raise ValueError("court duplicate case")
    if len(forecasts) > len(cases)*len(agents) or len(outcomes) > len(cases):
        raise ValueError("court evidence bounds")
    preds: dict[tuple[str, str], float] = {}
    for f in forecasts:
        key = (f.agent, f.case)
        if (f.agent not in agents or f.case not in by_case or key in preds
                or not _aware(f.issued) or f.issued > as_of
                or f.issued > by_case[f.case].cutoff
                or not math.isfinite(f.probability) or not 0 <= f.probability <= 1):
            raise ValueError("court forecast integrity")
        preds[key] = f.probability
    truth: dict[str, int] = {}
    for o in outcomes:
        if (o.case not in by_case or o.case in truth or type(o.value) is not int
                or o.value not in (0, 1) or not _aware(o.available)
                or not by_case[o.case].resolves <= o.available <= as_of):
            raise ValueError("court outcome integrity")
        truth[o.case] = o.value
    elapsed = tuple(sorted((c for c in cases if c.resolves <= as_of),
                           key=lambda c: (c.resolves, c.identity)))
    # Conservative filtration: each earlier outcome must be available before the
    # next case cutoff. Overlap cannot create artificial effective sample size.
    available = {o.case: o.available for o in outcomes}
    sequential = bool(elapsed) and all(
        a.identity in available and available[a.identity] <= b.cutoff
        for a, b in zip(elapsed[:-1], elapsed[1:], strict=True)
    )
    scores = []
    for agent in sorted(agents):
        intervals = []
        gains = []
        scored = errors = 0
        for c in elapsed:
            p = preds.get((agent, c.identity))
            b = preds.get((reference, c.identity))
            y = truth.get(c.identity)
            if p is None or y is None:
                intervals.append((0.0, 1.0))
            else:
                loss = (p-y)**2
                intervals.append((loss, loss))
                scored += 1
                errors += int((p >= 0.9 and y == 0) or (p <= 0.1 and y == 1))
            if p is None or b is None or y is None:
                gains.append((-1.0, 1.0))
            else:
                gain = (b-y)**2-(p-y)**2
                gains.append((gain, gain))
        bound = anytime_bounded_mean_confidence_sequence(
            gains, lower=-1.0, upper=1.0, alpha=alpha/len(agents),
        )
        n = len(elapsed)
        lo = math.fsum(v[0] for v in intervals)/n if n else 0.0
        hi = math.fsum(v[1] for v in intervals)/n if n else 1.0
        status = "REVIEW_REQUIRED"
        if scored != n or not n or any((reference, c.identity) not in preds for c in elapsed):
            status = "INCOMPLETE"
        scores.append(Score(agent, len(truth), scored, n-scored, lo, hi,
                            bound.lower_bound if sequential else -1.0,
                            bound.upper_bound if sequential else 1.0, errors, status))
    roster = stable_hash((tuple(sorted(cases, key=lambda c: c.identity)),
                          tuple(sorted(agents)), reference, alpha))
    evidence = stable_hash((tuple(sorted(forecasts, key=lambda f: (f.agent, f.case))),
                            tuple(sorted(outcomes, key=lambda o: o.case))))
    material = (roster, evidence, tuple(scores), as_of)
    return CourtReport(*material, stable_hash(("calibration-court-v2", material, sequential)),
                       sequential_chronology_supported=sequential)


def load_court(path: Path, pin: str, *, as_of: datetime) -> CourtReport:
    d = _pin(path, pin, 16 << 20)
    _fields(d, {"schema", "authority", "cases", "agents", "forecasts", "outcomes",
                "reference", "alpha"})
    if d["schema"] != "scorpion.calibration-court.v1" or d["authority"] != "RESEARCH_ONLY":
        raise ValueError("court authority")
    for name, maximum in (("cases", 4096), ("agents", 128), ("forecasts", 524288),
                          ("outcomes", 4096)):
        if not isinstance(d[name], list) or len(d[name]) > maximum:
            raise ValueError("court input bound")
    cases = []
    for v in d["cases"]:
        _fields(v, {"identity", "cutoff", "resolves"})
        cases.append(CourtCase(_text(v["identity"]), _stamp(v["cutoff"]), _stamp(v["resolves"])))
    forecasts = []
    for v in d["forecasts"]:
        _fields(v, {"agent", "case", "probability", "issued"})
        forecasts.append(Forecast(_text(v["agent"]), _text(v["case"]),
                                  _number(v["probability"], 0, 1), _stamp(v["issued"])))
    outcomes = []
    for v in d["outcomes"]:
        _fields(v, {"case", "value", "available"})
        if type(v["value"]) is not int:
            raise ValueError("court outcome type")
        outcomes.append(Outcome(_text(v["case"]), v["value"], _stamp(v["available"])))
    return evaluate_court(tuple(cases), tuple(_text(v) for v in d["agents"]),
                          tuple(forecasts), tuple(outcomes), reference=_text(d["reference"]),
                          alpha=_number(d["alpha"], 0.000001, 0.05), as_of=as_of)
