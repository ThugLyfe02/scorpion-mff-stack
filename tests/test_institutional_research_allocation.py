from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion import institutional_learning_rules as lr
from scorpion import institutional_research_allocation as ra
from scorpion import institutional_research_portfolio as rp
from scorpion.institutional_asset_journal import append, initialize, verify
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import stable_hash

T = 1_700_000_000_000_000_000


def token(n: int) -> str:
    return f"{n:032x}"


def fixture(index: int, candidate: str, *, frozen: int,
            probability: int = 900_000, fragile: bool = False,
            overlap: int | None = None) -> tuple[dict[str, Any], dict[str, Any], int]:
    start = T+index*10000+1000
    cases = []
    forecasts = []
    outcomes = []
    for i in range(5):
        identity = token(index*100+i+1)
        time = start+i*100
        group_index = index if overlap is None else overlap
        cases.append({"identity": identity, "instrument": "XYZ",
                      "leakage_group": token(100000+group_index*100+i),
                      "feature_recipe_sha256": "f"*64, "feature_start_ns": time,
                      "feature_known_ns": time+1, "decision_ns": time+2,
                      "label_event_ns": time+5})
        for model, p in [("a"*64, 500_000), (candidate, probability)]:
            forecasts.append({"case": identity, "model": model,
                              "feature_sha256": stable_hash(("feature", identity)),
                              "known_ns": time+2,
                              "probability_ppm": 100_000 if fragile and i == 0
                              and model == candidate else p})
        outcomes.append({"case": identity, "known_ns": time+6,
                         "source_sha256": stable_hash(("outcome", identity)), "value": 1})
    plan = {"schema": lr.PLAN, "authority": "RESEARCH_ONLY",
            "context_sha256": "e"*64, "candidate": candidate,
            "minimum_gain_ppm": 10000, "minimum_coverage_ppm": 800000, "cooldown_ns": 100,
            "benchmark_plan": {"schema": "scorpion.institutional-benchmark-plan.v1",
                               "authority": "RESEARCH_ONLY", "campaign": token(200000+index),
                               "declared_freeze_ns": frozen, "embargo_ns": 10,
                               "target_definition_sha256": "f"*64, "data_class": "SYNTHETIC",
                               "baseline": "a"*64, "models": ["a"*64, candidate], "cases": cases}}
    return plan, {"forecasts": forecasts, "outcomes": outcomes}, start+500


