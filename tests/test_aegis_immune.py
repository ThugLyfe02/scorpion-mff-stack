from datetime import UTC, date, datetime

import pytest

from scorpion.aegis_arena import Arm, Plan, TapeRow, evaluate
from scorpion.aegis_immune import _autopsy


def test_autopsy_separates_benchmark_from_relative_and_cost():
    days = (date(2026, 11, 23), date(2026, 11, 24))
    arms = (Arm("ref", "REFERENCE", 1, 1, 0, None),
            Arm("cash", "CASH", 1, 1, 0, None))
    plan = Plan("a"*64, datetime(2026, 11, 1, tzinfo=UTC), "b"*40, days, arms,
                0.05, 1000, 2, (1, 3), 20, 3, 0, 20)
    tape = {day: TapeRow(day, 0.01, 0.02, 0.02, 5, 1, "UP") for day in days}
    as_of = datetime(2026, 11, 25, tzinfo=UTC)
    report = evaluate(plan, tape, "c"*64, as_of)
    result = _autopsy(report.results[0], report.results[1], 0.01)
    assert result.net_bps == 193 and result.benchmark_component_bps == 200
    assert result.relative_component_bps == 0 and result.friction_bps == 7
    assert result.residual_bps == pytest.approx(0)
    assert "POSITIVE_NET_NOT_SUPPORTED_WITHOUT_BENCHMARK_COMPONENT" in result.findings
    del tape[days[1]]
    missing = evaluate(plan, tape, "d"*64, as_of)
    assert _autopsy(missing.results[0], missing.results[1], 0.01).net_bps is None
