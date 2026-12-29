import pytest

from scorpion.compound import calibration_observatory as obs
from scorpion.compound.ledger import IntegrityError
from scorpion.compound.predictive_model import Row


def test_fixed_buckets_missing_labels_and_full_denominator():
    rows = [Row(str(i), None, str(i % 3), 0.9, None, False, 1, None, None) for i in range(36)]
    rows += [
        Row("unknown", None, "0", 0.9, None, None, 1, None, None),
        Row("missing", None, "1", 0.9, None, True, 1, None, None),
    ]
    probs = {r.signal_id: 0.9 for r in rows[:-1]}
    result = obs.diagnostics(rows, probs)
    all_rows = next(r for r in result["strata"] if r["stratum"] == "ALL")
    assert all_rows["opportunities"] == 38 and all_rows["missing_receipt"] == 1
    assert all_rows["bins"][9]["status"] == "BOUNDED_OVERCONFIDENCE"
    assert all_rows["bins"][9]["label_unknown"] == 1
    lo, hi = all_rows["whole_cohort_session_balanced_brier_bounds"]
    assert 0 <= lo < hi <= 1
    assert ["ALL", 9, "BOUNDED_OVERCONFIDENCE"] in result["failure_classes"]
    assert result["receipts"] == 37


def test_duplicate_forecast_and_non_finite_rejected():
    row = Row("a", None, "d", 0.5, None, True, 1, None, None)
    with pytest.raises(IntegrityError, match="identity"):
        obs.diagnostics([row, row], {"a": 0.9})
    with pytest.raises(IntegrityError, match="probability"):
        obs.diagnostics([row], {"a": float("nan")})
    assert obs.diagnostics([row], {})["strata"][0]["whole_cohort_session_balanced_brier_bounds"] == [
        0,
        1,
    ]
