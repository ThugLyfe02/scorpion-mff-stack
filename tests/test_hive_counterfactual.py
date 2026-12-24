from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from unittest import TestCase

from scorpion.hive_counterfactual import (
    DelayResult,
    MarkStudy,
    Quote,
    causal_quote,
    delay_grid,
    paired_delta,
)

NOW = datetime(2026, 12, 23, 16, tzinfo=UTC)


def quote(at: int, seen: int, bid: str, ask: str, size: int = 5) -> Quote:
    return Quote(
        "synthetic", NOW + timedelta(seconds=at), NOW + timedelta(seconds=seen),
        D(bid), D(ask), size, size,
    )


class TestCounterfactual(TestCase):
    def test_late_data_and_conflicts(self) -> None:
        earlier = quote(0, 0, "1", "1.1")
        delayed = quote(1, 5, "2", "2.1")
        self.assertEqual(causal_quote(
            (delayed, earlier), "synthetic", NOW + timedelta(seconds=2), timedelta(seconds=3)
        ), earlier)
        conflict = quote(0, 0, "1.05", "1.15")
        self.assertIsNone(causal_quote(
            (earlier, conflict), "synthetic", NOW, timedelta(seconds=3)
        ))

    def test_fee_size_and_delay(self) -> None:
        study = MarkStudy("synthetic", "m1", NOW, NOW + timedelta(seconds=10), 100, 1, D("2"))
        quotes = (
            quote(0, 0, "1", "1.1"), quote(4, 4, "1.2", "1.3"),
            quote(8, 8, "1.5", "1.6", 0), quote(10, 10, "1.7", "1.8"),
        )
        result = delay_grid(study, quotes, (0, 4, 7, 8, 10), timedelta(seconds=2))
        self.assertEqual([r.net_mark for r in result], [D("58"), D("38"), None, None, None])
        self.assertEqual([r.status for r in result][2:], [
            "MISSING_QUOTE", "INSUFFICIENT_SIZE", "INAPPLICABLE",
        ])

    def test_fixed_roster_and_unknown_pairs(self) -> None:
        a = (DelayResult("a", 0, D("5"), "QUOTE_MARK_ONLY"),
             DelayResult("b", 0, D("2"), "QUOTE_MARK_ONLY"))
        b = (DelayResult("a", 5, D("7"), "QUOTE_MARK_ONLY"),
             DelayResult("b", 5, None, "MISSING_QUOTE"))
        result = paired_delta(a, b)
        self.assertEqual((result.matched, result.unknown, result.mean_delta), (1, 1, None))
        with self.assertRaises(ValueError):
            paired_delta(a, b[:1])
        c = (b[0], DelayResult("b", 5, D("0"), "QUOTE_MARK_ONLY"))
        self.assertEqual(paired_delta(a, c).mean_delta, D("0"))
