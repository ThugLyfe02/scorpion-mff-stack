from __future__ import annotations

import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from typing import Any

import test_institutional_research_allocation as fixtures

from scorpion import institutional_model_audit as audit
from scorpion.institutional_asset_journal import append, initialize, verify
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import stable_hash


def fixture(index: int, frozen: int, *, failed: bool = False) -> tuple[
        dict[str, Any], dict[str, Any], int]:
    original, evidence, clock = fixtures.fixture(index, "b"*64, frozen=frozen,
                                                  probability=0 if failed else 900_000)
    benchmark = original["benchmark_plan"]
    benchmark["models"] = ["a"*64, "b"*64, "c"*64, "d"*64]
    for f in tuple(evidence["forecasts"]):
        if f["model"] == "b"*64:
            evidence["forecasts"].extend([{**f, "model": "c"*64, "probability_ppm": 700_000},
                                          {**f, "model": "d"*64, "probability_ppm": 0}])
    plan = {"schema": audit.PLAN, "authority": "RESEARCH_ONLY", "benchmark": benchmark,
            "full_model": "b"*64, "ablations": [{"model": "c"*64,
                "removed_component_sha256": "e"*64, "declared_build_sha256": "f"*64}],
            "minimum_coverage_ppm": 800_000, "minimum_gain_ppm": 50_000,
            "confidence_thresholds_ppm": [800_000, 900_000],
            "maximum_confident_error_ppm": 100_000, "maximum_calibration_gap_ppm": 150_000}
    return plan, evidence, clock


