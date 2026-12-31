from __future__ import annotations

import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from typing import Any

import test_institutional_ensemble as fx
import test_institutional_research_allocation as fixtures

from scorpion import institutional_decay_atlas as decay
from scorpion import institutional_ensemble as ensemble
from scorpion import institutional_model_audit as audit
from scorpion.institutional_asset_journal import append, initialize, verify
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import stable_hash


class TestDecayAtlas(unittest.TestCase):
    def setUp(self) -> None:
        self.plans: dict[str, dict[str, Any]] = {}
        self.results: dict[str, dict[str, Any]] = {}
        self.parents = ["d"*64, "e"*64]
        self.clock = fixtures.T
        refs = [self.add(i) for i in (2, 3)]
        self.policy = {"schema": decay.POLICY, "authority": "RESEARCH_ONLY",
                       "claim_sha256": ensemble.validate(self.plans[refs[0]])[0],
                       "frozen_ns": self.clock, "reference_pins": refs,
                       "slot_ns": 10_000, "slot_count": 2, "minimum_groups_per_bucket": 5,
                       "maximum_gain_decline_ppm": 100_000, "max_reference_age_ns": 100_000}

    def add(self, index: int, *, probability: int = 900_000, missing: bool = False,
            baseline: int = 500_000, late: int = 0, disagreement: bool = False) -> str:
        plan, evidence, end = fx.fixture(index, self.clock, self.parents)
        for f in evidence["forecasts"]:
            if f["model"] in (fx.B, fx.C):
                f["probability_ppm"] = probability if not disagreement or f["model"] == fx.B else 0
            else:
                f["probability_ppm"] = baseline
        if missing:
            evidence["outcomes"].pop()
        pin = stable_hash(plan)
        self.plans[pin] = plan
        self.results[pin] = ensemble.resolve(plan, evidence, end+late)
        self.clock = end+late+100
        return pin

    def assess(self, as_of_ns: int | None = None) -> dict[str, Any]:
        return decay.assess(self.policy, self.plans, self.results, head=GENESIS,
                            as_of_ns=as_of_ns or self.policy["frozen_ns"]+20_000)

    def test_exact_half_gain_and_latched_alarm(self) -> None:
        self.clock += 1
        self.add(4, probability=500_000)
        self.clock = self.policy["frozen_ns"]+10_001
        self.add(5)
        result = self.assess()
        self.assertEqual(result["first_observed_half_gain_slot"], 1)
        self.assertTrue(result["half_gain_prefix_complete"])
        self.assertFalse(result["continuous_half_life_estimated"])
        self.assertEqual(result["status"], "DEGRADATION_REVIEW_REQUIRED")
        row = result["rows"][0]["attribution"]
        self.assertEqual(decay._frac(row["paired_gain_change"]), Fraction(-6, 25))
        self.assertEqual(decay._frac(row["mix_change"]), 0)
        self.assertEqual(decay._frac(row["within_bucket_change"]), Fraction(-6, 25))
        self.assertEqual(row["blind_spot_review_order"], ["ACCEPTED"])
        self.assertFalse(result["authorizes_orders"])

    def test_baseline_improvement_is_not_ensemble_deterioration(self) -> None:
        self.clock += 1
        self.add(4, baseline=900_000)
        row = self.assess()["rows"][0]["attribution"]
        self.assertEqual(decay._frac(row["baseline_brier_change"]), Fraction(-6, 25))
        self.assertEqual(decay._frac(row["ensemble_brier_change"]), 0)
        self.assertEqual(decay._frac(row["paired_gain_change"]), Fraction(-6, 25))
        self.assertFalse(row["causal_effect_verified"])

    def test_new_blind_spot_disagreement_no_fabricated_decomposition(self) -> None:
        self.clock += 1
        self.add(4, disagreement=True)
        row = self.assess()["rows"][0]
        self.assertIn("BLIND_SPOT_COMMON_SUPPORT_GAP", row["flags"])
        self.assertIsNone(row["attribution"]["mix_change"])
        self.assertIsNone(row["attribution"]["within_bucket_change"])
        self.assertEqual(row["attribution"]["buckets"][1]["status"], "SUPPORT_GAP")

    def test_missing_prefix_cannot_claim_continuous_half_life(self) -> None:
        self.clock = self.policy["frozen_ns"]+10_001
        self.add(5, probability=500_000)
        result = self.assess()
        self.assertEqual(result["first_observed_half_gain_slot"], 2)
        self.assertFalse(result["half_gain_prefix_complete"])
        self.assertIn("MISSING_OR_AMBIGUOUS_CAMPAIGN", result["rows"][0]["flags"])

    def test_late_result_never_repairs_closed_slot(self) -> None:
        self.clock += 1
        self.add(4, late=10_000)
        result = self.assess()
        self.assertEqual(result["rows"][0]["flags"], ["NOT_FINALIZED_BY_SLOT_END"])
        self.assertIsNone(result["rows"][0]["gain"])

    def test_unelapsed_slots_not_reported(self) -> None:
        self.clock += 1
        self.add(4)
        result = self.assess(self.policy["frozen_ns"]+9_999)
        self.assertEqual(result["slots_elapsed"], 0)
        self.assertEqual(result["status"], "INCOMPLETE_MONITOR")

    def test_incomplete_labels_cannot_produce_attribution(self) -> None:
        self.clock += 1
        self.add(4, missing=True)
        result = self.assess()
        self.assertIn("INCOMPLETE_LABELS_OR_GROUPS", result["rows"][0]["flags"])
        self.assertIsNone(result["rows"][0]["attribution"])

    def test_ambiguous_slot_never_selects_best(self) -> None:
        self.policy["slot_ns"] = 20_000
        self.clock += 1
        self.add(4, probability=500_000)
        self.add(5)
        result = self.assess()
        self.assertEqual(len(result["rows"][0]["campaign_pins"]), 2)
        self.assertIsNone(result["rows"][0]["gain"])

    def test_reference_selection_cannot_hide_latest_campaign(self) -> None:
        old = deepcopy(self.policy["reference_pins"])
        self.add(4)
        self.policy["frozen_ns"] = self.clock
        self.policy["reference_pins"] = old
        with self.assertRaisesRegex(ValueError, "latest consecutive"):
            self.assess(self.clock+20_000)

    def test_reference_staleness(self) -> None:
        self.policy["max_reference_age_ns"] = 1
        with self.assertRaisesRegex(ValueError, "stale"):
            self.assess()

    def test_cofailure_detected_without_inferred_independence(self) -> None:
        self.clock += 1
        self.add(4, probability=0)
        row = self.assess()["rows"][0]["cofailures"][0]
        self.assertEqual(row["shared_worse_groups"], 5)
        self.assertEqual(decay._frac(row["shared_failure_jaccard"]), 1)

    def test_group_weighted_mixed_bucket_reconciles(self) -> None:
        plan, evidence, end = fx.fixture(4, self.clock+1, self.parents)
        duplicate = deepcopy(plan["benchmark"]["cases"][0])
        duplicate.update(identity=fixtures.token(9999), feature_start_ns=end+20,
                         feature_known_ns=end+21, decision_ns=end+22, label_event_ns=end+25)
        plan["benchmark"]["cases"].append(duplicate)
        # The added case shares an existing leakage group and abstains.
        case = duplicate["identity"]
        evidence["outcomes"].append({"case": case, "known_ns": end+26, "value": 1,
                                     "source_sha256": stable_hash(("label", case))})
        result = ensemble.resolve(plan, evidence, end+30)
        profile = decay._profile(plan, result)
        assert profile is not None
        self.assertEqual(profile["mass"]["MISSING_BASELINE"], Fraction(1, 10))
        self.assertEqual(profile["mass"]["ACCEPTED"], Fraction(9, 10))
        self.assertEqual(profile["total_gain"], Fraction(27, 125))


