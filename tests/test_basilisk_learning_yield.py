from fractions import Fraction

import pytest

from scorpion.basilisk_learning_yield import Trial, Yield, compare


def test_matched_yield() -> None:
    rows = (
        Trial("a", "volatility", 10, 4, True, False),
        Trial("b", "volatility", 10, 6, False, True),
        Trial("c", "execution", 8, 2, True, True),
    )
    expected = (
        Yield("execution", 1, Fraction(1, 8), Fraction(1, 2), 0, 6, 0),
        Yield("volatility", 2, Fraction(1, 20), Fraction(1, 10), 0, 10, 1),
    )
    assert compare(rows) == expected
    assert compare(tuple(reversed(rows))) == expected


def test_duplicate_and_invalid_cost() -> None:
    row = Trial("a", "domain", 1, 1, True, True)
    with pytest.raises(ValueError):
        compare((row, row))
    with pytest.raises(ValueError):
        compare((Trial("b", "domain", 0, 1, True, True),))
