from datetime import UTC, date, datetime

from hypothesis import given, settings
from hypothesis import strategies as st

from scorpion.aegis_arena import Arm, Plan, TapeRow, evaluate
from scorpion.provenance import canonical_json


@given(st.lists(st.one_of(st.none(), st.floats(min_value=-1, max_value=1,
                                              allow_nan=False, allow_infinity=False)),
                min_size=3, max_size=3))
@settings(max_examples=40, deadline=None)
def test_shared_full_report_byte_equivalence(values):
    days = (date(2026, 11, 23), date(2026, 11, 24), date(2026, 11, 25))
    arms = tuple(Arm(k, k, 1, 7, 0, None) for k in
                 ("REFERENCE", "CASH", "HOLD", "MOMENTUM", "REVERSION", "RANDOM"))
    arms += (Arm("longer", "MOMENTUM", 2, 1, 0, None),)
    plan = Plan("a"*64, datetime(2026, 11, 1, tzinfo=UTC), "b"*40, days, arms,
                0.05, 1000, 2, (1, 3), 20, 3, 0, 20)
    tape = {day: TapeRow(day, value, value, value/2, 5, 0.5, "UP")
            for day, value in zip(days, values, strict=True) if value is not None}
    now = datetime(2026, 11, 26, tzinfo=UTC)
    old = evaluate(plan, tape, "c"*64, now)
    new = evaluate(plan, tape, "c"*64, now, shared=True)
    assert canonical_json(old) == canonical_json(new)
    assert canonical_json(old) == canonical_json(evaluate(plan, tape, "c"*64, now, adaptive=True))
