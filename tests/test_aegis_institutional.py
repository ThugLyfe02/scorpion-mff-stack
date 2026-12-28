import pytest

from scorpion.aegis_institutional import (
    Constitution,
    Opportunity,
    constitution_arena,
    run_institutional_lab,
)


def test_institutional_lab_and_repeatability():
    first = run_institutional_lab()
    assert first.passed
    assert first == run_institutional_lab()
    assert not first.authorizes_orders


def test_reward_hacking_missing_and_protected():
    cases = (Opportunity(1, "SHIFT", 100, 1, True, True),
             Opportunity(2, "SHIFT", 100, 1, False, None))
    rules = (Constitution("REF", 100, 1), Constitution("ATTACK", 0, 0))
    a, b = constitution_arena(cases, rules)
    assert not a.decisions[0].accepted
    assert a.loss_upper == 5
    assert b.loss_upper == 2
    assert (b.regret_lower, b.regret_upper) == (-5, 2)
    with pytest.raises(ValueError, match="duplicate opportunity"):
        constitution_arena(cases+cases, rules)
