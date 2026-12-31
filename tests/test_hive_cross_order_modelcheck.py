from __future__ import annotations

import hashlib
import unittest
from dataclasses import replace
from typing import cast
from unittest.mock import patch

from scorpion import hive_cross_order_modelcheck as model
from scorpion.hive_fastlane_bundle import canonical
from scorpion.hive_paper_audit import Audit, Event, Intent, Observation, audit


class CrossOrderTests(unittest.TestCase):
    def test_shuffles_preserve_each_order(self) -> None:
        streams = tuple(model.interleavings(("A", "F1"), ("A", "C", "X")))
        self.assertEqual(len(streams), 10)
        for stream in streams:
            self.assertEqual(len({x.event_id for x in stream}), 5)
            self.assertEqual(tuple(x.sequence for x in stream), tuple(range(1, 6)))
            self.assertEqual([x.action.value for x in stream if x.order_id == "alpha"],
                             ["ACCEPT", "FILL"])
            self.assertEqual([x.action.value for x in stream if x.order_id == "beta"],
                             ["ACCEPT", "CANCEL_REQUEST", "CANCEL_CONFIRMED"])

    def test_exhaustive_report_matches_pinned_domain(self) -> None:
        report = model.run()
        self.assertEqual(report["total"], 31864)
        self.assertEqual(report["failed"], 0)
        self.assertEqual(report["variant_counts"], {
            "base": 6130, "cross_order_collision": 6126, "exact_retry": 6126,
            "missing_snapshot": 3676, "reverse_rosters": 6130, "wrong_snapshot": 3676,
        })
        self.assertEqual(report["transcript_sha256"],
                         "ff81e6bce7836e26fbf689f43037b9b0c92f35e49f28de7e522ea448d1b1056c")

    def test_mutations_and_replay(self) -> None:
        selected = tuple(next(c for c in model.cases() if c.variant == variant)
                         for variant in ("cross_order_collision", "wrong_snapshot", "exact_retry"))

        def mutant(
            intents: tuple[Intent, ...], events: tuple[Event, ...],
            snapshot: tuple[Observation, ...],
        ) -> Audit:
            actual = audit(intents, events, snapshot)
            if actual.reason in ("CONFLICTING_EVENT_ID", "SNAPSHOT_STATE_MISMATCH"):
                return replace(actual, reason="MATCHED", disposition="MATCHED_SYNTHETIC")
            return replace(actual, duplicates=0)

        with patch.object(model, "cases", return_value=iter(selected)):
            report = model.run(mutant)
        self.assertEqual(report["failed"], 3)
        for witness in cast(list[dict[str, object]], report["failure_witnesses"]):
            self.assertEqual(model.replay_witness(witness)["result"], "NO_LONGER_REPRODUCES")
            self.assertEqual(model.replay_witness(witness, mutant)["result"], "REPRODUCED_FAILURE")

    def test_rehashed_fake_case_rejected(self) -> None:
        case = next(model.cases())
        witness = model.row(case, audit(case.intents, case.events, case.snapshot))
        witness["passed"] = False
        raw = cast(dict[str, object], witness["case"])
        raw["reason"] = "MATCHED"
        witness["witness_id"] = hashlib.sha256(canonical(raw)).hexdigest()
        with self.assertRaisesRegex(ValueError, "not in frozen model domain"):
            model.replay_witness(witness)

    def test_wrong_witness_pin_rejected(self) -> None:
        case = next(model.cases())
        witness = model.row(case, audit(case.intents, case.events, case.snapshot))
        witness.update(passed=False, witness_id="0" * 64)
        with self.assertRaisesRegex(ValueError, "digest differs"):
            model.replay_witness(witness)


if __name__ == "__main__":
    unittest.main()
