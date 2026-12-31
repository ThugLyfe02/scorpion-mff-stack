from __future__ import annotations

import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from typing import Any

import test_institutional_research_allocation as fixtures
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion import institutional_learning_rules as learning
from scorpion import institutional_regime_qualification as regime
from scorpion.institutional_asset_journal import append, initialize, verify
from scorpion.institutional_compounding_cli import execute
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import stable_hash


class TestRegimeQualification(unittest.TestCase):
    def setUp(self) -> None:
        self.key = Ed25519PrivateKey.generate()
        self.plan, self.evidence, _ = fixtures.fixture(0, "b"*64, frozen=fixtures.T)
        other, extra, self.clock = fixtures.fixture(1, "b"*64, frozen=fixtures.T,
                                                     probability=600_000)
        self.benchmark = self.plan["benchmark_plan"]
        self.benchmark["cases"] += other["benchmark_plan"]["cases"]
        self.evidence["forecasts"] += extra["forecasts"]
        self.evidence["outcomes"] += extra["outcomes"]
        self.policy = {"schema": regime.POLICY, "authority": "RESEARCH_ONLY",
                       "benchmark_sha256": stable_hash(self.benchmark), "frozen_ns": fixtures.T,
                       "candidate": "b"*64, "classifier_key":
                       self.key.public_key().public_bytes_raw().hex(),
                       "classifier_recipe_sha256": "e"*64,
                       "required_regimes": ["CALM", "STRESSED"], "minimum_groups_per_regime": 5,
                       "minimum_coverage_ppm": 800_000, "minimum_gain_ppm": 50_000,
                       "minimum_worst_group_gain_ppm": 0, "minimum_stressed_gain_ppm": 100_000,
                       "confidence_ppm": 900_000, "tv_radius_ppm": 250_000}

    def sign(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"payload": payload, "signature": self.key.sign(regime.signing_bytes(payload)).hex()}

    def classifications(self) -> list[dict[str, Any]]:
        return [self.sign({"schema": regime.REGIME, "authority": "RESEARCH_ONLY",
                           "policy_sha256": stable_hash(self.policy), "case": c["identity"],
                           "regime": "CALM" if i < 5 else "STRESSED", "known_ns": c["decision_ns"],
                           "recipe_sha256": self.policy["classifier_recipe_sha256"],
                           "source_sha256": stable_hash(("regime", c["identity"]))})
                for i, c in enumerate(self.benchmark["cases"])]

    def check(self, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return regime.qualify(self.policy, self.benchmark, self.evidence,
                              self.classifications() if rows is None else rows,
                              pin=stable_hash(self.policy), as_of_ns=self.clock)

    def test_exact_brier_regime_mix_and_determinism(self) -> None:
        rows = self.classifications()
        result = self.check(rows)
        self.assertEqual(result["status"], "REGIME_THRESHOLDS_MET_REVIEW_ONLY")
        self.assertEqual(result["equal_regime_gain"], {"numerator": 33, "denominator": 200})
        self.assertEqual(result["worst_tv_mix_gain"], {"numerator": 51, "denominator": 400})
        self.assertEqual(result["worst_mix_weights"], [{"numerator": 1, "denominator": 4},
                                                       {"numerator": 3, "denominator": 4}])
        self.assertEqual(result, self.check(list(reversed(rows))))
        self.assertFalse(result["authorizes_orders"])
        self.assertFalse(result["certifies_performance"])

    def test_shift_budget_independently_fails_positive_regimes(self) -> None:
        self.policy["minimum_stressed_gain_ppm"] = 130_000
        result = self.check()
        self.assertTrue(all(not r["flags"] for r in result["regimes"]))
        self.assertEqual(result["flags"], ["REGIME_MIX_STRESS_SHORTFALL"])

    def test_confident_error_and_worst_group_despite_positive_mean(self) -> None:
        c = self.benchmark["cases"][0]["identity"]
        for f in self.evidence["forecasts"]:
            if f["case"] == c and f["model"] == "b"*64:
                f["probability_ppm"] = 0
        result = self.check()
        calm = result["regimes"][0]
        self.assertEqual(calm["failure_counts"]["HIGH_CONFIDENCE_FALSE_NEGATIVE"], 1)
        self.assertEqual(calm["failure_counts"]["WORSE_THAN_BASELINE"], 1)
        self.assertIn("WORST_GROUP_SHORTFALL", calm["flags"])
        self.assertGreater(Fraction(**calm["paired_gain"]), 0)
        self.assertIn("LEAVE_ONE_GROUP_OUT_SHORTFALL", calm["flags"])

    def test_abstention_and_missing_labels_not_discarded(self) -> None:
        self.evidence["forecasts"][1]["probability_ppm"] = None
        self.evidence["forecasts"].pop(3)
        self.evidence["outcomes"].pop()
        result = self.check()
        self.assertEqual(result["registered_cases"], 10)
        calm = result["regimes"][0]
        self.assertEqual(calm["failure_counts"]["EXPLICIT_ABSTENTION"], 1)
        self.assertEqual(calm["failure_counts"]["MISSING_FORECAST"], 1)
        self.assertIn("COVERAGE_SHORTFALL", calm["flags"])
        self.assertIn("MISSING_BENCHMARK_LABELS", result["flags"])
        self.assertIsNone(result["worst_tv_mix_gain"])

    def test_missing_classifications_never_publish_mix(self) -> None:
        result = self.check(self.classifications()[:-1])
        self.assertEqual(result["classified_cases"], 9)
        self.assertEqual(result["unclassified"]["cases"], 1)
        self.assertIn("MISSING_REGIME_CLASSIFICATION", result["flags"])
        self.assertIsNone(result["worst_tv_mix_gain"])

    def test_late_classification_and_wrong_signature(self) -> None:
        rows = self.classifications()
        rows[0]["payload"]["known_ns"] += 1
        rows[0] = self.sign(rows[0]["payload"])
        with self.assertRaises(ValueError):
            self.check(rows)
        rows = self.classifications()
        rows[0]["signature"] = "0"*128
        with self.assertRaisesRegex(ValueError, "signature"):
            self.check(rows)

    def test_duplicate_and_reused_source_rejected(self) -> None:
        rows = self.classifications()
        duplicate = rows[:-1]+[rows[0]]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.check(duplicate)
        rows[0]["payload"]["source_sha256"] = self.evidence["outcomes"][0]["source_sha256"]
        rows[0] = self.sign(rows[0]["payload"])
        with self.assertRaisesRegex(ValueError, "source reused"):
            self.check(rows)

    def test_group_split_and_policy_substitution(self) -> None:
        self.benchmark["cases"][5]["leakage_group"] = self.benchmark["cases"][0]["leakage_group"]
        self.policy["benchmark_sha256"] = stable_hash(self.benchmark)
        with self.assertRaisesRegex(ValueError, "spans"):
            self.check()
        self.policy["benchmark_sha256"] = "f"*64
        with self.assertRaisesRegex(ValueError, "pin"):
            self.check()

    def test_tv_extremes_and_ties(self) -> None:
        gains = [Fraction(-1, 5), Fraction(1, 10), Fraction(2, 5)]
        value, weights = regime._worst_mix(gains, Fraction(0))
        self.assertEqual(value, Fraction(1, 10))
        self.assertEqual(weights, [Fraction(1, 3)]*3)
        value, weights = regime._worst_mix(gains, Fraction(1))
        self.assertEqual(value, gains[0])
        self.assertEqual(weights, [1, 0, 0])
        self.assertEqual(regime._worst_mix([Fraction(1, 4)]*2, Fraction(1))[0], Fraction(1, 4))

    def test_cli_and_read_only_registered_learning_evidence(self) -> None:
        expected = self.check()
        raw = execute({"schema": regime.INPUT, "authority": "RESEARCH_ONLY",
                       "policy": self.policy, "policy_pin": stable_hash(self.policy),
                       "benchmark": self.benchmark, "evidence": self.evidence,
                       "classifications": self.classifications()}, self.clock)
        self.assertEqual(raw, expected)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            root.chmod(0o700)
            db = root/"journal.db"
            initialize(db)
            head = append(db, GENESIS, self.plan)
            finalized = learning.resolve(self.plan, self.evidence, self.clock)
            head = append(db, head, finalized)
            before = verify(db, head)
            manifest = {"schema": regime.REGISTERED_INPUT, "authority": "RESEARCH_ONLY",
                        "learning_plan_sha256": stable_hash(self.plan), "policy": self.policy,
                        "policy_pin": stable_hash(self.policy),
                        "classifications": self.classifications()}
            report, new_head = run(db, head, manifest, as_of_ns=self.clock)
            self.assertEqual(report["qualification"], expected)
            self.assertEqual(new_head, head)
            self.assertEqual(before, verify(db, head))
            bad = deepcopy(manifest)
            bad["learning_plan_sha256"] = "0"*64
            with self.assertRaisesRegex(ValueError, "finalized"):
                run(db, head, bad, as_of_ns=self.clock)

    def test_durable_precommit_finalization_and_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/"journal.db"
            initialize(db)
            head = append(db, GENESIS, self.plan)
            claim, _ = learning.validate_learning_plan(self.plan)
            pin = stable_hash(self.plan)
            registration = {"schema": regime.REGISTRATION, "authority": "RESEARCH_ONLY",
                            "learning_plan_sha256": pin, "policy": self.policy}
            _, head = run(db, head, registration, as_of_ns=fixtures.T)
            finalized = learning.resolve(self.plan, self.evidence, self.clock)
            head = append(db, head, finalized)
            result, head = run(db, head, {"schema": regime.FINALIZE_INPUT,
                                          "authority": "RESEARCH_ONLY",
                                          "learning_plan_sha256": pin,
                                          "classifications": self.classifications()},
                               as_of_ns=self.clock)
            self.assertEqual(result["qualification"], self.check())
            with self.assertRaisesRegex(ValueError, "finalized regime"):
                run(db, head, {"schema": regime.FINALIZE_INPUT, "authority": "RESEARCH_ONLY",
                               "learning_plan_sha256": pin,
                               "classifications": self.classifications()}, as_of_ns=self.clock)
            report, new_head = run(db, head, {"schema": regime.HISTORY_INPUT,
                                            "authority": "RESEARCH_ONLY", "claim_sha256": claim},
                                   as_of_ns=self.clock)
            self.assertEqual(new_head, head)
            self.assertEqual(report["registered_learning_cohorts"], 1)
            self.assertIsNone(report["worst_cohort_stressed_gain"])
            # A subsequent learning plan without a regime result remains in the denominator.
            next_plan, _, _ = fixtures.fixture(2, "b"*64, frozen=self.clock+101)
            head = append(db, head, next_plan)
            report, _ = run(db, head, {"schema": regime.HISTORY_INPUT,
                                       "authority": "RESEARCH_ONLY", "claim_sha256": claim},
                            as_of_ns=self.clock+101)
            self.assertEqual(report["dispositions"]["MISSING_REGIME_FINALIZATION"], 1)
            self.assertEqual(report["registered_learning_cohorts"], 2)

    def test_post_outcome_registration_and_tampered_result_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/"journal.db"
            initialize(db)
            head = append(db, GENESIS, self.plan)
            registration = {"schema": regime.REGISTRATION, "authority": "RESEARCH_ONLY",
                            "learning_plan_sha256": stable_hash(self.plan), "policy": self.policy}
            result = learning.resolve(self.plan, self.evidence, self.clock)
            late = append(db, head, result)
            with self.assertRaisesRegex(ValueError, "precede"):
                append(db, late, registration)
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/"journal.db"
            initialize(db)
            head = append(db, GENESIS, self.plan)
            head = append(db, head, registration)
            head = append(db, head, result)
            final = regime.finalize(registration, self.plan, result, self.classifications(),
                                    as_of_ns=self.clock)
            final["qualification"]["status"] = "FAKE_SUCCESS"
            with self.assertRaisesRegex(ValueError, "recomputed"):
                append(db, head, final)

    def test_three_cohorts_compound_and_prevent_classifier_rule_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/"journal.db"
            initialize(db)
            head = GENESIS
            frozen = fixtures.T
            first_source = ""
            for index in (0, 2, 4):
                self.plan, self.evidence, _ = fixtures.fixture(index, "b"*64, frozen=frozen)
                other, extra, self.clock = fixtures.fixture(index+1, "b"*64, frozen=frozen,
                                                             probability=600_000)
                self.benchmark = self.plan["benchmark_plan"]
                self.benchmark["cases"] += other["benchmark_plan"]["cases"]
                self.evidence["forecasts"] += extra["forecasts"]
                self.evidence["outcomes"] += extra["outcomes"]
                self.policy.update(benchmark_sha256=stable_hash(self.benchmark), frozen_ns=frozen)
                claim, _ = learning.validate_learning_plan(self.plan)
                head = append(db, head, self.plan)
                registration = {"schema": regime.REGISTRATION, "authority": "RESEARCH_ONLY",
                                "learning_plan_sha256": stable_hash(self.plan), "policy": self.policy}
                if index:
                    altered = deepcopy(registration)
                    altered["policy"]["minimum_gain_ppm"] = 0
                    with self.assertRaisesRegex(ValueError, "rules cannot drift"):
                        append(db, head, altered)
                head = append(db, head, registration)
                result = learning.resolve(self.plan, self.evidence, self.clock)
                head = append(db, head, result)
                rows = self.classifications()
                if first_source:
                    bad = deepcopy(rows)
                    bad[0]["payload"]["source_sha256"] = first_source
                    bad[0] = self.sign(bad[0]["payload"])
                    repeated = regime.finalize(registration, self.plan, result, bad,
                                               as_of_ns=self.clock)
                    with self.assertRaisesRegex(ValueError, "across journal"):
                        append(db, head, repeated)
                else:
                    first_source = rows[0]["payload"]["source_sha256"]
                final = regime.finalize(registration, self.plan, result, rows,
                                        as_of_ns=self.clock)
                head = append(db, head, final)
                frozen = self.clock+101
            history, _ = run(db, head, {"schema": regime.HISTORY_INPUT, "authority": "RESEARCH_ONLY",
                                       "claim_sha256": claim}, as_of_ns=frozen)
            self.assertEqual(history["status"], "ALL_REGISTERED_COHORTS_MET_REVIEW_ONLY")
            self.assertEqual(history["registered_learning_cohorts"], 3)
            self.assertEqual(history["worst_cohort_stressed_gain"],
                             {"numerator": 51, "denominator": 400})
