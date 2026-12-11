from fractions import Fraction

import pytest

from scorpion.basilisk_calibration import Forecast, score_forecasts


def test_paired_scoring() -> None:
    rows = (
        Forecast("a", 8000, 5000, True),
        Forecast("b", 2000, 5000, False),
        Forecast("c", 9000, 5000, None),
    )
    report = score_forecasts(rows)
    assert report.resolved == 2
    assert report.unresolved == 1
    assert report.candidate_brier == Fraction(1, 25)
    assert report.reference_brier == Fraction(1, 4)
    assert report.paired_improvement == Fraction(21, 100)
    assert score_forecasts(tuple(reversed(rows))) == report


def test_unresolved() -> None:
    report = score_forecasts((Forecast("a", 5000, 5000, None),))
    assert report.candidate_brier is None
    assert report.paired_improvement is None


@pytest.mark.parametrize("probability", [-1, 10001])
def test_invalid_probability(probability: int) -> None:
    with pytest.raises(ValueError):
        score_forecasts((Forecast("a", probability, 5000, True),))


def test_duplicate_forecast() -> None:
    row = Forecast("a", 5000, 5000, True)
    with pytest.raises(ValueError):
        score_forecasts((row, row))
