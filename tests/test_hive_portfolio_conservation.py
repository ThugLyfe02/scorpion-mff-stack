import unittest
from dataclasses import replace

from scorpion.hive_portfolio_conservation import Event, Order, Snapshot, audit, synthetic_review


class PortfolioConservationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.initial = Snapshot(1000, (("X", 4),), 0, ())
        self.order = Order("B", "X", "BUY", 2, 100, 5)
        self.events = (
            Event(1, "E1", "B", "RESERVE"),
            Event(2, "E2", "B", "FILL", 1, 95, 3),
            Event(3, "E3", "B", "CANCEL"),
        )
        self.observed = (
            Snapshot(1000, (("X", 4),), 210, ()),
            Snapshot(902, (("X", 5),), 105, ()),
            Snapshot(902, (("X", 5),), 0, ()),
        )

    def test_partial_fill_then_cancel(self) -> None:
        self.assertEqual(audit(self.initial, (self.order,), self.events, self.observed),
                         {"matched": True, "reason": "MATCHED", "prefix": 3})

    def test_duplicate_event_and_sequence(self) -> None:
        for second in (replace(self.events[1], event_id="E1"), replace(self.events[1], sequence=3)):
            self.assertEqual(audit(self.initial, (self.order,), (self.events[0], second),
                                   self.observed[:2])["reason"], "EVENT_IDENTITY")

    def test_missing_and_invalid_event(self) -> None:
        self.assertEqual(audit(self.initial, (self.order,), self.events, self.observed[:2])["reason"],
                         "SCOPE_OR_COVERAGE")
        self.assertEqual(audit(self.initial, (self.order,), self.events[:2],
                               self.observed[:2])["reason"],
                         "INCOMPLETE_TERMINAL_COVERAGE")
        for bad in (replace(self.events[1], price=101), replace(self.events[1], quantity=3),
                    replace(self.events[1], fee=6)):
            self.assertEqual(audit(self.initial, (self.order,), (self.events[0], bad),
                                   self.observed[:2])["reason"], "FILL_OUTSIDE_DECLARATION")

    def test_concurrent_reservation_oversubscription(self) -> None:
        second = replace(self.order, order_id="C", quantity=8)
        self.assertEqual(audit(self.initial, (self.order, second),
                               (self.events[0], Event(2, "E2", "C", "RESERVE")),
                               self.observed[:2])["reason"], "INSUFFICIENT_RESOURCES")
        sell = Order("S", "X", "SELL", 3, 100, 0)
        another = replace(sell, order_id="T", quantity=2)
        self.assertEqual(audit(self.initial, (sell, another),
                              (Event(1, "E1", "S", "RESERVE"), Event(2, "E2", "T", "RESERVE")),
                              (Snapshot(1000, (("X", 4),), 0, (("X", 3),)),
                               self.observed[0]))["reason"],
                         "INSUFFICIENT_RESOURCES")

    def test_duplicate_order_and_cancelled_order(self) -> None:
        self.assertEqual(audit(self.initial, (self.order, self.order), self.events,
                               self.observed)["reason"], "DUPLICATE_ORDER")
        self.assertEqual(audit(self.initial, (self.order,),
                               self.events + (Event(4, "E4", "B", "FILL", 1, 100),),
                               self.observed + (self.observed[-1],))["reason"], "NOT_ACTIVE")

    def test_duplicate_reserve_unknown_order_and_initial_reservation(self) -> None:
        for event, reason in (
            (Event(2, "E2", "B", "RESERVE"), "DOUBLE_RESERVE"),
            (Event(2, "E2", "U", "RESERVE"), "UNKNOWN_ORDER"),
        ):
            self.assertEqual(audit(self.initial, (self.order,), (self.events[0], event),
                                   self.observed[:2])["reason"], reason)
        self.assertEqual(audit(replace(self.initial, reserved_cash=1), (self.order,),
                               self.events, self.observed)["reason"], "SCOPE_OR_COVERAGE")

    def test_spurious_declaration_and_bad_types(self) -> None:
        self.assertEqual(audit(self.initial, (self.order, replace(self.order, order_id="C")),
                               self.events, self.observed)["reason"], "INCOMPLETE_TERMINAL_COVERAGE")
        for entries in ((("X", 1), ("X", 2)), (("X", 0),), (("X", True),)):
            with self.assertRaises(ValueError):
                Snapshot(1, entries, 0, ())
        with self.assertRaises(ValueError):
            replace(self.events[1], price=True)
        with self.assertRaises(ValueError):
            replace(self.order, fee_per_unit_cap=-1)

    def test_synthetic_oracle_and_mutations(self) -> None:
        report = synthetic_review()
        self.assertEqual(report["valid_interleavings"], 10)
        self.assertEqual(report["snapshot_mutations"], 200)
        self.assertEqual(report["failed"], 0)
        self.assertEqual(report, synthetic_review())
        self.assertIs(report["authorizes_orders"], False)


if __name__ == "__main__":
    unittest.main()
