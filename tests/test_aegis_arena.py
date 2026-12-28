from datetime import UTC, date, datetime

from scorpion.aegis_arena import Arm, Plan, TapeRow, evaluate


def test_aegis_arena_keeps_missing_and_all_attempts():
    days = (date(2026, 11, 23), date(2026, 11, 24))
    arms = tuple(Arm(k, k, 1, 1, 0, None) for k in
                 ("REFERENCE", "CASH", "HOLD", "MOMENTUM", "REVERSION", "RANDOM"))
    plan = Plan("a"*64, datetime(2026, 11, 1, tzinfo=UTC), "b"*40, days, arms,
                0.05, 1000, 2, (1, 3), 20, 3, 0, 20)
    tape = {days[0]: TapeRow(days[0], 0.01, 0.02, 0.01, 5, 1, "UP")}
    report = evaluate(plan, tape, "c"*64, datetime(2026, 11, 25, tzinfo=UTC))
    assert report.attempted_arms == 6 and report.elapsed_sessions == 2
    assert all(r.net_mean_bps is None and "MISSING_SESSION" in r.blockers
               for r in report.results)
    assert report.results[0].rows[0].net_bps == 193
    assert report.results[0].rows[0].relative_bps == 100
    assert not report.authorizes_orders and not report.authorizes_promotion
    assert report == evaluate(plan, tape, "c"*64, datetime(2026, 11, 25, tzinfo=UTC))