class TestModelAudit(unittest.TestCase):
    def setUp(self) -> None:
        self.plan, self.evidence, self.clock = fixture(0, fixtures.T)

    def evaluate(self) -> dict[str, Any]:
        return audit.resolve(self.plan, self.evidence, self.clock)

    def test_exact_paired_ablation_and_calibration(self) -> None:
        p = self.evaluate()
        self.assertEqual(p["status"], "AUDIT_THRESHOLDS_MET_REVIEW_ONLY")
        self.assertEqual(p["full_model_gain"], {"numerator": 6, "denominator": 25})
        row = p["ablation_comparisons"][0]
        self.assertEqual(row["full_minus_ablated_brier_gain"], {"numerator": 2, "denominator": 25})
        self.assertFalse(row["causal_effect_verified"])
        full = p["reliability"][1]
        self.assertEqual(full["worst_supported_gap"], {"numerator": 1, "denominator": 10})
        self.assertEqual(full["confidence_curve"][0]["conditional_error_rate"],
                         {"numerator": 0, "denominator": 1})
        self.assertFalse(p["authorizes_orders"])

    def test_shared_failure_and_overconfidence(self) -> None:
        self.plan, self.evidence, self.clock = fixture(0, fixtures.T, failed=True)
        p = self.evaluate()
        self.assertEqual(p["status"], "AUDIT_REVIEW_REQUIRED")
        self.assertEqual(p["full_model_gain"], {"numerator": -3, "denominator": 4})
        full = p["reliability"][1]
        self.assertIn("CALIBRATION_GAP", full["flags"])
        self.assertIn("CONFIDENT_ERROR_900000", full["flags"])
        pair = next(x for x in p["failure_topology"] if x["models"] == ["b"*64, "d"*64])
        self.assertEqual(pair["shared_underperformance_groups"], 5)
        self.assertEqual(pair["shared_failure_jaccard"], {"numerator": 1, "denominator": 1})

    def test_missing_predictions_and_labels_fail_closed(self) -> None:
        self.evidence["forecasts"] = [f for f in self.evidence["forecasts"]
                                      if f["model"] != "a"*64]
        self.evidence["outcomes"].pop()
        p = self.evaluate()
        self.assertIsNone(p["full_model_gain"])
        self.assertIn("BASELINE_COVERAGE_SHORTFALL", p["flags"])
        self.assertIn("INCOMPLETE_LABELS_OR_GROUPS", p["flags"])
        self.assertIsNone(p["ablation_comparisons"][0]["full_minus_ablated_brier_gain"])

    def test_unsupported_bins_do_not_silently_disappear(self) -> None:
        for f in self.evidence["forecasts"]:
            if f["model"] == "b"*64:
                f["probability_ppm"] = 700_000
                break
        full = self.evaluate()["reliability"][1]
        self.assertIn("INSUFFICIENT_CALIBRATION_SUPPORT", full["flags"])
        self.assertIsNone(full["worst_supported_gap"])

    def test_ablation_coverage_and_late_forecast(self) -> None:
        self.evidence["forecasts"] = [f for f in self.evidence["forecasts"]
                                      if f["model"] != "c"*64]
        p = self.evaluate()
        self.assertIn("ABLATION_COVERAGE_SHORTFALL", p["flags"])
        self.evidence["forecasts"][0]["known_ns"] += 1
        with self.assertRaisesRegex(ValueError, "late forecast"):
            self.evaluate()

    def test_variant_roster_integrity(self) -> None:
        self.plan["ablations"].append(deepcopy(self.plan["ablations"][0]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.evaluate()

    def test_precommitted_journal_replay_and_no_raw_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/"audit.db"
            initialize(db)
            _, head = run(db, GENESIS, self.plan, as_of_ns=fixtures.T)
            result = self.evaluate()
            with self.assertRaisesRegex(ValueError, "wrapper"):
                append(db, head, result["benchmark"])
            tampered = deepcopy(result)
            tampered["flags"].append("hidden")
            with self.assertRaisesRegex(ValueError, "replay"):
                append(db, head, tampered)
            output, head = run(db, head, {"schema": audit.FINALIZE_INPUT,
                                         "authority": "RESEARCH_ONLY",
                                         "audit_plan_sha256": stable_hash(self.plan),
                                         "evidence": self.evidence}, as_of_ns=self.clock)
            self.assertEqual(output, result)
            self.assertEqual(verify(db, head)["evaluated_campaigns"], 1)
            with self.assertRaisesRegex(ValueError, "finalized"):
                append(db, head, result)

    def test_fresh_reexamination_and_cost_advisory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/"audit.db"
            initialize(db)
            head = GENESIS
            frozen = fixtures.T
            pins = []
            for index in range(3):
                plan, evidence, clock = fixture(index, frozen, failed=index == 0)
                head = append(db, head, plan)
                result = audit.resolve(plan, evidence, clock)
                head = append(db, head, result)
                pins.append(stable_hash(plan))
                frozen = clock+100
            claim = audit.validate(plan)[0]
            report, h = run(db, head, {"schema": audit.HISTORY_INPUT,
                                      "authority": "RESEARCH_ONLY", "claim_sha256": claim},
                            as_of_ns=frozen)
            self.assertEqual(h, head)
            self.assertEqual(report["status"], "REEXAMINATION_REVIEW_ONLY")
            self.assertEqual(report["fresh_consecutive_passes_after_failure"], 2)
            self.assertFalse(report["authorizes_model_promotion"])
            advisory, h = run(db, head, {"schema": audit.OPPORTUNITY_INPUT,
                                         "authority": "RESEARCH_ONLY",
                                         "declared_budget_microusd": 100,
                                         "tasks": [{"audit_plan_sha256": pin,
                                                    "declared_cost_microusd": 100} for pin in pins]},
                              as_of_ns=frozen)
            self.assertEqual(h, head)
            self.assertEqual(advisory["rows"][0]["audit_plan_sha256"], pins[0])
            self.assertEqual(advisory["rows"][0]["status"], "REVIEW_FOLLOWUP_ONLY")
            self.assertEqual(advisory["advisory_cost_microusd"], 100)
            self.assertFalse(advisory["authorizes_spending"])
            # A fourth unfinalized experiment blocks re-examination.
            plan, _, _ = fixture(3, frozen)
            head = append(db, head, plan)
            report, _ = run(db, head, {"schema": audit.HISTORY_INPUT,
                                       "authority": "RESEARCH_ONLY", "claim_sha256": claim},
                            as_of_ns=frozen)
            self.assertEqual(report["status"], "NO_REEXAMINATION_QUALIFICATION")

    def test_reused_group_rejected_across_claim_even_on_disjoint_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/"audit.db"
            initialize(db)
            head = append(db, GENESIS, self.plan)
            result = self.evaluate()
            head = append(db, head, result)
            other, _, _ = fixture(1, self.clock+100)
            other["benchmark"]["cases"][0]["leakage_group"] = (
                self.plan["benchmark"]["cases"][0]["leakage_group"])
            with self.assertRaisesRegex(ValueError, "overlap or reuse"):
                append(db, head, other)

    def test_declared_cost_budget_and_duplicate_rejection(self) -> None:
        self.plan, self.evidence, self.clock = fixture(0, fixtures.T, failed=True)
        report = self.evaluate()
        pin = stable_hash(self.plan)
        task = {"audit_plan_sha256": pin, "declared_cost_microusd": 100}
        result = audit.opportunities({pin: report}, [task], head=GENESIS,
                                     as_of_ns=self.clock, budget=99)
        self.assertEqual(result["rows"][0]["status"], "DEFERRED_DECLARED_BUDGET")
        self.assertGreater(Fraction(**result["rows"][0]["flags_per_declared_usd"]), 0)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            audit.opportunities({pin: report}, [task, task], head=GENESIS,
                                as_of_ns=self.clock, budget=100)

    def test_pre_failure_frozen_campaigns_cannot_count_as_fresh(self) -> None:
        first, ev1, t1 = fixture(0, fixtures.T, failed=True)
        second, ev2, t2 = fixture(1, fixtures.T+1)
        third, ev3, t3 = fixture(2, fixtures.T+2)
        plans = {stable_hash(p): p for p in (first, second, third)}
        results = {stable_hash(p): audit.resolve(p, e, t)
                   for p, e, t in ((first, ev1, t1), (second, ev2, t2), (third, ev3, t3))}
        summary = audit.history(audit.validate(first)[0], plans, results, head=GENESIS,
                                as_of_ns=t3)
        self.assertEqual(summary["fresh_consecutive_passes_after_failure"], 0)
        self.assertEqual(summary["status"], "NO_REEXAMINATION_QUALIFICATION")

    def test_opportunity_claim_deduplication_and_no_spending(self) -> None:
        first, ev1, t1 = fixture(0, fixtures.T, failed=True)
        second, ev2, t2 = fixture(1, t1+100, failed=True)
        p1, p2 = stable_hash(first), stable_hash(second)
        results = {p1: audit.resolve(first, ev1, t1), p2: audit.resolve(second, ev2, t2)}
        tasks = [{"audit_plan_sha256": p1, "declared_cost_microusd": 50},
                 {"audit_plan_sha256": p2, "declared_cost_microusd": 100}]
        report = audit.opportunities(results, tasks, head=GENESIS, as_of_ns=t2, budget=1000)
        self.assertEqual(report["rows"][0]["audit_plan_sha256"], p1)
        self.assertEqual(report["rows"][1]["status"], "DEFERRED_DUPLICATE_CLAIM")
        self.assertEqual(report["advisory_cost_microusd"], 50)
        self.assertFalse(report["authorizes_spending"])
