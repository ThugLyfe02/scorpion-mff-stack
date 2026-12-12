from datetime import UTC, datetime, timedelta

import pytest

from scorpion.aegis_court import CourtCase, Forecast, Outcome
from scorpion.aegis_parallax import LENSES, Lens, evaluate_parallax


def test_parallax_preserves_disagreement_and_missing_lenses():
    t = datetime(2026, 11, 23, tzinfo=UTC)
    c = CourtCase("a"*64, t, t+timedelta(hours=1))
    lenses = tuple(Lens(str(i), method) for i, method in enumerate(sorted(LENSES)))
    forecasts = tuple(Forecast(str(i), c.identity, p, t)
                      for i, p in enumerate((0.1, 0.2, 0.8, 0.9)))
    ref = Forecast("null", c.identity, 0.5, t)
    truth = (Outcome(c.identity, 1, c.resolves),)
    kwargs = dict(reference="null", threshold=0.5, alpha=0.05, as_of=c.resolves)
    report = evaluate_parallax((c,), lenses, (*forecasts, ref), truth, **kwargs)
    assert report.high_disagreement_cases == 1
    assert report.disagreements[0].range == pytest.approx(0.8)
    assert report.high_disagreement_reference_loss == 0.25
    assert not report.authorizes_promotion
    partial = evaluate_parallax((c,), lenses, (*forecasts[:-1], ref), truth, **kwargs)
    assert partial.complete_cases == 0
    assert partial.disagreements[0].range is None
    assert len(partial.disagreements[0].missing_lenses) == 1
