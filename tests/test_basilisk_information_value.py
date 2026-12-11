from fractions import Fraction

import pytest

from scorpion.basilisk_information_value import (
    Candidate,
    Scenario,
    pareto_frontier,
    perfect_information_bound,
)


def test_information_bound() -> None:
    report = perfect_information_bound(
        (Scenario(1, (10, 0)), Scenario(3, (0, 10))), 1,
    )
    assert report.baseline == Fraction(15, 2)
    assert report.perfect_information == 10
    assert report.gross_upper_bound == Fraction(5, 2)
    assert report.net_upper_bound == Fraction(3, 2)


def test_no_information_value() -> None:
    report = perfect_information_bound((Scenario(1, (-1, -3)),), 2)
    assert report.gross_upper_bound == 0
    assert report.net_upper_bound == -2


@pytest.mark.parametrize("rows", [
    (),
    (Scenario(0, (1,)),),
    (Scenario(1, ()),),
    (Scenario(1, (1,)), Scenario(1, (1, 2))),
])
def test_invalid_scenarios(rows: tuple[Scenario, ...]) -> None:
    with pytest.raises(ValueError):
        perfect_information_bound(rows, 0)


def test_frontier() -> None:
    rows = (
        Candidate("a", (2, 1)),
        Candidate("b", (1, 2)),
        Candidate("c", (1, 1)),
        Candidate("d", (2, 1)),
    )
    assert pareto_frontier(rows) == ("a", "b", "d")
    assert pareto_frontier(tuple(reversed(rows))) == ("a", "b", "d")


def test_invalid_frontier() -> None:
    with pytest.raises(ValueError):
        pareto_frontier((Candidate("a", (1,)), Candidate("a", (2,))))