class TestDecayJournal(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name)/"private.db"
        initialize(self.db)
        self.head = GENESIS
        self.clock = fixtures.T
        self.parents = []
        for i, model in enumerate((fx.B, fx.C)):
            plan, ev, end = fx.parent(i, self.clock, model)
            self.head = append(self.db, self.head, plan)
            self.head = append(self.db, self.head, audit.resolve(plan, ev, end))
            self.parents.append(stable_hash(plan))
            self.clock = end+100
        refs = [self.add(i) for i in (2, 3)]
        self.policy = {"schema": decay.POLICY, "authority": "RESEARCH_ONLY",
                       "claim_sha256": self.claim, "frozen_ns": self.clock, "reference_pins": refs,
                       "slot_ns": 10_000, "slot_count": 2, "minimum_groups_per_bucket": 5,
                       "maximum_gain_decline_ppm": 100_000, "max_reference_age_ns": 100_000}

    def add(self, index: int) -> str:
        plan, ev, end = fx.fixture(index, self.clock, self.parents)
        self.claim = ensemble.validate(plan)[0]
        self.head = append(self.db, self.head, plan)
        self.head = append(self.db, self.head, ensemble.resolve(plan, ev, end))
        self.clock = end+100
        return stable_hash(plan)

    def register(self) -> None:
        _, self.head = run(self.db, self.head, self.policy, as_of_ns=self.clock)

    def test_durable_registration_and_deterministic_read(self) -> None:
        self.register()
        self.clock += 1
        self.add(4)
        self.clock = self.policy["frozen_ns"]+10_001
        self.add(5)
        args = {"schema": decay.INPUT, "authority": "RESEARCH_ONLY",
                "policy_sha256": stable_hash(self.policy)}
        clock = self.policy["frozen_ns"]+20_000
        result, after = run(self.db, self.head, args, as_of_ns=clock)
        self.assertEqual(after, self.head)
        self.assertEqual(result["status"], "NO_THRESHOLD_BREACH_OBSERVED")
        self.assertEqual(run(self.db, after, args, as_of_ns=clock)[0], result)
        self.assertEqual(verify(self.db, self.head)["evaluated_campaigns"], 6)

    def test_overlapping_monitor_and_equal_clock_reject(self) -> None:
        self.register()
        other = deepcopy(self.policy)
        other["slot_count"] = 3
        with self.assertRaisesRegex(ValueError, "already active"):
            append(self.db, self.head, other)
        plan, _, _ = fx.fixture(4, self.clock, self.parents)
        with self.assertRaisesRegex(ValueError, "freeze must follow"):
            append(self.db, self.head, plan)

    def test_unregistered_policy_rejected(self) -> None:
        args = {"schema": decay.INPUT, "authority": "RESEARCH_ONLY",
                "policy_sha256": stable_hash(self.policy)}
        with self.assertRaisesRegex(ValueError, "not registered"):
            run(self.db, self.head, args, as_of_ns=self.clock)
