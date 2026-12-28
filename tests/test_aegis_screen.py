from datetime import date, timedelta

import pytest

from scorpion.aegis_arena import TapeRow
from scorpion.aegis_screen import benchmark_screen, grid_arms, screen


def test_screen_exact_reference_and_abstention():
    result = benchmark_screen(240)
    assert result.reference_agreement
    assert result.slots == 24000
    assert len(result.screen.candidates) == 240
    assert not result.screen.authorizes_orders


def test_screen_batch_invariance_and_missing_evidence():
    tape = tuple(TapeRow(date(2025, 1, 1)+timedelta(days=i), 0.01, 0.01,
                         0, 2, 0, "UP") for i in range(20))
    arms = grid_arms(40)
    assert screen(arms, tape, batch_size=7) == screen(arms, tape, batch_size=40)
    missing = screen(arms, (*tape[:-1], None))
    assert missing.status == "ABSTAIN"
    assert all("MISSING_SESSION" in row.blockers for row in missing.candidates)
    with pytest.raises(ValueError, match="duplicate candidate"):
        screen((arms[0], arms[0]), tape)
