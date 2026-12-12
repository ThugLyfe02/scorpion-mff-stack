from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from scorpion.paper_qualification import (
    PairedSession,
    PaperQualificationError,
    _economic_contrasts,
)


def test_economic_contrast_missing_and_unmatched_not_zero():
    days = tuple(date(2026, 11, 2)+timedelta(days=i) for i in range(3))
    study = SimpleNamespace(sessions=days, economic_margin_bps=5, alpha_units=50_000_000)
    policy = SimpleNamespace(clip_bps=100, minimum_sessions=2)
    a = tuple((day, (10.0, 10.0), "a") for day in days)
    b = ((days[0], (20.0, 20.0), "b"), (days[1], (-100.0, 100.0), "missing"),
         (days[2], (20.0, 20.0), "b"))
    matched = tuple(PairedSession(day, status, 1, 0, None, None, None, ())
                    for day, status in zip(days, ("COVERED_COMPLETE", "COVERED_COMPLETE",
                                                  "UNKNOWN"), strict=True))
    result = _economic_contrasts(study, policy, a, b, matched)
    assert tuple(row[1] for row in result.sessions) == ((10, 10), (-110, 90), (-200, 200))
    assert result.complete_sessions == 1
    assert "economic_complete_matched_horizon_required" in result.blockers
    assert "economic_noninferiority_unestablished" in result.blockers
    with pytest.raises(PaperQualificationError, match="calendar"):
        _economic_contrasts(study, policy, a[::-1], b, matched)


def test_empty_opportunities_do_not_qualify_economics():
    days = (date(2026, 11, 2),)
    study = SimpleNamespace(sessions=days, economic_margin_bps=100, alpha_units=50_000_000)
    policy = SimpleNamespace(clip_bps=100, minimum_sessions=1)
    rows = ((days[0], (0.0, 0.0), "fixture"),)
    matched = (PairedSession(days[0], "COVERED_EMPTY", 0, 0, 0, 0, 0, ()),)
    result = _economic_contrasts(study, policy, rows, rows, matched)
    assert "economic_nonempty_opportunity_roster_required" in result.blockers
