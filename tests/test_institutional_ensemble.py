from __future__ import annotations

import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from typing import Any

import test_institutional_model_audit as audit_fixture
import test_institutional_research_allocation as fixtures

from scorpion import institutional_ensemble as ensemble
from scorpion import institutional_model_audit as audit
from scorpion.institutional_asset_journal import append, initialize, verify
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import stable_hash

B, C = "b"*64, "c"*64


def parent(index: int, frozen: int, model: str) -> tuple[dict[str, Any], dict[str, Any], int]:
    plan, evidence, clock = audit_fixture.fixture(index, frozen)
    if model == C:
        plan["full_model"] = C
        plan["ablations"][0]["model"] = B
        for f in evidence["forecasts"]:
            if f["model"] == C:
                f["probability_ppm"] = 900_000
    return plan, evidence, clock


def fixture(index: int, frozen: int, parents: list[str]) -> tuple[
        dict[str, Any], dict[str, Any], int]:
    original, evidence, clock = fixtures.fixture(index, B, frozen=frozen)
    benchmark = original["benchmark_plan"]
    benchmark["models"] = ["a"*64, B, C]
    for f in list(evidence["forecasts"]):
        if f["model"] == B:
            evidence["forecasts"].append({**f, "model": C})
    plan = {"schema": ensemble.PLAN, "authority": "RESEARCH_ONLY", "benchmark": benchmark,
            "members": [{"model": m, "weight_ppm": 500_000, "parent_audit_plan_sha256": p}
                        for m, p in zip((B, C), parents, strict=True)],
            "max_disagreement_ppm": 200_000, "minimum_coverage_ppm": 800_000,
            "minimum_gain_ppm": 100_000, "maximum_group_regret_ppm": 0,
            "maximum_outage_regret_ppm": 250_000, "maximum_inversion_regret_ppm": 250_000,
            "evidence_max_age_ns": 100_000}
    return plan, evidence, clock


class TestEnsemble(unittest.TestCase):
    def setUp(self) -> None:
        self.plan, self.ev, self.clock = fixture(2, fixtures.T, ["d"*64, "e"*64])

    def result(self) -> dict[str, Any]:
        return ensemble.resolve(self.plan, self.ev, self.clock)

    def test_fixed_ensemble_exact_and_authority(self) -> None:
        result = self.result()
        self.assertEqual(result["status"], "ENSEMBLE_THRESHOLDS_MET_REVIEW_ONLY")
        self.assertEqual(Fraction(**result["equal_group_brier"]), Fraction(1, 100))
        self.assertEqual(Fraction(**result["reference_comparisons"][0]["metrics"][
            "equal_group_brier_gain"]), Fraction(6, 25))
        self.assertEqual(result["accepted_cases"], 5)
        self.assertFalse(result["economic_value_verified"])
        self.assertFalse(result["authorizes_model_promotion"])

    def test_disagreement_abstention_is_scored(self) -> None:
        for f in self.ev["forecasts"]:
            if f["model"] == C:
                f["probability_ppm"] = 100_000
        result = self.result()
        self.assertEqual(result["accepted_cases"], 0)
        self.assertEqual(result["disagreement_strata"][1]["cases"], 5)
        self.assertEqual(Fraction(**result["equal_group_brier"]), Fraction(1, 4))
        self.assertIn("SELECTIVE_COVERAGE_SHORTFALL", result["flags"])

    def test_missing_member_no_reweighting(self) -> None:
        self.ev["forecasts"] = [f for f in self.ev["forecasts"] if f["model"] != C]
        result = self.result()
        self.assertEqual(result["disagreement_strata"][2]["cases"], 5)
        self.assertIn("MEMBER_OR_BASELINE_COVERAGE_SHORTFALL", result["flags"])
        self.assertEqual(result["accepted_cases"], 0)

    def test_missing_outcome_blocks_all_scores(self) -> None:
        self.ev["outcomes"].pop()
        result = self.result()
        self.assertIsNone(result["equal_group_brier"])
        self.assertIsNone(result["single_member_outage"]["metrics"])
        self.assertIsNone(result["reference_comparisons"][0]["metrics"])
        self.assertIn("INCOMPLETE_LABELS_OR_GROUPS", result["flags"])

    def test_loss_to_constituent_blocks_qualification(self) -> None:
        for f in self.ev["forecasts"]:
            if f["model"] == C:
                f["probability_ppm"] = 700_000
        result = self.result()
        self.assertIn(f"REFERENCE_GAIN_SHORTFALL_{B}", result["flags"])
        self.assertIn(f"GROUP_REGRET_{B}", result["flags"])

    def test_synthetic_stress(self) -> None:
        self.plan["maximum_outage_regret_ppm"] = 100_000
        self.plan["maximum_inversion_regret_ppm"] = 100_000
        result = self.result()
        self.assertIn("MEMBER_OUTAGE_REGRET", result["flags"])
        self.assertIn(f"MEMBER_INVERSION_REGRET_{C}", result["flags"])
        self.assertEqual(Fraction(**result["single_member_outage"]["metrics"][
            "worst_group_gain"]), Fraction(-6, 25))

    def test_late_forecast_rejected(self) -> None:
        self.ev["forecasts"][0]["known_ns"] += 1
        with self.assertRaisesRegex(ValueError, "late forecast"):
            self.result()

    def test_weights_fixed_and_claim_parent_refresh(self) -> None:
        identity = ensemble.validate(self.plan)[0]
        self.plan["members"][0]["parent_audit_plan_sha256"] = "f"*64
        self.assertEqual(ensemble.validate(self.plan)[0], identity)
        self.plan["members"][0]["weight_ppm"] -= 1
        with self.assertRaisesRegex(ValueError, "weights"):
            self.result()
        self.plan["members"][1]["weight_ppm"] += 1
        self.assertNotEqual(ensemble.validate(self.plan)[0], identity)


