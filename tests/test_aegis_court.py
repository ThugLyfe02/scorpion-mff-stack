from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from scorpion.aegis_court import CourtCase, Forecast, Outcome, evaluate_court


def test_court_keeps_missing_and_rejects_late_forecasts():
    t = datetime(2026, 11, 24, tzinfo=UTC)
    cases = (CourtCase("a"*64, t, t+timedelta(hours=1)),
             CourtCase("b"*64, t, t+timedelta(hours=2)))
    predictions = (Forecast("advanced", "a"*64, 0.95, t),
                   Forecast("null", "a"*64, 0.5, t),
                   Forecast("null", "b"*64, 0.5, t))
    outcomes = (Outcome("a"*64, 0, t+timedelta(hours=1)),
                Outcome("b"*64, 1, t+timedelta(hours=2)))
    now = t+timedelta(days=1)
    report = evaluate_court(cases, ("advanced", "null"), predictions, outcomes,
                            reference="null", alpha=0.05, as_of=now)
    score = report.scores[0]
    assert score.confident_errors == 1 and score.missing_cases == 1
    assert score.brier_mean_upper-score.brier_mean_lower == pytest.approx(0.5)
    assert score.status == "INCOMPLETE" and not report.authorizes_promotion
    with pytest.raises(ValueError, match="forecast integrity"):
        evaluate_court(cases, ("advanced", "null"),
                       (replace(predictions[0], issued=now),), outcomes,
                       reference="null", alpha=0.05, as_of=now)


def test_overlapping_cases_never_manufacture_sequential_support():
    start = datetime(2026, 11, 1, tzinfo=UTC)
    for overlap in (True, False):
        cases = tuple(CourtCase(
            f"{i:064x}", start if overlap else start+timedelta(hours=2*i),
            start+timedelta(hours=1 if overlap else 2*i+1),
        ) for i in range(100))
        forecasts = tuple(Forecast(a, c.identity, p, c.cutoff)
                          for c in cases for a, p in (("ref", 0.0), ("candidate", 1.0)))
        outcomes = tuple(Outcome(c.identity, 1, c.resolves) for c in cases)
        report = evaluate_court(cases, ("ref", "candidate"), forecasts, outcomes,
                                reference="ref", alpha=0.05, as_of=start+timedelta(days=10))
        assert report.sequential_chronology_supported is not overlap
        score = report.scores[0]
        if overlap:
            assert (score.paired_gain_lower, score.paired_gain_upper) == (-1.0, 1.0)
        else:
            assert score.paired_gain_lower > 0


def test_missing_reference_prevents_complete_comparison():
    t = datetime(2026, 11, 1, tzinfo=UTC)
    c = CourtCase("a"*64, t, t+timedelta(hours=1))
    report = evaluate_court(
        (c,), ("candidate", "ref"), (Forecast("candidate", c.identity, 1, t),),
        (Outcome(c.identity, 1, c.resolves),), reference="ref", alpha=0.05,
        as_of=c.resolves,
    )
    assert report.scores[0].status == "INCOMPLETE"
