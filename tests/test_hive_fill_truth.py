from __future__ import annotations

import unittest
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from scorpion.hive_fastlane_bundle import canonical, digest
from scorpion.hive_fill_truth import (
    Fill,
    Intent,
    Observation,
    Plan,
    Terminal,
    assess,
    load_observation,
    load_plan,
    synthetic_review,
)

# Realistic nanosecond epoch; catches accidental use of monetary bounds for time.
T = 1_800_000_000_000_000_000
ACCOUNT = "a" * 64


class FillTruthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = Plan(ACCOUNT, "DECLARED_PAPER", T, T + 100, 20, (
            Intent("A", "XYZ", "EQUITY", "BUY", 2, 100, 110, T + 1, T + 90),
        ))
        self.fill = Fill("f", "A", "XYZ", "BUY", 1, 105, T + 20)
        self.end = Terminal("A", "CANCELLED", 1, T + 30)
        self.native = Observation(ACCOUNT, "NATIVE", T + 101, (self.fill,), (self.end,))
        self.independent = replace(self.native, source="INDEPENDENT")

    def assess(self, native: Observation | None = None,
               independent: Observation | None = None) -> dict[str, object]:
        first = native or self.native
        second = independent or self.independent
        return assess(self.plan, self.plan.pin, first, digest(asdict(first)),
                      second, digest(asdict(second)))

    def both(self, fill: Fill, end: Terminal | None = None) -> dict[str, object]:
        a = replace(self.native, fills=(fill,), terminal=(end or self.end,))
        return self.assess(a, replace(a, source="INDEPENDENT"))

    def test_exact_partial_and_provenance(self) -> None:
        result = self.assess()
        self.assertEqual(result["disposition"], "MATCHED_DECLARED_FILLS")
        self.assertEqual(result["matched_fills"], 1)
        self.assertEqual(result["native_sha256"], digest(asdict(self.native)))
        self.assertIs(result["source_authenticity_verified"], False)
        self.assertIs(result["authorizes_training"], False)

    def test_invalid_pin_or_declared_source(self) -> None:
        result = assess(self.plan, "0" * 64, self.native, digest(asdict(self.native)),
                        self.independent, digest(asdict(self.independent)))
        self.assertEqual(result["disposition"], "PIN_MISMATCH")
        self.assertEqual(self.assess(independent=self.native)["disposition"],
                         "DECLARED_SOURCE_OR_ACCOUNT_MISMATCH")
        self.assertEqual(self.assess(independent=replace(self.independent,
                                                        account_pin="b" * 64))["disposition"],
                         "DECLARED_SOURCE_OR_ACCOUNT_MISMATCH")

    def test_disagreement_duplicate_and_missing(self) -> None:
        for modified, reason in (
            (replace(self.independent, fills=()), "OBSERVERS_DISAGREE"),
            (replace(self.independent, fills=(self.fill, self.fill)), "DUPLICATE_FILL"),
            (replace(self.independent, terminal=()), "TERMINAL_ROSTER_MISMATCH"),
            (replace(self.independent, terminal=(self.end, self.end)), "DUPLICATE_TERMINAL"),
            (replace(self.independent, observed_ns=T + 121), "OBSERVATION_WINDOW"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(self.assess(independent=modified)["disposition"], reason)

    def test_agreeing_but_invalid_fills(self) -> None:
        for modified, reason in (
            (replace(self.fill, order_id="U"), "UNKNOWN_FILL"),
            (replace(self.fill, instrument="WRONG"), "INSTRUMENT_OR_SIDE_MISMATCH"),
            (replace(self.fill, side="SELL"), "INSTRUMENT_OR_SIDE_MISMATCH"),
            (replace(self.fill, price=111), "LIMIT_VIOLATION"),
            (replace(self.fill, event_ns=T), "FILL_OUTSIDE_WINDOW"),
            (replace(self.fill, event_ns=T + 31), "FILL_OUTSIDE_WINDOW"),
            (replace(self.fill, quantity=3), "QUANTITY_OR_STATUS_MISMATCH"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(self.both(modified)["disposition"], reason)

    def test_terminal_status_and_timing(self) -> None:
        for end, reason in (
            (replace(self.end, status="REJECTED"), "QUANTITY_OR_STATUS_MISMATCH"),
            (replace(self.end, status="FILLED"), "QUANTITY_OR_STATUS_MISMATCH"),
            (replace(self.end, filled=0), "QUANTITY_OR_STATUS_MISMATCH"),
            (replace(self.end, terminal_ns=T + 101), "TERMINAL_OUTSIDE_WINDOW"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(self.both(self.fill, end)["disposition"], reason)

    def test_zero_fill_not_qualified(self) -> None:
        native = replace(self.native, fills=(),
                         terminal=(replace(self.end, filled=0),))
        result = self.assess(native, replace(native, source="INDEPENDENT"))
        self.assertEqual(result["disposition"], "NO_FILL_EVIDENCE")
        self.assertEqual(result["matched_fills"], 0)
        self.assertIs(result["authorizes_orders"], False)

    def test_file_roundtrip_and_unknown_fields(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.json"
            path.write_bytes(canonical(asdict(self.plan)))
            self.assertEqual(load_plan(path), self.plan)
            path.write_bytes(canonical(asdict(self.native)))
            self.assertEqual(load_observation(path), self.native)
            path.write_bytes(canonical({**asdict(self.native), "unexpected": True}))
            with self.assertRaises(TypeError):
                load_observation(path)

    def test_invalid_numeric_types_and_duplicate_roster(self) -> None:
        with self.assertRaises(ValueError):
            replace(self.fill, price=True)
        with self.assertRaises(ValueError):
            replace(self.plan, intents=self.plan.intents * 2)
        with self.assertRaises(ValueError):
            replace(self.plan, close_ns=2**63)

    def test_synthetic_arithmetic_oracle(self) -> None:
        r = synthetic_review()
        self.assertEqual(r["failed"], 0)
        self.assertEqual(r["valid_permutations"], 12)
        self.assertEqual(r["mutations_rejected"], 5)
        self.assertEqual(r, synthetic_review())


if __name__ == "__main__":
    unittest.main()