class TestEnsembleJournal(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name)/"private.db"
        initialize(self.db)
        self.head = GENESIS
        self.clock = fixtures.T
        self.parents = []
        for i, model in enumerate((B, C)):
            plan, evidence, end = parent(i, self.clock, model)
            self.head = append(self.db, self.head, plan)
            self.head = append(self.db, self.head, audit.resolve(plan, evidence, end))
            self.parents.append(stable_hash(plan))
            self.clock = end+100
        self.plan, self.ev, self.end = fixture(2, self.clock, self.parents)

    def register(self) -> None:
        _, self.head = run(self.db, self.head, self.plan, as_of_ns=self.clock)

    def finalize(self) -> dict[str, Any]:
        result, self.head = run(self.db, self.head, {
            "schema": ensemble.FINALIZE_INPUT, "authority": "RESEARCH_ONLY",
            "ensemble_plan_sha256": stable_hash(self.plan), "evidence": self.ev}, as_of_ns=self.end)
        return result

    def history(self, clock: int) -> dict[str, Any]:
        result, after = run(self.db, self.head, {
            "schema": ensemble.HISTORY_INPUT, "authority": "RESEARCH_ONLY",
            "claim_sha256": ensemble.validate(self.plan)[0]}, as_of_ns=clock)
        self.assertEqual(after, self.head)
        return result

    def test_journal_replay_bypass_and_staleness(self) -> None:
        self.register()
        result = ensemble.resolve(self.plan, self.ev, self.end)
        with self.assertRaisesRegex(ValueError, "wrapper"):
            append(self.db, self.head, result["benchmark"])
        changed = deepcopy(result)
        changed["accepted_cases"] = 99
        with self.assertRaisesRegex(ValueError, "replay"):
            append(self.db, self.head, changed)
        self.assertEqual(self.finalize(), result)
        self.assertEqual(verify(self.db, self.head)["evaluated_campaigns"], 3)
        with self.assertRaisesRegex(ValueError, "finalized"):
            append(self.db, self.head, result)
        self.assertEqual(self.history(self.end)["status"], "FRESH_REVIEW_ONLY")
        self.assertEqual(self.history(self.end+100_001)["status"], "REVALIDATION_REQUIRED")

    def test_foreign_parent_rejected(self) -> None:
        self.plan["members"][0]["parent_audit_plan_sha256"] = "f"*64
        with self.assertRaisesRegex(ValueError, "parent audit"):
            self.register()

    def test_stale_parent_rejected(self) -> None:
        self.plan["evidence_max_age_ns"] = 1
        with self.assertRaisesRegex(ValueError, "parent audit"):
            self.register()

    def test_new_unresolved_parent_invalidates_history(self) -> None:
        self.register()
        self.finalize()
        newer, _, _ = parent(3, self.end+100, C)
        self.head = append(self.db, self.head, newer)
        history = self.history(self.end+100)
        self.assertEqual(history["status"], "REVALIDATION_REQUIRED")
        self.assertIn(f"PARENT_NOT_LATEST_{C}", history["rows"][0]["current_flags"])

    def test_reused_evidence_and_unresolved_campaign(self) -> None:
        self.register()
        self.assertEqual(self.history(self.clock)["status"], "REVALIDATION_REQUIRED")
        self.finalize()
        other, _, _ = fixture(3, self.end+100, self.parents)
        other["benchmark"]["cases"][0]["leakage_group"] = (
            self.plan["benchmark"]["cases"][0]["leakage_group"])
        with self.assertRaisesRegex(ValueError, "claim evidence reuse"):
            append(self.db, self.head, other)

    def test_no_parallel_retries_of_same_claim(self) -> None:
        self.register()
        other, _, _ = fixture(3, self.clock+1, self.parents)
        with self.assertRaisesRegex(ValueError, "prior campaign unresolved"):
            append(self.db, self.head, other)

    def test_finalization_requires_original_source_identity(self) -> None:
        self.register()
        original, evidence, _ = parent(0, fixtures.T, B)
        self.assertEqual(stable_hash(original), self.parents[0])
        self.ev["outcomes"][0]["source_sha256"] = evidence["outcomes"][0]["source_sha256"]
        result = ensemble.resolve(self.plan, self.ev, self.end)
        with self.assertRaisesRegex(ValueError, "evidence reused"):
            append(self.db, self.head, result)
