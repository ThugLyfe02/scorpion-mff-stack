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