class TestResearchAllocation(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        root.chmod(0o700)
        self.path = root/"asset.db"
        initialize(self.path)
        self.key = Ed25519PrivateKey.generate()
        self.policy = {"schema": rp.POLICY, "authority": "RESEARCH_ONLY", "frozen_ns": T,
                       "expires_ns": T+1_000_000, "budget_microusd": 10000,
                       "data_class": "SYNTHETIC",
                       "meter_key": self.key.public_key().public_bytes_raw().hex()}
        self.head = append(self.path, GENESIS, self.policy)
        self.clock = T
        self.index = 0

    def reservation(self, plan: dict[str, Any], cost: int = 100) -> dict[str, Any]:
        return {"schema": rp.RESERVE, "authority": "RESEARCH_ONLY",
                "policy_sha256": stable_hash(self.policy), "learning_plan": plan,
                "maximum_cost_microusd": cost, "source_claim_sha256": None}

    def history(self, candidate: str, *, probability: int = 900_000,
                fragile: bool = False, missing_label: bool = False,
                unbudgeted: bool = False, unsettled: bool = False,
                overlap: int | None = None) -> None:
        plan, evidence, end = fixture(self.index, candidate, frozen=self.clock,
                                      probability=probability, fragile=fragile, overlap=overlap)
        self.index += 1
        self.head = append(self.path, self.head, plan if unbudgeted else self.reservation(plan))
        if missing_label:
            evidence["outcomes"].pop()
        result = lr.resolve(plan, evidence, end)
        self.head = append(self.path, self.head, result)
        if not unbudgeted and not unsettled:
            receipt = {"policy_sha256": stable_hash(self.policy),
                       "learning_plan_sha256": stable_hash(plan),
                       "learning_result_sha256": result["report_sha256"],
                       "meter_id_sha256": stable_hash(("meter", self.index)),
                       "cost_microusd": 50, "cpu_ns": 1000,
                       "started_ns": self.clock, "finished_ns": end, "metered_ns": end+1}
            self.head = append(self.path, self.head, {
                "schema": rp.SETTLE, "authority": "RESEARCH_ONLY", "receipt": receipt,
                "signature": self.key.sign(rp.signing_bytes(receipt)).hex()})
        self.clock = end+101

    def proposal(self, candidate: str, *, index: int | None = None,
                 overlap: int | None = None) -> dict[str, Any]:
        plan, _, _ = fixture(self.index if index is None else index, candidate,
                              frozen=self.clock, overlap=overlap)
        return self.reservation(plan)

    def query(self, proposals: list[dict[str, Any]], budget: int = 1000) -> dict[str, Any]:
        before = verify(self.path, self.head)
        report, head = run(self.path, self.head, {"schema": ra.INPUT, "authority": "RESEARCH_ONLY",
                           "maximum_advisory_cost_microusd": budget,
                           "proposals": proposals}, as_of_ns=self.clock)
        self.assertEqual(self.head, head)
        self.assertEqual(before, verify(self.path, self.head))
        self.assertFalse(report["authorizes_spending"])
        self.assertFalse(report["authorizes_orders"])
        return report

    def test_conservative_ranking_and_budget(self) -> None:
        for _ in range(3):
            self.history("b"*64, probability=900_000)
            self.history("c"*64, probability=800_000)
        b, c = self.proposal("b"*64), self.proposal("c"*64, index=self.index+1)
        output = self.query([c, b], budget=100)
        self.assertEqual(output["ordered_recommendations"], [stable_hash(b)])
        self.assertEqual(output["recommended_maximum_cost_microusd"], 100)
        rows = {r["reservation_sha256"]: r for r in output["rows"]}
        self.assertEqual(rows[stable_hash(b)]["history"]["worst_cohort_gain"],
                         {"numerator": 6, "denominator": 25})
        self.assertEqual(rows[stable_hash(c)]["status"], "DEFERRED_ADVISORY_BUDGET")
        self.assertEqual(self.query([b, c], budget=100)["ordered_recommendations"],
                         [stable_hash(b)])

    def test_positive_mean_is_not_enough(self) -> None:
        self.history("b"*64)
        self.history("b"*64, fragile=True)
        self.history("b"*64)
        output = self.query([self.proposal("b"*64)])
        hist = output["rows"][0]["history"]
        self.assertEqual(hist["dispositions"], {"THRESHOLD_MET_REVIEW_ONLY": 3})
        self.assertEqual(hist["negative_groups"], 1)
        self.assertIn("NONPOSITIVE_WORST_GROUP", hist["flags"])
        self.assertEqual(output["ordered_recommendations"], [])

    def test_incomplete_and_unbudgeted_are_visible(self) -> None:
        self.history("b"*64)
        self.history("b"*64, missing_label=True)
        self.history("b"*64, unbudgeted=True)
        history = self.query([self.proposal("b"*64)])["rows"][0]["history"]
        self.assertIsNone(history["worst_cohort_gain"])
        self.assertIn("UNBUDGETED_HISTORY", history["flags"])
        self.assertIn("MISSING_LABELS", history["flags"])
        self.assertIsNone(history["worst_cohort_gain_per_declared_usd"])

    def test_combined_admission_blocks_duplicate_case_rosters(self) -> None:
        for _ in range(3):
            self.history("b"*64)
            self.history("c"*64)
        b, c = self.proposal("b"*64), self.proposal("c"*64)
        output = self.query([b, c])
        self.assertEqual(len(output["ordered_recommendations"]), 1)
        self.assertEqual({r["status"] for r in output["rows"]},
                         {"RECOMMENDED_FOR_OPERATOR_REVIEW", "DEFERRED_COMBINED_ADMISSION"})

    def test_reused_group_and_scope_drift(self) -> None:
        self.history("b"*64)
        self.history("b"*64)
        self.history("b"*64)
        b = self.proposal("b"*64, overlap=0)
        output = self.query([b])
        self.assertIn("PROPOSED_GROUP_REUSE", output["rows"][0]["history"]["flags"])
        self.assertEqual(output["ordered_recommendations"], [])
        c = self.proposal("c"*64, index=self.index+1)
        c["learning_plan"]["context_sha256"] = "d"*64
        with self.assertRaisesRegex(ValueError, "incomparable"):
            self.query([b, c])

    def test_fresh_claim_needs_experiment_not_auto_allocation(self) -> None:
        output = self.query([self.proposal("b"*64)])
        self.assertEqual(output["ordered_recommendations"], [])
        self.assertEqual(output["rows"][0]["status"], "REVIEW_REQUIRED")

    def test_stale_checkpoint_and_frozen_clock(self) -> None:
        b = self.proposal("b"*64)
        manifest = {"schema": ra.INPUT, "authority": "RESEARCH_ONLY",
                    "maximum_advisory_cost_microusd": 100, "proposals": [b]}
        with self.assertRaisesRegex(ValueError, "expected head"):
            run(self.path, GENESIS, manifest, as_of_ns=self.clock)
        with self.assertRaisesRegex(ValueError, "freeze mismatch"):
            run(self.path, self.head, manifest, as_of_ns=self.clock+1)

    def test_unsettled_history_never_scores(self) -> None:
        self.history("b"*64)
        self.history("b"*64)
        self.history("b"*64, unsettled=True)
        result = self.query([self.proposal("b"*64)])
        self.assertEqual(result["ordered_recommendations"], [])
        self.assertIn("UNSETTLED_HISTORY", result["rows"][0]["history"]["flags"])
